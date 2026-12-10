# ---
# jupyter:
#   jupytext:
#     formats: py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
# ---

# %%
"""Atomic claims, exact evidence validation and support judgments."""

import collections
import dataclasses
import math
import os
import re
import typing
from typing import Any

from cite_check_engine import acquisition as _engine_acquisition
from cite_check_engine import identifiers as _engine_identifiers
from cite_check_engine import manuscripts as _engine_manuscripts
from cite_check_engine import models as _engine_models
from cite_check_engine import parsing as _engine_parsing
from cite_check_engine import persistence as _engine_persistence
from cite_check_engine import quality as _engine_quality
from cite_check_engine import resolution as _engine_resolution
from cite_check_engine import structure as _engine_structure
from cite_check_engine import text as _engine_text

# %%
_VERDICTS = (
    "SUPPORTS",
    "PARTIAL",
    "UNSUPPORTED",
    "CONTRADICTS",
    "UNVERIFIABLE",
)
_PEAK_SENTENCE_BONUS = 0.75


def _quote_characters(text: str) -> tuple[str, list[int]]:
    """Normalize whitespace and typographic ligatures with source offsets."""
    ligatures = {
        "ﬀ": "ff",
        "ﬁ": "fi",
        "ﬂ": "fl",
        "ﬃ": "ffi",
        "ﬄ": "ffl",
        "ﬅ": "st",
        "ﬆ": "st",
    }
    characters: list[str] = []
    offsets: list[int] = []
    for offset, character in enumerate(text):
        replacement = (
            " "
            if character.isspace()
            else ligatures.get(character, character)
        )
        for item in replacement:
            if item == " " and (not characters or characters[-1] == " "):
                continue
            characters.append(item)
            offsets.append(offset)
    if characters and characters[-1] == " ":
        characters.pop()
        offsets.pop()
    return "".join(characters), offsets


def _norm_quote(text: str) -> str:
    """Return conservative normalized quote text."""
    return _quote_characters(text)[0]


def _locate_quote(text: str, quote: str) -> dict[str, Any]:
    """Certify an exact source span after conservative normalization."""
    normalized, offsets = _quote_characters(text)
    needle = _norm_quote(quote)
    if len(needle) < 15:
        return {"found": False, "match": 0.0, "reason": "quote too short"}
    index = normalized.find(needle)
    while index >= 0:
        start, end = offsets[index], offsets[index + len(needle) - 1] + 1
        # A match cannot start or end partway through an expanded ligature.
        # Re-normalizing the entire source span checks both boundaries.
        if _norm_quote(text[start:end]) == needle:
            return {
                "found": True,
                "match": 1.0,
                "at": start,
                "end": end,
                "source_text": text[start:end],
            }
        index = normalized.find(needle, index + 1)
    return {
        "found": False,
        "match": 0.0,
        "reason": "not found verbatim in the source text",
    }


# %%
def _build_wrapped_payload(
    claims: list[str],
    general_context: str,
    paper_text: str,
) -> tuple[str, dict[str, str]]:
    """Build XML-delimited untrusted payload blocks for judge prompts."""
    claims_text = "\n".join(
        f"{index}. {claim}" for index, claim in enumerate(claims, start=1)
    )
    claims_block = _engine_structure.wrap_untrusted(
        claims_text,
        "claims",
        escape_tags=("context", "cited_paper"),
    )
    paper_block = _engine_structure.wrap_untrusted(
        paper_text,
        "cited_paper",
        escape_tags=("claims", "context"),
    )
    blocks: dict[str, str] = {"claims": claims_block}
    parts: list[str] = [claims_block]
    cleaned_context = general_context.strip()
    if cleaned_context:
        context_block = _engine_structure.wrap_untrusted(
            cleaned_context,
            "context",
            escape_tags=("claims", "cited_paper"),
        )
        blocks["context"] = context_block
        parts.append(context_block)
    blocks["cited_paper"] = paper_block
    parts.append(paper_block)
    return "\n\n".join(parts), blocks


