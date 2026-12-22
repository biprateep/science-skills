# ---
# jupyter:
#   jupytext:
#     formats: ipynb,py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
#       jupytext_version: 1.16.0
#   kernelspec:
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---

# %% [markdown]
# # Track B Runner — Retrieval, Coordinate-Tag Grounding & Entailment
#
# Runs `cite_check_engine`'s claim-support pipeline 100% locally against real
# engine code paths (`fetch_text`, `structure.parse_document_structure`,
# `find_passages`, `record_support`, `ledger_read`):
# - **Stage B1 (`retrieval`, zero LLM):** Deterministic passage retrieval,
#   coordinate-tag round-trip verification, splitter alignment, and XML block
#   untruncated full-text checks.
# - **Stage B2 (`full`, pluggable `JudgeAdapter`):** End-to-end entailment with
#   real `record_support` enforcement, 1-retry grounding feedback loop, 3-way
#   and binary error-detection metrics, and official `allenai/scifact-evaluator`
#   scoring (`max_abstract_sents=3`).

# %% Imports and path bootstrap
from collections.abc import Iterator, Mapping, Sequence
import contextlib
import dataclasses
import datetime as dt
import importlib
import os
import pathlib
import re
import sys
import tempfile
import time
from typing import Any


def _ensure_engine_and_benchmark_paths() -> None:
    """Ensure `harness/cite-check/mcp` and `harness/cite-check` are importable."""
    bench_dir = pathlib.Path(__file__).resolve().parent
    skill_dir = bench_dir.parent
    mcp_dir = skill_dir / "mcp"
    for candidate in (str(mcp_dir), str(skill_dir)):
        if candidate not in sys.path:
            sys.path.insert(0, candidate)


def _load_engine_module(submodule: str) -> Any:
    """Import a `cite_check_engine` submodule after path bootstrap."""
    return importlib.import_module(f"cite_check_engine.{submodule}")


_ensure_engine_and_benchmark_paths()

acquisition: Any = _load_engine_module("acquisition")
config: Any = _load_engine_module("config")
evidence: Any = _load_engine_module("evidence")
identifiers: Any = _load_engine_module("identifiers")
persistence: Any = _load_engine_module("persistence")
quality: Any = _load_engine_module("quality")
structure: Any = _load_engine_module("structure")

from benchmarks import datasets  # noqa: E402 - path bootstrap.
from benchmarks import judges  # noqa: E402 - path bootstrap.
from benchmarks import metrics  # noqa: E402 - path bootstrap.
from benchmarks import report  # noqa: E402 - path bootstrap.
from benchmarks import slices  # noqa: E402 - path bootstrap.

# %% [markdown]
# ## Constants and Seeded Document State
#
# Constants for Stage B1 retrieval cutoffs, synthetic DOI formatting, and the
# per-document alignment record built during zero-network local corpus seeding.

# %% Constants and SeededDocument dataclass
RETRIEVAL_CUTOFFS: tuple[int, ...] = (1, 2, 3, 6)
DEFAULT_RETRIEVAL_K: int = 6
DEFAULT_RETRIEVAL_WINDOW: int = 2
MAX_GROUNDING_RETRIES: int = 1
_DOI_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclasses.dataclass(frozen=True)
class SeededDocument:
    """In-memory handle for a benchmark document seeded into `CITE_CHECK_CACHE`.

    Attributes:
        doc_id: Dataset document identifier.
        identifier: Synthetic DOI string (`10.99999/bench.<dataset>.<doc_id>`).
        canonical_id: Canonical engine cache ID (`doi:10.99999/...`).
        cached_text: Exact normalized text stored by `fetch_text`.
        structure_doc: Output of `structure.parse_document_structure`.
        gold_spans: Tuple of `(char_start, char_end)` spans in `cached_text`
            for each gold sentence `0..n-1`.
        tag_to_gold: Mapping from `(section, paragraph, sentence)` tag tuple to
            sorted tuple of overlapping gold sentence indices.
        splitter_exact_alignment: Fraction of gold sentences mapped 1-to-1 by
            `structure.parse_document_structure`.
    """

    doc_id: str
    identifier: str
    canonical_id: str
    cached_text: str
    structure_doc: dict[str, Any]
    gold_spans: tuple[tuple[int, int], ...]
    tag_to_gold: dict[tuple[int, int, int], tuple[int, ...]]
    splitter_exact_alignment: float