def find_passages(
    identifier: str,
    claims: list[str] | str,
    k: int = 6,
    window: int = 2,
    version: str | None = None,
    full_text: bool = False,
    max_full_chars: int = 120_000,
    include_tags: bool = True,
    general_context: str = "",
    wrap_untrusted_blocks: bool = False,
) -> dict[str, Any]:
    """Retrieve ranked or full coordinate-tagged passages for claim judging.

    For each claim, ranks sliding windows of `window` sentences by IDF
    content-word and bigram overlap, attaching 1-based hierarchical coordinate
    tags `[s,p,sent]` when `include_tags=True`. When `full_text=True` and the
    cached source fits within `max_full_chars`, returns the full
    coordinate-tagged document (`tagged_full_text`,
    `retrieval_is_partial=False`) to eliminate retrieval blindspots; otherwise
    falls back cleanly to ranked passages with `full_text_truncated=True`.

    Args:
        identifier: Citation identifier (DOI, arXiv ID, bibcode, GitHub, etc.).
        claims: Single claim string or nonempty list of claim strings.
        k: Maximum number of non-overlapping ranked passages per claim.
        window: Number of consecutive sentences per ranked passage window.
        version: Optional pinned version (arXiv `vN` or GitHub ref/commit).
        full_text: If True and cached text length <= `max_full_chars`, return
            the entire coordinate-tagged source text.
        max_full_chars: Maximum character length allowed for `full_text=True`
            before falling back to ranked passages.
        include_tags: Attach `[s,p,sent]` coordinate tags and `tagged_text` to
            passages and full-text views.
        general_context: Optional citing-manuscript glossary or acronym
            context forwarded to the judge payload.
        wrap_untrusted_blocks: If True, include prompt-injection-escaped XML
            blocks (`wrapped_payload` and `wrapped_blocks`) using
            `structure.wrap_untrusted`.

    Returns:
        Dictionary containing source metadata, quality status, ranked passages
        in `results`, optional `tagged_full_text`, and optional escaped XML
        payloads.
    """
    if (
        not isinstance(k, int)
        or isinstance(k, bool)
        or k < 1
        or not isinstance(window, int)
        or isinstance(window, bool)
        or window < 1
    ):
        return {"error": "k and window must be positive integers"}
    if not isinstance(full_text, bool) or not isinstance(include_tags, bool):
        return {"error": "full_text and include_tags must be booleans"}
    if not isinstance(wrap_untrusted_blocks, bool):
        return {"error": "wrap_untrusted_blocks must be a boolean"}
    if (
        not isinstance(max_full_chars, int)
        or isinstance(max_full_chars, bool)
        or max_full_chars < 1
    ):
        return {"error": "max_full_chars must be a positive integer"}
    if not isinstance(general_context, str):
        return {"error": "general_context must be a string"}
    if not isinstance(claims, (list, str)) or not claims:
        return {"error": "claims must be a nonempty string or list of strings"}
    claim_list = [claims] if isinstance(claims, str) else list(claims)
    if any(
        not isinstance(claim, str) or not claim.strip()
        for claim in claim_list
    ):
        return {"error": "claims must contain nonempty strings"}

    meta = _engine_acquisition.fetch_text(identifier, version=version)
    if meta.get("error"):
        return meta

    text = ""
    if meta["basis"] != "none":
        text = _engine_quality.read_text(meta["path"])

    doc = _engine_structure.parse_document_structure(text)
    sents: list[dict[str, Any]] = doc["sentences"]

    full_text_truncated = False
    retrieval_is_partial = True
    tagged_full_text: str | None = None
    full_text_note: str | None = None

    if full_text and sents:
        if len(text) <= max_full_chars:
            retrieval_is_partial = False
            tagged_full_text = (
                _engine_structure.render_tagged_text(doc)
                if include_tags
                else text
            )
        else:
            full_text_truncated = True
            retrieval_is_partial = True
            full_text_note = (
                f"Source text ({len(text)} chars) exceeds max_full_chars "
                f"({max_full_chars}); fell back to top-{k} ranked passages."
            )

    base: dict[str, Any] = {
        "id": meta["id"],
        "basis": meta["basis"],
        "source": meta.get("source"),
        "n_sentences": len(sents),
        "n_sections": doc["n_sections"],
        "n_paragraphs": doc["n_paragraphs"],
        "abstract": meta["abstract"],
        "quality": meta["quality"],
        "retrieval_is_partial": retrieval_is_partial,
        "full_text_truncated": full_text_truncated,
    }
    if tagged_full_text is not None:
        base["tagged_full_text"] = tagged_full_text
    if general_context.strip():
        base["general_context"] = general_context.strip()

    if not sents:
        out: dict[str, Any] = dict(
            base,
            results=[{"claim": claim, "passages": []} for claim in claim_list],
            note=meta.get("note") or "no sentences to search",
        )
        if wrap_untrusted_blocks:
            payload, blocks = _build_wrapped_payload(
                claim_list, general_context, meta.get("abstract") or ""
            )
            out["wrapped_payload"] = payload
            out["wrapped_blocks"] = blocks
        return out

    # Build sliding windows over body sentences when available so section/title
    # headings do not hijack top-k evidence windows (headings remain intact in
    # `doc["sentences"]`, `tag_map`, and `tagged_full_text`).
    search_pairs = [
        (sent_idx, sent)
        for sent_idx, sent in enumerate(sents)
        if not sent.get("is_heading", False)
    ]
    if not search_pairs:
        search_pairs = list(enumerate(sents))
    search_indices = [sent_idx for sent_idx, _ in search_pairs]
    search_sents = [sent for _, sent in search_pairs]

    plain_sents = [
        re.sub(r"\s+", " ", sent["text"]).strip() for sent in search_sents
    ]
    words = [
        set(_engine_text._content_words(sent))  # noqa: SLF001
        for sent in plain_sents
    ]
    total_sents = len(search_sents)
    df = collections.Counter(word for word_set in words for word in word_set)

    def _idf(word: str) -> float:
        return math.log((total_sents + 1) / (df.get(word, 0) + 1)) + 1.0

    results: list[dict[str, Any]] = []
    for claim in claim_list:
        claim_words = _engine_text._content_words(claim)  # noqa: SLF001
        cset = set(claim_words)
        bigrams = set(zip(claim_words, claim_words[1:]))
        sent_idfs = [
            sum(_idf(word) for word in cset if word in sent_words)
            for sent_words in words
        ]
        scored: list[tuple[float, int]] = []
        for idx in range(total_sents):
            win_words: set[str] = set().union(*words[idx : idx + window])
            score = sum(_idf(word) for word in cset if word in win_words)
            if score:
                score += _PEAK_SENTENCE_BONUS * max(
                    sent_idfs[idx : idx + window]
                )
            if score and bigrams:
                window_text = " ".join(
                    _engine_text._content_words(  # noqa: SLF001
                        " ".join(plain_sents[idx : idx + window])
                    )
                )
                score += 2.0 * sum(
                    1
                    for first, second in bigrams
                    if f"{first} {second}" in window_text
                )
            scored.append((score, idx))
        scored.sort(reverse=True)
        chosen: list[dict[str, Any]] = []
        used: set[int] = set()
        for score, idx in scored:
            if score <= 0 or len(chosen) >= k:
                break
            if any(pos in used for pos in range(idx, idx + window)):
                continue
            used.update(range(idx, idx + window))
            win_sents = search_sents[idx : idx + window]
            passage: dict[str, Any] = {
                "score": round(score, 2),
                "at": search_indices[idx],
                "text": " ".join(plain_sents[idx : idx + window]),
            }
            if include_tags:
                passage["tagged_text"] = _engine_structure.render_tagged_span(
                    win_sents
                )
                passage["tags"] = [list(sent["tag"]) for sent in win_sents]
                passage["char_start"] = win_sents[0]["at"]
                passage["char_end"] = win_sents[-1]["end"]
            chosen.append(passage)
        results.append({"claim": claim, "passages": chosen})

    out = dict(base, results=results)
    if full_text_note:
        out["note"] = full_text_note
    if wrap_untrusted_blocks:
        if tagged_full_text is not None:
            paper_body = tagged_full_text
        else:
            seen_chunks: list[str] = []
            for item in results:
                for passage in item["passages"]:
                    chunk = (
                        passage.get("tagged_text", passage["text"])
                        if include_tags
                        else passage["text"]
                    )
                    if chunk not in seen_chunks:
                        seen_chunks.append(chunk)
            paper_body = (
                "\n\n".join(seen_chunks)
                if seen_chunks
                else (meta.get("abstract") or "")
            )
        payload, blocks = _build_wrapped_payload(
            claim_list, general_context, paper_body
        )
        out["wrapped_payload"] = payload
        out["wrapped_blocks"] = blocks
    return out


# %%
def _validated_atoms(
    sentence: dict[str, Any],
    cites: list[_engine_models.CitationInstance],
    atoms: list[Any],
) -> list[_engine_models.Claim]:
    """Validate a complete partition and preserve all citation attachments.

    Raises:
        ValueError: Offsets, coverage or citation attachments are invalid.
    """
    if not isinstance(atoms, list) or not atoms:
        raise ValueError("atoms must be a nonempty list")
    claim = sentence["claim"]
    occurrences = {cite["occurrence_id"]: cite for cite in cites}
    eligible = {
        key for key, cite in occurrences.items() if not cite["nocite"]
    }
    result: list[_engine_models.Claim] = []
    attached: set[str] = set()
    position = 0
    for item in atoms:
        atom = (
            dataclasses.asdict(item)
            if isinstance(item, _engine_models.AtomicClaim)
            else item
        )
        if (
            not isinstance(atom, dict)
            or not {"start", "end", "citation_ids"} <= set(atom)
            or set(atom) - {"start", "end", "citation_ids", "kind", "reason"}
        ):
            raise ValueError("each atom needs start, end and citation_ids")
        kind, reason = atom.get("kind", "cited"), atom.get("reason")
        if kind not in ("cited", "uncited"):
            raise ValueError("atom kind must be cited or uncited")
        if reason is not None and not isinstance(reason, str):
            raise ValueError("reason must be a string")
        if kind == "uncited" and len((reason or "").strip()) < 15:
            raise ValueError(
                "uncited atoms need a scope reason of at least 15 characters"
            )
        start, end, citation_ids = (
            atom["start"],
            atom["end"],
            atom["citation_ids"],
        )
        if (
            type(start) is not int
            or type(end) is not int
            or start != position
            or not start < end <= len(claim)
        ):
            raise ValueError(
                "atoms must partition the complete sentence in order, "
                "without gaps or overlaps; use Unicode codepoint offsets"
            )
        if (
            not isinstance(citation_ids, list)
            or (kind == "cited" and not citation_ids)
            or (kind == "uncited" and citation_ids)
            or any(not isinstance(value, str) for value in citation_ids)
            or len(set(citation_ids)) != len(citation_ids)
            or not set(citation_ids) <= eligible
        ):
            raise ValueError(
                "citation_ids must name distinct cited occurrences"
            )
        for expression in _engine_parsing._TEX_MATH.finditer(claim):  # noqa: SLF001
            if expression.start() < start < expression.end() or (
                expression.start() < end < expression.end()
            ):
                raise ValueError(
                    "an atom boundary cannot split a math expression"
                )
        for occurrence_id, cite in occurrences.items():
            left, right = cite["marker_start"], cite["marker_end"]
            if start < right and end > left:
                if kind == "uncited":
                    raise ValueError(
                        "uncited atoms cannot contain citation markers"
                    )
                if start > left or end < right:
                    raise ValueError(
                        "an atom boundary cannot split a citation marker"
                    )
                if not cite["nocite"] and occurrence_id not in citation_ids:
                    raise ValueError(
                        "retain the citation attached inside each atom"
                    )
        atom_text = claim[start:end]
        prose = re.sub(r"⟨cite:[^⟩]*⟩", "", atom_text)
        if not any(character.isalnum() for character in prose):
            raise ValueError("each atom must contain assertion text")
        result.append(
            {
                "start": start,
                "end": end,
                "text": atom_text,
                "byte_start": len(claim[:start].encode("utf-8")),
                "byte_end": len(claim[:end].encode("utf-8")),
                "citation_ids": sorted(citation_ids),
                "kind": kind,
                "reason": reason.strip() if reason else None,
            }
        )
        attached.update(citation_ids)
        position = end
    if position != len(claim) or attached != eligible:
        raise ValueError(
            "cover the entire sentence and every citation occurrence"
        )
    return result