# %% [markdown]
# ## Isolated Cache & Zero-Network Local Corpus Seeder
#
# Seeds synthetic `Work` records and `.txt` full texts through the real
# `cite_check_engine` cache and `acquisition.fetch_text`, then aligns
# `structure.parse_document_structure` sentence tags back to gold indices.


# %% Cache context manager
@contextlib.contextmanager
def _isolated_track_b_cache() -> Iterator[pathlib.Path]:
    """Allocate a fresh temporary `CITE_CHECK_CACHE` and restore on exit."""
    prev_cache_dir = config.CACHE_DIR
    prev_env = os.environ.get("CITE_CHECK_CACHE")
    with tempfile.TemporaryDirectory(prefix="cite_check_track_b_") as tmp_dir:
        cache_path = pathlib.Path(tmp_dir)
        config.CACHE_DIR = str(cache_path)
        os.environ["CITE_CHECK_CACHE"] = str(cache_path)
        try:
            yield cache_path
        finally:
            config.CACHE_DIR = prev_cache_dir
            if prev_env is None:
                os.environ.pop("CITE_CHECK_CACHE", None)
            else:
                os.environ["CITE_CHECK_CACHE"] = prev_env


# %% Document formatting and span alignment helpers
def _sanitize_doi_part(raw: str) -> str:
    """Sanitize a dataset or document ID segment for synthetic DOI suffixes."""
    cleaned = _DOI_SAFE_RE.sub("_", raw.strip()).strip("._-")
    return cleaned or "doc"


def make_synthetic_doi(dataset: str, doc_id: str) -> str:
    """Build a deterministic synthetic DOI for local Track B seeding."""
    return (
        f"10.99999/bench.{_sanitize_doi_part(dataset)}."
        f"{_sanitize_doi_part(doc_id)}"
    )


def _format_document_with_spans(
    doc_title: str,
    doc_sentences: Sequence[str],
    doc_id: str,
) -> tuple[str, tuple[tuple[int, int], ...], list[str]]:
    r"""Format `# {title}\n\n{sent_0} ...` and record exact gold spans."""
    clean_title = _WHITESPACE_RE.sub(" ", doc_title).strip() or (
        f"Document {doc_id}"
    )
    cleaned_sents = [
        _WHITESPACE_RE.sub(" ", sent).strip() for sent in doc_sentences
    ]
    parts: list[str] = [f"# {clean_title}\n\n"]
    cursor = len(parts[0])
    spans: list[tuple[int, int]] = []
    for idx, sent in enumerate(cleaned_sents):
        if idx > 0:
            parts.append(" ")
            cursor += 1
        start = cursor
        parts.append(sent)
        cursor += len(sent)
        spans.append((start, cursor))
    return "".join(parts), tuple(spans), cleaned_sents


def _realign_gold_spans_in_cached_text(
    cached_text: str,
    raw_text: str,
    raw_spans: Sequence[tuple[int, int]],
    cleaned_sents: Sequence[str],
) -> tuple[tuple[int, int], ...]:
    """Align gold sentence spans against `fetch_text`'s normalized text."""
    if cached_text == raw_text:
        return tuple(raw_spans)

    aligned: list[tuple[int, int]] = []
    search_from = cached_text.find("\n\n")
    search_from = search_from + 2 if search_from >= 0 else 0
    for sent, (raw_start, raw_end) in zip(cleaned_sents, raw_spans):
        if not sent:
            aligned.append((search_from, search_from))
            continue
        found = cached_text.find(sent, search_from)
        if found >= 0:
            aligned.append((found, found + len(sent)))
            search_from = found + len(sent)
        else:
            clamped_start = min(raw_start, len(cached_text))
            clamped_end = min(raw_end, len(cached_text))
            aligned.append((clamped_start, clamped_end))
    return tuple(aligned)


def map_span_to_gold_indices(
    char_start: int,
    char_end: int,
    gold_spans: Sequence[tuple[int, int]],
) -> list[int]:
    """Return sorted gold sentence indices overlapping `[char_start, end)`."""
    if char_end <= char_start:
        return []
    hits: list[int] = []
    for idx, (g_start, g_end) in enumerate(gold_spans):
        if g_end <= g_start:
            continue
        if max(char_start, g_start) < min(char_end, g_end):
            hits.append(idx)
    return hits