def register_claims(
    tex_path: str, sentence_id: str, atoms: list[_engine_models.AtomicClaim]
) -> dict[str, Any]:
    """Register agent-proposed atomic claims without rewriting the sentence.

    The first registration enables atomic mode for this main manuscript:
    register every current cited sentence, using one span for simple claims.
    Uncited spans need kind="uncited", no citation_ids, and a scope reason.
    Changed sentence/context or partition requires registration and judging
    again. All attached atom/occurrence pairs require separate verdicts.

    Args:
        tex_path: Main manuscript path, including its input/include files.
        sentence_id: Current sentence_id returned by extract_cites.
        atoms: A complete ordered partition of the exact extracted sentence.
            Each span attaches to explicit occurrence IDs from that sentence.

    Returns:
        Registration and derived atom IDs, or an error. Offsets certify
        coverage, not semantic atomicity: a judge must review the split and
        source scope using the unchanged original sentence and context.
    """
    workdir = os.path.dirname(os.path.abspath(tex_path))
    ledger_path = _engine_persistence._project_path(  # noqa: SLF001
        workdir, "ledger.json"
    )
    with _engine_persistence._file_lock(ledger_path):  # noqa: SLF001
        extracted = _engine_manuscripts.extract_cites(tex_path)
        if extracted.get("error"):
            return {"ok": False, "error": extracted["error"]}
        sentence = next(
            (
                item
                for item in extracted["sentences"]
                if item["sentence_id"] == sentence_id
            ),
            None,
        )
        if sentence is None:
            return {
                "ok": False,
                "error": "sentence changed or ID is unknown; extract again",
            }
        cites = [
            cite
            for cite in extracted["cites"]
            if cite["sentence_id"] == sentence_id
        ]
        try:
            normalized = _validated_atoms(sentence, cites, atoms)
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        decomposition_id = _engine_identifiers._atomic_digest(  # noqa: SLF001
            [sentence_id, normalized]
        )
        for index, atom in enumerate(normalized):
            atom["atom_id"] = _engine_identifiers._atomic_digest(  # noqa: SLF001
                [decomposition_id, index]
            )
        registration = dict(
            sentence,
            atoms=normalized,
            decomposition_id=decomposition_id,
            tex_path=os.path.abspath(tex_path),
        )
        ledger = _engine_persistence._load_ledger(workdir)  # noqa: SLF001
        decompositions = ledger.setdefault("decompositions", {})
        # Discard old judgments on any revision, including changing back to an
        # earlier decomposition. An identical registration is idempotent.
        previous = decompositions.get(sentence_id)
        current_ids = {item["sentence_id"] for item in extracted["sentences"]}
        invalidated = {
            old_id
            for old_id, old in decompositions.items()
            if old.get("tex_path") == os.path.abspath(tex_path)
            and old_id not in current_ids
        }
        if previous != registration:
            invalidated.add(sentence_id)
        if invalidated:
            ledger["entries"] = {
                key: value
                for key, value in ledger["entries"].items()
                if value.get("sentence_id") not in invalidated
            }
        # Keep history keyed by exact sentence identity. Inserting a citation
        # must not overwrite a displaced sentence's atomic obligation.
        decompositions[sentence_id] = registration
        ledger["version"] = 3
        _engine_persistence._write_project(  # noqa: SLF001
            workdir, "ledger.json", ledger
        )
    return {"ok": True, **registration}


def _find_decomposition(
    cite: dict[str, Any], ledger: dict[str, Any]
) -> dict[str, Any] | None:
    """Require exact registration once this manuscript enters atomic mode."""
    registrations = [
        value
        for value in ledger.get("decompositions", {}).values()
        if value.get("tex_path") == cite["tex_path"]
    ]
    for registration in registrations:
        if registration["sentence_id"] == cite["sentence_id"]:
            return registration
    # A moved and edited assertion cannot be matched reliably by text or
    # source ordinal. Atomic mode requires explicit registration of every
    # current sentence; a single span is valid for a simple assertion.
    return registrations[-1] if registrations else None


def _support_target(
    workdir: str,
    tex_path: str,
    occurrence_id: str,
    atom_id: str | None,
    key: str,
    claim: str,
    context: str | None,
    ledger: dict[str, Any],
) -> dict[str, Any]:
    """Resolve an exact current occurrence and optional registered atom.

    Raises:
        ValueError: The requested target is stale, ambiguous or incomplete.
    """
    if os.path.realpath(workdir) != os.path.realpath(os.path.dirname(tex_path)):
        raise ValueError("workdir must be the main manuscript directory")
    extracted = _engine_manuscripts.extract_cites(tex_path)
    if extracted.get("error"):
        raise ValueError(extracted["error"])
    cite = next(
        (
            item
            for item in extracted["cites"]
            if item["occurrence_id"] == occurrence_id
        ),
        None,
    )
    if (
        cite is None
        or cite["nocite"]
        or cite["key"] != key
        or cite["claim"] != claim
        or cite["context"] != context
    ):
        raise ValueError(
            "use the exact current occurrence, key, claim and context"
        )
    registration = _find_decomposition(cite, ledger)
    target: dict[str, Any] = {
        "occurrence_id": occurrence_id,
        "sentence_id": cite["sentence_id"],
        "location_id": cite["location_id"],
        "file": cite["file"],
        "line": cite["line"],
        "context": cite["context"],
    }
    if registration:
        if registration["sentence_id"] != cite["sentence_id"]:
            raise ValueError(
                "sentence or context changed; register claims again"
            )
        atom = next(
            (
                item
                for item in registration["atoms"]
                if item["atom_id"] == atom_id
            ),
            None,
        )
        if atom is None or occurrence_id not in atom["citation_ids"]:
            raise ValueError(
                "record each registered atom with an attached occurrence"
            )
        target.update(
            atom_id=atom_id,
            atom=atom,
            decomposition_id=registration["decomposition_id"],
        )
    elif atom_id is not None:
        raise ValueError("register claims before recording an atom verdict")
    return target


def _support_requirements(
    extracted: dict[str, Any], ledger: dict[str, Any]
) -> list[dict[str, Any]]:
    """Expand citation instances only into atoms explicitly attached to them."""
    required: list[dict[str, Any]] = []
    for cite in extracted["cites"]:
        if cite["nocite"]:
            continue
        registration = _find_decomposition(cite, ledger)
        if not registration:
            required.append(cite)
        elif registration["sentence_id"] != cite["sentence_id"]:
            required.append(dict(cite, decomposition_stale=True))
        else:
            for atom in registration["atoms"]:
                if cite["occurrence_id"] in atom["citation_ids"]:
                    required.append(
                        dict(
                            cite,
                            atom_id=atom["atom_id"],
                            atom=atom,
                            decomposition_id=registration["decomposition_id"],
                        )
                    )
    return required


def _support_id(occurrence_id: str, atom_id: str | None = None) -> str:
    """Keep sentence-occurrence and atom-occurrence judgments separate."""
    return f"occurrence:{occurrence_id}|atom:{atom_id or 'sentence'}"


# %%
def _validated_correction(
    proposal: _engine_models.ProposedCorrection | dict[str, Any] | None,
    verdict: str,
    occurrence_id: str | None,
    judge: str | None,
    found_quotes: int,
) -> dict[str, Any] | None:
    """Validate a bound draft without certifying its proposed meaning."""
    if proposal is None:
        return None
    value = (
        dataclasses.asdict(proposal)
        if isinstance(proposal, _engine_models.ProposedCorrection)
        else proposal
    )
    if (
        not isinstance(value, dict)
        or not {"action", "rationale"} <= set(value)
        or set(value) - {"action", "rationale", "replacement_text"}
    ):
        raise ValueError("proposed_correction needs action and rationale")
    action = value["action"]
    if not isinstance(action, str) or action not in {
        "revise-claim",
        "replace-citation",
        "remove-claim",
        "obtain-text",
    }:
        raise ValueError("unknown proposed correction action")
    rationale = value["rationale"]
    replacement = value.get("replacement_text")
    if (
        not isinstance(rationale, str)
        or len(rationale.strip()) < 15
        or (
            replacement is not None
            and (not isinstance(replacement, str) or not replacement.strip())
        )
    ):
        raise ValueError("provide a meaningful rationale and nonempty wording")
    if (
        verdict == "SUPPORTS"
        or not occurrence_id
        or not isinstance(judge, str)
        or not judge.strip()
    ):
        raise ValueError(
            "corrections require a non-SUPPORTS verdict, explicit occurrence "
            "and judge identity"
        )
    if replacement is not None:
        if action != "revise-claim" or found_quotes == 0:
            raise ValueError(
                "replacement wording needs revise-claim and source quotations"
            )
        if (
            _engine_parsing._CITE_CMD.search(replacement)  # noqa: SLF001
            or "⟨cite:" in replacement
        ):
            raise ValueError(
                "replacement_text is assertion wording only; resolve citation "
                "changes separately"
            )
    return {
        "action": action,
        "rationale": rationale.strip(),
        "replacement_text": replacement,
        "author": judge,
        "approval": "unapproved",
        "replacement_verified": False,
    }