def _compute_alignment_map(
    structure_doc: Mapping[str, Any],
    gold_spans: Sequence[tuple[int, int]],
) -> tuple[dict[tuple[int, int, int], tuple[int, ...]], float]:
    """Map `[s, p, sent]` tags to gold indices and compute 1-to-1 alignment."""
    tag_to_gold: dict[tuple[int, int, int], tuple[int, ...]] = {}
    gold_to_tags: dict[int, list[tuple[int, int, int]]] = {
        idx: [] for idx in range(len(gold_spans))
    }

    for sent in structure_doc.get("sentences", []):
        raw_tag = sent.get("tag")
        if not isinstance(raw_tag, Sequence) or len(raw_tag) != 3:
            continue
        tag_key = (int(raw_tag[0]), int(raw_tag[1]), int(raw_tag[2]))
        overlapping = map_span_to_gold_indices(
            int(sent["at"]), int(sent["end"]), gold_spans
        )
        tag_to_gold[tag_key] = tuple(overlapping)
        for g_idx in overlapping:
            gold_to_tags[g_idx].append(tag_key)

    if not gold_spans:
        return tag_to_gold, 1.0

    exact_matches = 0
    for g_idx in range(len(gold_spans)):
        mapped_tags = gold_to_tags[g_idx]
        if len(mapped_tags) == 1 and tag_to_gold[mapped_tags[0]] == (g_idx,):
            exact_matches += 1
    return tag_to_gold, metrics.safe_div(exact_matches, len(gold_spans))


# %% Seed corpus
def seed_track_b_corpus(
    items: Sequence[datasets.ClaimBenchmarkItem],
    source_dir: pathlib.Path,
) -> dict[str, SeededDocument]:
    """Seed all unique documents for `items` into the active `CITE_CHECK_CACHE`.

    Uses real `persistence._record_cache_put`, `persistence._alias_put`,
    `acquisition.fetch_text(..., text_path=...)`, and
    `structure.parse_document_structure` with zero network calls.

    Args:
        items: Track B benchmark claim-document pairs.
        source_dir: Temporary directory for writing local `.txt` source files.

    Returns:
        Dictionary mapping `doc_id` to `SeededDocument`.

    Raises:
        RuntimeError: If `fetch_text` fails on a locally seeded document.
    """
    seeded: dict[str, SeededDocument] = {}
    for item in items:
        if item.doc_id in seeded:
            continue
        identifier = make_synthetic_doi(item.dataset, item.doc_id)
        kind, value = identifiers._classify(  # noqa: SLF001 - engine.
            identifier
        )
        abstract_text = " ".join(item.doc_sentences)
        work_record: dict[str, Any] = {
            "registry": "benchmark",
            "title": item.doc_title or f"Document {item.doc_id}",
            "authors": ["Benchmark Corpus"],
            "year": 2020,
            "venue": item.dataset,
            "doi": value,
            "arxiv": None,
            "bibcode": None,
            "openalex": None,
            "inspire": None,
            "github": None,
            "abstract": abstract_text,
            "type": "article",
            "url": "",
            "citation_count": None,
            "pdf_urls": [],
        }
        canonical_id = identifiers._canonical(  # noqa: SLF001 - engine.
            work_record
        )
        persistence._record_cache_put(  # noqa: SLF001 - local seed.
            work_record
        )
        persistence._alias_put(  # noqa: SLF001 - local resolve alias.
            kind, value, canonical_id
        )

        raw_text, raw_spans, cleaned_sents = _format_document_with_spans(
            item.doc_title, item.doc_sentences, item.doc_id
        )
        txt_path = source_dir / f"doc_{_sanitize_doi_part(item.doc_id)}.txt"
        txt_path.write_text(raw_text, encoding="utf-8")

        meta = acquisition.fetch_text(identifier, text_path=str(txt_path))
        if meta.get("error"):
            raise RuntimeError(
                f"Failed to seed local text for doc_id={item.doc_id!r}: "
                f"{meta['error']}"
            )
        cached_text = quality.read_text(meta["path"])
        gold_spans = _realign_gold_spans_in_cached_text(
            cached_text, raw_text, raw_spans, cleaned_sents
        )
        structure_doc = structure.parse_document_structure(cached_text)
        tag_to_gold, exact_rate = _compute_alignment_map(
            structure_doc, gold_spans
        )
        seeded[item.doc_id] = SeededDocument(
            doc_id=item.doc_id,
            identifier=identifier,
            canonical_id=canonical_id,
            cached_text=cached_text,
            structure_doc=structure_doc,
            gold_spans=gold_spans,
            tag_to_gold=tag_to_gold,
            splitter_exact_alignment=exact_rate,
        )
    return seeded