def _correction_evidence(
    judgment: dict[str, Any],
    attributed: bool,
) -> dict[str, Any] | None:
    """Recheck source spans locally instead of trusting stored found flags."""
    metadata = _engine_persistence._load_text_meta(  # noqa: SLF001
        judgment.get("source_cache_id", judgment["id"])
    )
    if metadata is None:
        return None
    try:
        text = _engine_quality.read_text(metadata["path"])
    except (OSError, _engine_quality.SourceLimitError):
        return None
    source_identity = _engine_identifiers._source_identity(  # noqa: SLF001
        metadata, text
    )
    if (
        not _engine_quality.current(metadata, text)["usable_for_judgment"]
        or source_identity != judgment["source_identity"]
    ):
        return None

    doc: dict[str, Any] | None = None
    quotes: list[dict[str, Any]] = []
    verified_tags: list[list[int]] = []
    for quote in judgment.get("quotes", []):
        if not quote["found"]:
            continue
        if "tag" in quote:
            if doc is None:
                doc = _engine_structure.parse_document_structure(text)
            resolved = _engine_structure.resolve_tag(doc, quote["tag"])
            if (
                resolved is None
                or resolved["text"] != quote["text"]
                or text[resolved["at"] : resolved["end"]] != quote["text"]
            ):
                return None
            tag_list = list(resolved["tag"])
            verified_tags.append(tag_list)
            quotes.append(
                {
                    "found": True,
                    "match": 1.0,
                    "at": resolved["at"],
                    "end": resolved["end"],
                    "source_text": resolved["text"],
                    "text": quote["text"],
                    "tag": tag_list,
                    "source": "evidence_tag",
                }
            )
        else:
            checked = _locate_quote(text, quote["text"])
            if not checked["found"]:
                return None
            quotes.append(dict(checked, text=quote["text"]))

    evidence_out: dict[str, Any] = {
        "id": judgment["id"],
        "basis": judgment["basis"],
        "identity": judgment["source_identity"],
        "attribution": "verified" if attributed else "unverified",
        "quotes": quotes,
        "status": "current-source-spans",
    }
    if verified_tags:
        evidence_out["evidence_tags"] = verified_tags
    return evidence_out