# %% [markdown]
# ## Stage B1 — Deterministic Retrieval & Coordinate-Tag Verification
#
# Calls real `evidence.find_passages` in both ranked (`full_text=False`) and
# wrapped full-text (`full_text=True, wrap_untrusted_blocks=True`) modes,
# verifies 100% coordinate-tag round-trip resolution, and maps retrieved
# passages to gold rationale sentence indices.


# %% Stage B1 helper
def _evaluate_stage_b1_item(
    item: datasets.ClaimBenchmarkItem,
    seeded_doc: SeededDocument,
    *,
    retrieval_k: int = DEFAULT_RETRIEVAL_K,
    retrieval_window: int = DEFAULT_RETRIEVAL_WINDOW,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run Stage B1 retrieval and full-text XML checks for one pair."""
    started = time.perf_counter()
    ranked_resp = evidence.find_passages(
        seeded_doc.identifier,
        [item.claim],
        k=retrieval_k,
        window=retrieval_window,
        full_text=False,
        include_tags=True,
    )
    full_resp = evidence.find_passages(
        seeded_doc.identifier,
        [item.claim],
        k=retrieval_k,
        window=retrieval_window,
        full_text=True,
        include_tags=True,
        wrap_untrusted_blocks=True,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    results = ranked_resp.get("results") or []
    passages = (
        results[0].get("passages", [])
        if results and isinstance(results[0], Mapping)
        else []
    )

    retrieved_by_rank: list[list[int]] = []
    tag_roundtrip_ok = True
    checked_tag_count = 0

    for passage in passages:
        if not isinstance(passage, Mapping):
            continue
        passage_gold: list[int] = []
        seen_in_passage: set[int] = set()
        raw_tags = passage.get("tags") or []
        for raw_tag in raw_tags:
            checked_tag_count += 1
            resolved = structure.resolve_tag(seeded_doc.structure_doc, raw_tag)
            if resolved is None:
                tag_roundtrip_ok = False
                continue
            slice_text = seeded_doc.cached_text[
                resolved["at"] : resolved["end"]
            ]
            if slice_text != resolved["text"]:
                tag_roundtrip_ok = False
            tag_coord = (
                int(resolved["tag"][0]),
                int(resolved["tag"][1]),
                int(resolved["tag"][2]),
            )
            mapped = seeded_doc.tag_to_gold.get(tag_coord)
            if mapped is None:
                mapped = tuple(
                    map_span_to_gold_indices(
                        int(resolved["at"]),
                        int(resolved["end"]),
                        seeded_doc.gold_spans,
                    )
                )
            for g_idx in mapped:
                if g_idx not in seen_in_passage:
                    seen_in_passage.add(g_idx)
                    passage_gold.append(g_idx)

        if not raw_tags and "char_start" in passage and "char_end" in passage:
            for g_idx in map_span_to_gold_indices(
                int(passage["char_start"]),
                int(passage["char_end"]),
                seeded_doc.gold_spans,
            ):
                if g_idx not in seen_in_passage:
                    seen_in_passage.add(g_idx)
                    passage_gold.append(g_idx)
        retrieved_by_rank.append(passage_gold)

    wrapped_payload = str(full_resp.get("wrapped_payload") or "")
    wrapped_blocks = full_resp.get("wrapped_blocks") or {}
    xml_ok = (
        isinstance(wrapped_blocks, Mapping)
        and "claims" in wrapped_blocks
        and "cited_paper" in wrapped_blocks
        and wrapped_payload.startswith("<claims>")
        and "</claims>" in wrapped_payload
        and "<cited_paper>" in wrapped_payload
        and "</cited_paper>" in wrapped_payload
    )
    full_text_untruncated = (
        full_resp.get("retrieval_is_partial") is False
        and full_resp.get("full_text_truncated") is False
        and xml_ok
    )

    top3_sents: set[int] = set()
    for p_sents in retrieved_by_rank[:3]:
        top3_sents.update(p_sents)
    gold_sets = [frozenset(rat) for rat in item.gold_rationales if rat]
    contained_at_3: bool | None
    if item.gold_label in ("SUPPORTS", "CONTRADICTS") and gold_sets:
        contained_at_3 = any(gset.issubset(top3_sents) for gset in gold_sets)
    else:
        contained_at_3 = None

    b1_record: dict[str, Any] = {
        "pair_id": item.pair_id,
        "claim_id": item.claim_id,
        "doc_id": item.doc_id,
        "gold_label": item.gold_label,
        "gold_rationales": [list(rat) for rat in item.gold_rationales],
        "retrieved_by_rank": retrieved_by_rank,
        "tag_roundtrip_ok": tag_roundtrip_ok,
        "checked_tag_count": checked_tag_count,
        "splitter_exact_alignment": seeded_doc.splitter_exact_alignment,
        "full_text_untruncated": full_text_untruncated,
        "xml_delimiters_ok": xml_ok,
        "rationale_contained_at_3": contained_at_3,
        "latency_ms": round(elapsed_ms, 3),
    }
    return b1_record, full_resp


# %% [markdown]
# ## Stage B2 — Pluggable Judge + Real `record_support` Grounding Gate
#
# Invokes `JudgeAdapter` on the real `find_passages` full-text coordinate-tagged
# payload, records verdicts via `evidence.record_support` with up to 1
# structured feedback retry, and maps resolved spans back to gold sentences.


# %% Stage B2 helpers
def _extract_resolved_sentences(
    record_resp: Mapping[str, Any],
    seeded_doc: SeededDocument,
) -> list[int]:
    """Map resolved `evidence_tags` and found `quotes` spans to gold indices."""
    ordered: list[int] = []
    seen: set[int] = set()

    for tag_rec in record_resp.get("evidence_tags") or []:
        if not isinstance(tag_rec, Mapping):
            continue
        raw_tag = tag_rec.get("tag")
        mapped: Sequence[int] = ()
        if isinstance(raw_tag, Sequence) and len(raw_tag) == 3:
            tag_key = (int(raw_tag[0]), int(raw_tag[1]), int(raw_tag[2]))
            mapped = seeded_doc.tag_to_gold.get(tag_key, ())
        if not mapped and "at" in tag_rec and "end" in tag_rec:
            mapped = map_span_to_gold_indices(
                int(tag_rec["at"]), int(tag_rec["end"]), seeded_doc.gold_spans
            )
        for g_idx in mapped:
            if g_idx not in seen:
                seen.add(g_idx)
                ordered.append(g_idx)

    for quote_rec in record_resp.get("quotes") or []:
        if not isinstance(quote_rec, Mapping) or not quote_rec.get("found"):
            continue
        if "at" in quote_rec and "end" in quote_rec:
            for g_idx in map_span_to_gold_indices(
                int(quote_rec["at"]),
                int(quote_rec["end"]),
                seeded_doc.gold_spans,
            ):
                if g_idx not in seen:
                    seen.add(g_idx)
                    ordered.append(g_idx)
    return ordered


def _map_5way_to_3way_strict(verdict: str | None) -> str:
    """Map a recorded 5-way verdict to a strict 3-way label or abstention."""
    if not verdict:
        return "UNRECORDED"
    upper = verdict.strip().upper()
    if upper == "SUPPORTS":
        return "SUPPORTS"
    if upper == "CONTRADICTS":
        return "CONTRADICTS"
    if upper in ("UNSUPPORTED", "PARTIAL"):
        return "UNSUPPORTED"
    if upper == "UNVERIFIABLE":
        return "UNVERIFIABLE"
    return "UNRECORDED"


def _evaluate_stage_b2_item(
    item: datasets.ClaimBenchmarkItem,
    seeded_doc: SeededDocument,
    full_resp: Mapping[str, Any],
    judge: judges.JudgeAdapter,
    workdir: str,
) -> tuple[dict[str, Any], int, int, int]:
    """Judge one pair and enforce grounding via `evidence.record_support`."""
    sentences_payload = [
        {"tag": list(sent["tag"]), "text": sent["text"]}
        for sent in seeded_doc.structure_doc.get("sentences", [])
    ]
    base_payload: dict[str, Any] = {
        "pair_id": item.pair_id,
        "claim_id": item.claim_id,
        "doc_id": item.doc_id,
        "dataset": item.dataset,
        "claim": item.claim,
        "doc_title": item.doc_title,
        "identifier": seeded_doc.identifier,
        "tagged_full_text": full_resp.get("tagged_full_text", ""),
        "wrapped_payload": full_resp.get("wrapped_payload", ""),
        "wrapped_blocks": full_resp.get("wrapped_blocks", {}),
        "sentences": sentences_payload,
    }

    judge_calls = 0
    input_tokens = 0
    output_tokens = 0
    recorded_first_pass = False
    recorded_final = False
    unverifiable_refused = False
    invalid_output = False
    last_response = judges.JudgeResponse(verdict="")
    last_record: dict[str, Any] = {"recorded": False}
    notes_log: list[str] = []
    started = time.perf_counter()

    retry_feedback: dict[str, Any] | None = None
    for attempt in range(MAX_GROUNDING_RETRIES + 1):
        payload = dict(
            base_payload,
            attempt=attempt,
            retry_feedback=retry_feedback,
        )
        judge_calls += 1
        resp = judge.judge(payload)
        last_response = resp
        if isinstance(resp.usage.get("input_tokens"), int):
            input_tokens += int(resp.usage["input_tokens"])
        if isinstance(resp.usage.get("output_tokens"), int):
            output_tokens += int(resp.usage["output_tokens"])

        if resp.error:
            invalid_output = True
            notes_log.append(f"attempt {attempt} judge error: {resp.error}")
            retry_feedback = {
                "error": resp.error,
                "invalid_tags": [],
            }
            continue

        record_kwargs: dict[str, Any] = {
            "workdir": workdir,
            "key": item.pair_id,
            "claim": item.claim,
            "verdict": resp.verdict,
            "identifier": seeded_doc.identifier,
            "note": resp.note or None,
            "judge": judge.name,
        }
        if resp.quotes:
            record_kwargs["quotes"] = list(resp.quotes)
        if resp.evidence_tags:
            record_kwargs["evidence_tags"] = [
                list(tag) for tag in resp.evidence_tags
            ]

        rs = evidence.record_support(**record_kwargs)
        last_record = rs

        if rs.get("recorded") is True:
            if attempt == 0:
                recorded_first_pass = True
            recorded_final = True
            break

        err_text = str(rs.get("error") or "record_support refused verdict")
        notes_log.append(
            f"attempt {attempt} record_support refused: {err_text}"
        )
        if (
            resp.verdict == "UNVERIFIABLE"
            and "full text is available" in err_text.lower()
        ):
            unverifiable_refused = True
        retry_feedback = {
            "error": err_text,
            "invalid_tags": list(rs.get("invalid_tags") or []),
            "previous_response": resp.to_dict(),
        }

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if not recorded_final:
        invalid_output = True
        pred_verdict: str | None = None
        pred_sentences: list[int] = []
        used_tags = False
        used_quotes = False
        resolved_tags_out: list[list[int]] = []
    else:
        pred_verdict = str(last_record.get("verdict") or last_response.verdict)
        pred_sentences = _extract_resolved_sentences(last_record, seeded_doc)
        resolved_tags_out = [
            list(tag_rec["tag"])
            for tag_rec in (last_record.get("evidence_tags") or [])
            if isinstance(tag_rec, Mapping) and "tag" in tag_rec
        ]
        used_tags = bool(resolved_tags_out)
        used_quotes = any(
            isinstance(q, Mapping)
            and q.get("found") is True
            and q.get("source") != "evidence_tag"
            for q in (last_record.get("quotes") or [])
        )

    if last_response.note:
        notes_log.append(last_response.note)

    b2_record: dict[str, Any] = {
        "verdict": pred_verdict or "UNRECORDED",
        "pred_verdict": pred_verdict,
        "mapped_verdict": _map_5way_to_3way_strict(pred_verdict),
        "pred_sentences": pred_sentences,
        "evidence_tags": resolved_tags_out,
        "recorded": recorded_final,
        "grounded": recorded_final,
        "recorded_first_pass": recorded_first_pass,
        "recorded_final": recorded_final,
        "used_tags": used_tags,
        "used_quotes": used_quotes,
        "unverifiable_refused": unverifiable_refused,
        "invalid_output": invalid_output,
        "attempts": judge_calls,
        "note": last_response.note,
        "notes": notes_log,
        "judge_latency_ms": round(elapsed_ms, 3),
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_ms": round(elapsed_ms, 3),
        },
    }
    return b2_record, judge_calls, input_tokens, output_tokens


# %% [markdown]
# ## Main Track B Runner (`run_track_b`)
#
# Coordinates dataset loading, slicing, zero-network local corpus seeding,
# Stage B1 retrieval evaluation, optional Stage B2 judging + `record_support`,
# and schema-version-1 report generation.


# %% run_track_b
def _format_per_class_breakdown(
    per_class: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Attach `n` count alias to `metrics.compute_track_b_metrics` per_class."""
    out: dict[str, dict[str, Any]] = {}
    for cls_name, stats in sorted(per_class.items()):
        entry = dict(stats)
        if "support" in entry and "n" not in entry:
            entry["n"] = entry["support"]
        out[cls_name] = entry
    return out


def run_track_b(
    dataset_id: str,
    *,
    split: str | None = None,
    slice_spec: str = "dev",
    size: int | None = None,
    seed: int = slices.DEFAULT_SEED,
    stage: str = "retrieval",
    judge: judges.JudgeAdapter | None = None,
    retrieval_k: int = DEFAULT_RETRIEVAL_K,
    retrieval_window: int = DEFAULT_RETRIEVAL_WINDOW,
    max_abstract_sents: int = metrics.DEFAULT_MAX_ABSTRACT_SENTS,
    cache_dir: pathlib.Path | str | None = None,
    input_dir: pathlib.Path | str | None = None,
    output_dir: pathlib.Path | str | None = None,
    run_id: str | None = None,
    slices_dir: pathlib.Path | str | None = None,
    timestamp_utc: dt.datetime | None = None,
) -> dict[str, Any]:
    """Run Track B retrieval (Stage B1) and optional entailment (Stage B2).

    Args:
        dataset_id: Track B dataset or fixture ID (`"scifact"`,
            `"scifact_open"`, `"healthver"`, `"scifact_mini"`,
            `"paperaudit_local"`).
        split: Optional dataset split name.
        slice_spec: Slice name (`"smoke"`, `"dev"`, `"full"`), integer string,
            or path to a `.json` slice manifest.
        size: Optional explicit sample size override.
        seed: Deterministic sampling seed.
        stage: `"retrieval"` (Stage B1, zero LLM) or `"full"` (Stage B1 + B2).
        judge: Configured `JudgeAdapter` required when `stage == "full"`.
        retrieval_k: Maximum ranked passages per claim in Stage B1.
        retrieval_window: Sentence window length per ranked passage.
        max_abstract_sents: Sentence cap for SciFact `abstract_rationalized`
            (default `3`).
        cache_dir: Optional benchmark dataset cache directory.
        input_dir: Local shard directory for `paperaudit_local`.
        output_dir: Optional parent directory to write `<run_id>/run.json` and
            `report.md`.
        run_id: Optional explicit run identifier.
        slices_dir: Optional pinned slice manifest directory.
        timestamp_utc: Optional UTC timestamp for deterministic report naming.

    Returns:
        Schema-version-1 Track B benchmark report dictionary.
    """
    normalized_stage = stage.strip().lower()
    if normalized_stage not in ("retrieval", "full"):
        raise ValueError(
            f"Unsupported Track B stage={stage!r}; expected 'retrieval' or "
            "'full'"
        )
    if normalized_stage == "full" and judge is None:
        raise ValueError("stage='full' requires a JudgeAdapter instance")

    all_items = datasets.load_track_b_dataset(
        dataset_id,
        split=split,
        cache_dir=cache_dir,
        input_dir=input_dir,
    )
    resolved_split = (
        split
        or (all_items[0].split if all_items else None)
        or (
            datasets.DATASET_REGISTRY[dataset_id].default_split
            if dataset_id in datasets.DATASET_REGISTRY
            else "default"
        )
    )
    selected_items, manifest = slices.select_slice(
        all_items,
        slice_spec,
        dataset=dataset_id,
        split=resolved_split,
        seed=seed,
        size=size,
        slices_dir=slices_dir,
    )

    try:
        dataset_sha256 = datasets.get_dataset_sha256(
            dataset_id, split=resolved_split, cache_dir=cache_dir
        )
    except (FileNotFoundError, ValueError):
        dataset_sha256 = ""

    wall_start = time.perf_counter()
    item_records: list[dict[str, Any]] = []
    latencies_ms: list[float] = []
    total_judge_calls = 0
    total_input_tokens = 0
    total_output_tokens = 0
    ledger_count = 0

    with _isolated_track_b_cache():
        with tempfile.TemporaryDirectory(
            prefix="cite_check_track_b_work_"
        ) as work_tmp:
            work_path = pathlib.Path(work_tmp)
            source_dir = work_path / "sources"
            source_dir.mkdir(parents=True, exist_ok=True)
            ledger_workdir = work_path / "ledger_project"
            ledger_workdir.mkdir(parents=True, exist_ok=True)

            seeded_docs = seed_track_b_corpus(selected_items, source_dir)

            for item in selected_items:
                seeded_doc = seeded_docs[item.doc_id]
                b1_rec, full_resp = _evaluate_stage_b1_item(
                    item,
                    seeded_doc,
                    retrieval_k=retrieval_k,
                    retrieval_window=retrieval_window,
                )
                combined = dict(b1_rec)
                if normalized_stage == "full" and judge is not None:
                    b2_rec, calls, in_tok, out_tok = _evaluate_stage_b2_item(
                        item,
                        seeded_doc,
                        full_resp,
                        judge,
                        str(ledger_workdir),
                    )
                    combined.update(b2_rec)
                    total_judge_calls += calls
                    total_input_tokens += in_tok
                    total_output_tokens += out_tok
                    latencies_ms.append(
                        float(b1_rec["latency_ms"])
                        + float(b2_rec["judge_latency_ms"])
                    )
                else:
                    latencies_ms.append(float(b1_rec["latency_ms"]))
                item_records.append(combined)

            if normalized_stage == "full":
                ledger_state = evidence.ledger_read(str(ledger_workdir))
                ledger_obj = (
                    ledger_state.get("ledger")
                    if isinstance(ledger_state, Mapping)
                    else None
                )
                entries = (
                    ledger_obj.get("entries")
                    if isinstance(ledger_obj, Mapping)
                    else (
                        ledger_state.get("entries")
                        if isinstance(ledger_state, Mapping)
                        else None
                    )
                )
                if isinstance(entries, Mapping):
                    ledger_count = len(entries)
                elif isinstance(entries, Sequence):
                    ledger_count = len(entries)

    elapsed_seconds = max(0.0, time.perf_counter() - wall_start)
    latency_summary = metrics.compute_latency_summary(latencies_ms)
    b1_metrics = metrics.compute_retrieval_metrics(
        item_records, cutoffs=RETRIEVAL_CUTOFFS
    )

    headline_metrics: dict[str, Any] = {
        "retrieval": b1_metrics,
        "n_total": len(item_records),
    }
    by_category: dict[str, Any] = {}

    if normalized_stage == "full":
        b2_metrics = metrics.compute_track_b_metrics(
            item_records, max_abstract_sents=max_abstract_sents
        )
        headline_metrics["entailment"] = b2_metrics
        by_category = _format_per_class_breakdown(
            b2_metrics.get("per_class", {})
        )
    else:
        for label in metrics.CANONICAL_3WAY_LABELS:
            group = [rec for rec in item_records if rec["gold_label"] == label]
            if not group:
                continue
            group_ret = metrics.compute_retrieval_metrics(
                group, cutoffs=RETRIEVAL_CUTOFFS
            )
            by_category[label] = {
                "n": len(group),
                "recall": group_ret.get("rationale_sentence_recall@3"),
                "precision": group_ret.get("rationale_sentence_precision@3"),
                "f1": group_ret.get("rationale_sentence_f1@3"),
                "containment_at_3": group_ret.get(
                    "rationale_set_containment@3"
                ),
                "mrr": group_ret.get("mrr"),
            }

    telemetry: dict[str, Any] = {
        "elapsed_seconds": round(elapsed_seconds, 4),
        "mean_ms_per_item": round(latency_summary["mean_ms"], 3),
        "p50_ms": round(latency_summary["p50_ms"], 3),
        "p95_ms": round(latency_summary["p95_ms"], 3),
        "max_ms": round(latency_summary["max_ms"], 3),
        "n_docs_seeded": len(seeded_docs),
    }
    if normalized_stage == "full":
        telemetry["judge_calls"] = total_judge_calls
        telemetry["total_input_tokens"] = total_input_tokens
        telemetry["total_output_tokens"] = total_output_tokens
        telemetry["ledger_entries_recorded"] = ledger_count

    judge_meta = (
        judges.describe_judge_for_provenance(judge)
        if judge is not None
        else None
    )
    provenance = report.collect_provenance(
        engine_version=config.VERSION,
        cache_mode="offline-seeded",
        judge=judge_meta,
        extra={
            "stage": normalized_stage,
            "retrieval_k": retrieval_k,
            "retrieval_window": retrieval_window,
            "max_abstract_sents": max_abstract_sents,
        },
    )

    run_report = report.build_run_report(
        track="B",
        dataset=dataset_id,
        split=resolved_split,
        slice_name=manifest.slice_name,
        slice_sha256=manifest.slice_sha256,
        dataset_sha256=dataset_sha256,
        metrics=headline_metrics,
        by_category=by_category,
        telemetry=telemetry,
        items=item_records,
        provenance=provenance,
        run_id=run_id,
        timestamp_utc=timestamp_utc,
        stage=normalized_stage,
    )

    if output_dir is not None:
        report.write_run_report(run_report, output_dir)
    return run_report