# %%
def record_support(
    workdir: str,
    key: str,
    claim: str,
    verdict: str,
    identifier: str,
    quotes: list[str] | None = None,
    note: str | None = None,
    judge: str | None = None,
    file: str | None = None,
    line: int | None = None,
    context: str | None = None,
    version: str | None = None,
    tex_path: str | None = None,
    occurrence_id: str | None = None,
    atom_id: str | None = None,
    proposed_correction: _engine_models.ProposedCorrection | None = None,
    evidence_tags: list[list[int]] | None = None,
    directly_verifiable: bool | None = None,
    unambiguously_attributed: bool | None = None,
) -> dict[str, Any]:
    """Record a support verdict for one (cite key, claim sentence) pair.

    verdict ∈ SUPPORTS | PARTIAL | UNSUPPORTED | CONTRADICTS | UNVERIFIABLE.
    SUPPORTS / PARTIAL / CONTRADICTS are refused unless at least one `quote`
    is found verbatim or at least one `evidence_tags` coordinate resolves in
    the cited paper's fetched text (fetch_text first). PARTIAL / CONTRADICTS /
    UNSUPPORTED / UNVERIFIABLE need a `note` saying what the paper does and
    does not say; UNVERIFIABLE is refused when full text is available. `claim`
    must be the exact sentence extract_cites gave. Pass tex_path and
    occurrence_id together; atom_id selects a registered span while
    claim/context retain the full original. Atomic mode requires an atom_id
    even for a registered single-span sentence. Legacy calls only satisfy
    unambiguous sentences in manuscripts outside atomic mode.
    proposed_correction optionally records an unapproved independent-judge
    draft for a non-support verdict; it never applies or verifies new wording.
    evidence_tags optionally accepts 1-based `[section, paragraph, sentence]`
    or `[section, paragraph]` coordinates resolved deterministically against
    the cached source snapshot. directly_verifiable and
    unambiguously_attributed optionally store claim triage metadata without
    skipping any claim.
    """
    if bool(tex_path) != bool(occurrence_id) or (atom_id and not occurrence_id):
        return {
            "recorded": False,
            "error": (
                "tex_path and occurrence_id are required together; "
                "atoms need both"
            ),
        }
    if (
        directly_verifiable is not None
        and type(directly_verifiable) is not bool
    ):
        return {
            "recorded": False,
            "error": "directly_verifiable must be a boolean or null",
        }
    if (
        unambiguously_attributed is not None
        and type(unambiguously_attributed) is not bool
    ):
        return {
            "recorded": False,
            "error": "unambiguously_attributed must be a boolean or null",
        }
    if evidence_tags is not None and not isinstance(evidence_tags, list):
        return {
            "recorded": False,
            "error": (
                "evidence_tags must be a list of [section, paragraph] or "
                "[section, paragraph, sentence] integer tags"
            ),
        }

    target: dict[str, Any] = {}
    if tex_path and occurrence_id:
        tex_path = os.path.abspath(tex_path)
        try:
            target = _support_target(
                workdir,
                tex_path,
                occurrence_id,
                atom_id,
                key,
                claim,
                context,
                _engine_persistence._load_ledger(workdir),  # noqa: SLF001
            )
        except ValueError as error:
            return {"recorded": False, "error": str(error)}
    if quotes is not None and (
        not isinstance(quotes, list)
        or any(not isinstance(quote, str) for quote in quotes)
    ):
        return {"recorded": False, "error": "quotes must be a list of strings"}
    verdict = (verdict or "").strip().upper()
    if verdict not in _VERDICTS:
        return {
            "recorded": False,
            "error": f"verdict must be one of {list(_VERDICTS)}",
        }
    rec = _engine_resolution._full_record(identifier)  # noqa: SLF001
    if rec is None:
        return {"recorded": False, "error": f"cannot resolve {identifier}"}
    try:
        rec = _engine_resolution._with_pin(  # noqa: SLF001
            rec, identifier, version
        )
    except (RuntimeError, ValueError) as exc:
        return {"recorded": False, "error": str(exc)}
    cid = _engine_identifiers._canonical(rec)  # noqa: SLF001
    cache_id = _engine_identifiers._text_identity(rec)  # noqa: SLF001
    meta = _engine_persistence._load_text_meta(cache_id) or (  # noqa: SLF001
        _engine_acquisition.fetch_text(identifier, version=version)
    )
    if meta.get("error"):
        return {"recorded": False, "error": meta["error"]}
    basis = meta["basis"]
    text = ""
    if basis != "none":
        try:
            text = _engine_quality.read_text(meta["path"])
        except (OSError, RuntimeError) as error:
            return {"recorded": False, "error": str(error)}
    quality = _engine_quality.current(meta, text)
    if not quality["usable_for_judgment"] and verdict != "UNVERIFIABLE":
        return {
            "recorded": False,
            "quality": quality,
            "error": (
                "Source extraction is inadequate or unknown; obtain a "
                "readable copy or record UNVERIFIABLE with a reason."
            ),
        }

    clean_quotes = [q.strip() for q in (quotes or []) if q and q.strip()]
    checks: list[dict[str, Any]] = [
        dict({"text": q}, **_locate_quote(text, q)) for q in clean_quotes
    ]

    resolved_tags: list[dict[str, Any]] | None = None
    if evidence_tags is not None:
        resolved_list, invalid_tags = _engine_structure.resolve_evidence_tags(
            text, evidence_tags
        )
        if invalid_tags:
            details = "; ".join(
                f"{item['tag']!r} ({item['reason']})" for item in invalid_tags
            )
            return {
                "recorded": False,
                "basis": basis,
                "invalid_tags": invalid_tags,
                "error": (
                    f"invalid or out-of-range evidence_tags: {details} — "
                    "use exact [section, paragraph] or "
                    "[section, paragraph, sentence] tags from find_passages"
                ),
            }
        resolved_tags = resolved_list
        for item in resolved_tags:
            checks.append(
                {
                    "text": item["source_text"],
                    "found": True,
                    "match": 1.0,
                    "at": item["at"],
                    "end": item["end"],
                    "source_text": item["source_text"],
                    "tag": list(item["tag"]),
                    "source": "evidence_tag",
                }
            )

    n_found = sum(1 for item in checks if item["found"])
    note = (note or "").strip()
    if verdict in ("SUPPORTS", "PARTIAL", "CONTRADICTS") and n_found == 0:
        basis_label = "text" if basis == "fulltext" else basis
        return {
            "recorded": False,
            "basis": basis,
            "quotes": checks,
            "error": (
                f"{verdict} needs at least one quote found verbatim or valid "
                f"evidence_tags in the paper's {basis_label} — "
                "quote or tag the paper, not your paraphrase"
            ),
        }
    if (
        verdict in ("PARTIAL", "CONTRADICTS", "UNSUPPORTED", "UNVERIFIABLE")
        and len(note) < 15
    ):
        return {
            "recorded": False,
            "error": (
                f"{verdict} needs a note (≥ 15 characters) saying what the "
                "paper does and does not say"
            ),
        }
    if (
        verdict == "UNVERIFIABLE"
        and basis == "fulltext"
        and quality["usable_for_judgment"]
    ):
        return {
            "recorded": False,
            "error": (
                "full text is available — read it and decide (SUPPORTS / "
                "PARTIAL / UNSUPPORTED / CONTRADICTS); UNVERIFIABLE is only "
                "for papers whose text could not be obtained"
            ),
        }
    try:
        correction = _validated_correction(
            proposed_correction, verdict, occurrence_id, judge, n_found
        )
    except ValueError as error:
        return {"recorded": False, "error": str(error)}

    ledger_path = _engine_persistence._project_path(  # noqa: SLF001
        workdir, "ledger.json"
    )
    with _engine_persistence._file_lock(ledger_path):  # noqa: SLF001
        ledger = _engine_persistence._load_ledger(workdir)  # noqa: SLF001
        # Revalidate inside the transaction: registration may have changed
        # while fetching source text. Never commit against an obsolete split.
        if tex_path and occurrence_id:
            try:
                target = _support_target(
                    workdir,
                    tex_path,
                    occurrence_id,
                    atom_id,
                    key,
                    claim,
                    context,
                    ledger,
                )
            except ValueError as error:
                return {"recorded": False, "error": str(error)}
        lid = (
            _support_id(occurrence_id, atom_id)
            if occurrence_id
            else f"{key}|{_engine_identifiers._claim_hash(claim)}"  # noqa: SLF001
        )
        ledger["version"] = 3
        ctx_src = context if context is not None else claim
        judgment: _engine_models.Judgment = {
            "context_hash": _engine_identifiers._claim_hash(ctx_src),  # noqa: SLF001
            "source_identity": _engine_identifiers._source_identity(  # noqa: SLF001
                meta, text
            ),
            "source_cache_id": meta.get("cache_id", cid),
            "key": key,
            "id": cid,
            "claim": claim,
            "verdict": verdict,
            "basis": basis,
            "quotes": checks,
            "note": note or None,
            "judge": judge or None,
            "file": file,
            "line": line,
            "recorded": _engine_persistence._now_iso(),  # noqa: SLF001
        }
        # _support_target already validated this occurrence/atom binding.
        judgment_map = typing.cast(dict[str, Any], judgment)
        judgment_map.update(target)
        if resolved_tags is not None:
            judgment_map["evidence_tags"] = resolved_tags
        if directly_verifiable is not None:
            judgment_map["directly_verifiable"] = directly_verifiable
        if unambiguously_attributed is not None:
            judgment_map["unambiguously_attributed"] = unambiguously_attributed
        ledger["entries"][lid] = judgment
        if correction is not None:
            ledger["entries"][lid]["proposed_correction"] = correction
        _engine_persistence._write_project(  # noqa: SLF001
            workdir, "ledger.json", ledger
        )

    response: dict[str, Any] = {
        "recorded": True,
        "ledger_id": lid,
        "verdict": verdict,
        "basis": basis,
        "quotes_found": n_found,
        "quotes": checks,
    }
    if resolved_tags is not None:
        response["evidence_tags"] = resolved_tags
    if directly_verifiable is not None:
        response["directly_verifiable"] = directly_verifiable
    if unambiguously_attributed is not None:
        response["unambiguously_attributed"] = unambiguously_attributed
    return response


def ledger_read(workdir: str) -> dict[str, Any]:
    """Read the support ledger of a manuscript directory."""
    return {
        "path": _engine_persistence._project_path(  # noqa: SLF001
            workdir, "ledger.json"
        ),
        "ledger": _engine_persistence._load_ledger(workdir),  # noqa: SLF001
    }


# %%
def _audit_ledger(workdir: str) -> dict[str, Any]:
    """Load ledger structure, rejecting malformed state instead of skipping it.

    Raises:
        ValueError: Ledger entries or registrations are malformed.
        OSError: The ledger cannot be read.
    """
    ledger = _engine_persistence._load_ledger(workdir)  # noqa: SLF001
    if not isinstance(ledger, dict) or not isinstance(
        ledger.get("entries"), dict
    ):
        raise ValueError("ledger must contain an entries object")
    for entry in ledger["entries"].values():
        if not isinstance(entry, dict) or not {
            "id",
            "key",
            "claim",
            "verdict",
            "basis",
        } <= set(entry):
            raise ValueError("malformed support ledger entry")
        if any(
            not isinstance(entry[name], str)
            for name in ("id", "key", "claim", "verdict", "basis")
        ) or (
            "source_cache_id" in entry
            and not isinstance(entry["source_cache_id"], str)
        ):
            raise ValueError("support ledger identity fields must be strings")
    for entry in ledger["entries"].values():
        quotes = entry.get("quotes", [])
        if not isinstance(quotes, list) or any(
            not isinstance(quote, dict)
            or type(quote.get("found")) is not bool
            or not isinstance(quote.get("text"), str)
            for quote in quotes
        ):
            raise ValueError("malformed stored quotation checks")
        for flag_name in ("directly_verifiable", "unambiguously_attributed"):
            if (
                flag_name in entry
                and entry[flag_name] is not None
                and type(entry[flag_name]) is not bool
            ):
                raise ValueError(f"{flag_name} must be a boolean")
        stored_tags = entry.get("evidence_tags")
        if stored_tags is not None:
            if not isinstance(stored_tags, list) or any(
                not isinstance(item, dict)
                or _engine_structure.normalize_tag(item.get("tag")) is None
                or type(item.get("at")) is not int
                or type(item.get("end")) is not int
                or not isinstance(item.get("source_text"), str)
                for item in stored_tags
            ):
                raise ValueError("malformed stored evidence_tags")
        proposal = entry.get("proposed_correction")
        if proposal is not None:
            if (
                not isinstance(proposal, dict)
                or set(proposal)
                != {
                    "action",
                    "rationale",
                    "replacement_text",
                    "author",
                    "approval",
                    "replacement_verified",
                }
                or proposal["approval"] != "unapproved"
                or proposal["replacement_verified"] is not False
                or proposal["author"] != entry.get("judge")
            ):
                raise ValueError("malformed stored correction proposal")
            _validated_correction(
                {
                    name: proposal[name]
                    for name in ("action", "rationale", "replacement_text")
                },
                entry["verdict"],
                entry.get("occurrence_id"),
                entry.get("judge"),
                sum(quote["found"] for quote in quotes),
            )
    decompositions = ledger.get("decompositions", {})
    if not isinstance(decompositions, dict):
        raise ValueError("decompositions must be an object")
    for registration in decompositions.values():
        if (
            not isinstance(registration, dict)
            or not {
                "sentence_id",
                "tex_path",
                "atoms",
                "decomposition_id",
                "file",
                "claim",
            }
            <= set(registration)
            or not isinstance(registration["atoms"], list)
        ):
            raise ValueError("malformed atomic registration")
        if any(
            not isinstance(registration[name], str)
            for name in (
                "sentence_id",
                "tex_path",
                "decomposition_id",
                "file",
                "claim",
            )
        ):
            raise ValueError(
                "atomic registration identity fields must be strings"
            )
        for atom in registration["atoms"]:
            if (
                not isinstance(atom, dict)
                or not {
                    "atom_id",
                    "text",
                    "kind",
                    "citation_ids",
                }
                <= set(atom)
                or not isinstance(atom["citation_ids"], list)
            ):
                raise ValueError("malformed registered atom")
            if (
                any(
                    not isinstance(atom[name], str)
                    for name in ("atom_id", "text", "kind")
                )
                or any(
                    not isinstance(value, str)
                    for value in atom["citation_ids"]
                )
                or (
                    atom["kind"] == "uncited"
                    and not isinstance(atom.get("reason"), str)
                )
            ):
                raise ValueError("malformed registered atom fields")
    return ledger
