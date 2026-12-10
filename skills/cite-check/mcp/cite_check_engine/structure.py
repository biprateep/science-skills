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
"""Deterministic hierarchical coordinate tagging and prompt-injection escaping.

Splits canonical cached source text into 1-based hierarchical coordinates
`(section_num, paragraph_num, sentence_num)` while preserving exact Unicode
codepoint `(at, end)` spans back into the original input text.
"""

from collections.abc import Mapping, Sequence
import re
from typing import Any

from cite_check_engine import parsing as _engine_parsing

# %%
_HORIZONTAL_RULE_RE = re.compile(r"^(?:##\s*)?(?:---+|\*\*\*+|___+)\s*$")
_PAGE_MARKER_RE = re.compile(r"^#{1,6}\s*Page\s+\d+\s*$", re.IGNORECASE)
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
_BOLD_NUMBERED_HEADING_RE = re.compile(
    r"^\*\*(\d+(?:\.\d+)*\.?\s+\S.+?)\*\*\s*$"
)
_PLAIN_NUMBERED_HEADING_RE = re.compile(
    r"^((?:(?:\d+|[A-Z])(?:\.\d+){0,3}\.?|[IVXLC]+\.)\s+"
    r"[A-Z][A-Za-z0-9\s.,:()&/'\u2013\u2014-]{1,85})$"
)
_AUTHOR_INITIALS_LINE_RE = re.compile(
    r"^[A-Z]\.\s+(?:[A-Z]\.|.*(?:,\s*[A-Z]\.|\band\s+[A-Z]\.))"
)

_UNNUMBERED_SECTION_HEADINGS: frozenset[str] = frozenset(
    {
        "abstract",
        "acknowledgments",
        "acknowledgements",
        "appendices",
        "appendix",
        "background",
        "bibliography",
        "broader impact",
        "conclusion",
        "conclusions",
        "discussion",
        "ethics statement",
        "experimental setup",
        "experiments",
        "introduction",
        "limitations",
        "literature cited",
        "materials and methods",
        "methodology",
        "methods",
        "preliminaries",
        "references",
        "related work",
        "results",
        "results and discussion",
        "summary",
        "supplementary",
        "supplementary information",
        "supplementary material",
        "works cited",
    }
)

_SENT_BOUNDARY_RE = re.compile(
    r"([.!?][\"'\u201d\u2019)\]]*)(\s+)"
    r"(?=[\"'(\[\u201c\u2018\u27e8$0-9\\]|[^\W\d_])"
)

_DOTTED_ABBREV_RE = re.compile(
    r"(?:(?<![A-Za-z0-9\-])(?:e\.g|i\.e|a\.s|i\.i\.d|w\.r\.t|s\.t)\."
    r"|\bet\s+al\."
    r"|\bet\s+seq\.)$",
    re.IGNORECASE,
)

_WORD_ABBREV_RE = re.compile(
    r"(?<![A-Za-z0-9\-])(?:"
    r"fig|figs|eq|eqs|sec|secs|sect|sects|tab|tabs|ref|refs|"
    r"vs|cf|ca|viz|approx|resp|"
    r"dr|prof|mr|ms|mrs|jr|sr|no|nos|vol|pp|p|ed|eds|ch|chap|"
    r"thm|lem|prop|cor|def|alg|app|sp|spp|st|univ|inc|ltd|co|corp|"
    r"est|assoc|phd|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|"
    r"phys|rev|astrophys|astron|ann|proc|ser|lett|suppl|min|max"
    r")\.$",
    re.IGNORECASE,
)

_SINGLE_INITIAL_RE = re.compile(r"(?<![A-Za-z0-9\-])[A-Z]\.$")
_SCI_SYMBOL_START_RE = re.compile(r"[a-z]{1,4}(?:[A-Z0-9]|-[A-Z])")
_CURRENCY_WORD_RE = re.compile(
    r"\b(?:million|billion|trillion|thousand|usd|cad|aud|dollars?)\b",
    re.IGNORECASE,
)
_BARE_ORDINAL_RE = re.compile(r"^\d+\.$")
_TAG_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


# %%
def _collapse_ws(text: str) -> str:
    """Collapse internal runs of whitespace for clean single-line display."""
    return re.sub(r"\s+", " ", text).strip()


def _trim_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    """Trim leading/trailing whitespace by adjusting exact offsets."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else None


def _next_non_empty_content(
    line_spans: Sequence[tuple[int, int, str]], index: int
) -> str:
    """Return the next stripped content line after `index`, skipping rules."""
    for pos in range(index + 1, len(line_spans)):
        cand = line_spans[pos][2].strip()
        if (
            not cand
            or _HORIZONTAL_RULE_RE.match(cand)
            or _PAGE_MARKER_RE.match(cand)
        ):
            continue
        return cand
    return ""


def _detect_heading(stripped: str, next_non_empty: str) -> str | None:
    """Return cleaned heading text if `stripped` is a section heading."""
    if not stripped:
        return None
    if _HORIZONTAL_RULE_RE.match(stripped) or _PAGE_MARKER_RE.match(stripped):
        return None
    md_match = _MD_HEADING_RE.match(stripped)
    if md_match:
        heading = md_match.group(1).strip()
        heading = re.sub(r"^\*\*(.+)\*\*$", r"\1", heading).strip()
        return heading.replace(r"\.", ".")
    bold_match = _BOLD_NUMBERED_HEADING_RE.match(stripped)
    if bold_match:
        return bold_match.group(1).replace(r"\.", ".").strip()
    if (
        len(stripped) > 100
        or stripped.endswith((".", ",", ";", ":"))
        or any(ch in stripped for ch in ("=", ">", "<", "{", "}"))
    ):
        return None
    if next_non_empty and next_non_empty[0].islower():
        return None
    if stripped.lower() in _UNNUMBERED_SECTION_HEADINGS:
        return stripped
    if _AUTHOR_INITIALS_LINE_RE.match(stripped):
        return None
    plain_match = _PLAIN_NUMBERED_HEADING_RE.match(stripped)
    if plain_match and len(stripped.split()) <= 12:
        return plain_match.group(1).strip()
    return None


def _ends_with_guarded_abbrev(prefix: str) -> bool:
    """Return True if `prefix` ends with a protected scientific abbreviation."""
    if not prefix.endswith("."):
        return False
    if _DOTTED_ABBREV_RE.search(prefix):
        return True
    if _WORD_ABBREV_RE.search(prefix):
        return True
    if _SINGLE_INITIAL_RE.search(prefix):
        return True
    return False


def _starts_sentence_char(para: str, pos: int) -> bool:
    """Return True if `para[pos:]` plausibly begins a new sentence."""
    if pos >= len(para):
        return False
    ch = para[pos]
    if ch.islower():
        return _SCI_SYMBOL_START_RE.match(para, pos) is not None
    return True


def _is_currency_dollar_span(para: str, start: int, end: int) -> bool:
    """Return True if a `$...$` regex match is currency rather than math."""
    raw = para[start:end]
    if (
        len(raw) < 3
        or not raw.startswith("$")
        or raw.startswith("$$")
        or not raw.endswith("$")
    ):
        return False
    inner = raw[1:-1]
    if not inner[0].isdigit():
        return False
    if end < len(para) and para[end].isdigit():
        return True
    if inner[-1].isspace():
        return True
    if _CURRENCY_WORD_RE.search(inner):
        return True
    return len(raw) > 40 and "\\" not in inner


def split_sentence_spans(
    text: str, start: int = 0, end: int | None = None
) -> list[tuple[int, int]]:
    """Split `text[start:end]` into exact `(at, end)` sentence spans.

    Guards against false splits on scientific abbreviations (`et al.`, `Fig.`,
    `Figs.`, `Eq.`, `Eqs.`, `Sec.`, `Tab.`, `Ref.`, `e.g.`, `i.e.`, `vs.`,
    `cf.`, `Dr.`, `Prof.`, `No.`, etc.), decimal numbers, single initials,
    leading list ordinals, and inline LaTeX math expressions.

    Args:
        text: Full source text string.
        start: Start Unicode codepoint offset into `text`.
        end: Exclusive end Unicode codepoint offset into `text` (defaults to
            `len(text)`).

    Returns:
        Ordered list of `(at, end)` tuples where `text[at:end]` is each exact
        verbatim sentence without leading or trailing whitespace.
    """
    if end is None:
        end = len(text)
    trimmed = _trim_span(text, start, end)
    if trimmed is None:
        return []
    base, limit = trimmed
    para = text[base:limit]
    # Accessing internal TeX math regex keeps math splitting consistent across
    # the engine without duplicating the pattern, while filtering currency `$`.
    math_spans: list[tuple[int, int]] = []
    scan_pos = 0
    while scan_pos < len(para):
        math_match = _engine_parsing._TEX_MATH.search(  # noqa: SLF001
            para, scan_pos
        )
        if math_match is None:
            break
        if _is_currency_dollar_span(para, math_match.start(), math_match.end()):
            # Leave the closing `$` unconsumed in case it opens real math.
            scan_pos = max(math_match.end() - 1, math_match.start() + 1)
            continue
        math_spans.append((math_match.start(), math_match.end()))
        scan_pos = math_match.end()

    spans: list[tuple[int, int]] = []
    sent_start = 0
    for match in _SENT_BOUNDARY_RE.finditer(para):
        punct = match.group(1)
        boundary = match.start(2)
        next_pos = match.end()
        if any(m_start < boundary < m_end for m_start, m_end in math_spans):
            continue
        if not _starts_sentence_char(para, next_pos):
            continue
        candidate = para[sent_start:boundary]
        cand_stripped = candidate.strip()
        if _BARE_ORDINAL_RE.fullmatch(cand_stripped):
            continue
        if punct.startswith("."):
            dot_prefix = para[sent_start : match.start() + 1]
            if _ends_with_guarded_abbrev(dot_prefix):
                continue
        span = _trim_span(text, base + sent_start, base + boundary)
        if span is not None:
            spans.append(span)
        sent_start = next_pos

    tail = _trim_span(text, base + sent_start, limit)
    if tail is not None:
        spans.append(tail)
    return spans


# %%
def parse_document_structure(text: str) -> dict[str, Any]:
    """Parse canonical source text into 1-based hierarchical coordinates.

    Assigns every section, paragraph, and sentence stable 1-based coordinates
    `(section_num, paragraph_num, sentence_num)` with exact Unicode codepoint
    `(at, end)` offsets into `text`, so `text[at:end]` always equals the exact
    verbatim substring.

    Args:
        text: Canonical cached source text.

    Returns:
        Dictionary with keys `sections`, `sentences`, `tag_map`, `n_sections`,
        `n_paragraphs`, and `n_sentences`. `tag_map` maps `(s, p)` and
        `(s, p, sent)` integer tuples to span dictionaries containing `tag`,
        `at`, `end`, and `text`.
    """
    if not text or not text.strip():
        return {
            "sections": [],
            "sentences": [],
            "tag_map": {},
            "n_sections": 0,
            "n_paragraphs": 0,
            "n_sentences": 0,
        }

    line_spans: list[tuple[int, int, str]] = []
    pos = 0
    for raw_line in text.splitlines(keepends=True):
        content = raw_line.rstrip("\r\n")
        line_spans.append((pos, pos + len(content), content))
        pos += len(raw_line)

    raw_sections: list[tuple[str, list[tuple[int, int, bool]]]] = []
    cur_heading = ""
    cur_blocks: list[tuple[int, int, bool]] = []
    para_start: int | None = None
    para_end: int | None = None

    def _flush_para() -> None:
        nonlocal para_start, para_end
        if para_start is not None and para_end is not None:
            trimmed = _trim_span(text, para_start, para_end)
            if trimmed is not None:
                cur_blocks.append((trimmed[0], trimmed[1], False))
        para_start = None
        para_end = None

    def _flush_section() -> None:
        nonlocal cur_heading, cur_blocks
        _flush_para()
        if cur_blocks:
            raw_sections.append((cur_heading, cur_blocks))
        cur_heading = ""
        cur_blocks = []

    for idx, (line_start, line_end, content) in enumerate(line_spans):
        stripped = content.strip()
        if (
            not stripped
            or _HORIZONTAL_RULE_RE.match(stripped)
            or _PAGE_MARKER_RE.match(stripped)
        ):
            _flush_para()
            continue
        next_non_empty = _next_non_empty_content(line_spans, idx)
        heading = _detect_heading(stripped, next_non_empty)
        if heading is not None:
            _flush_section()
            cur_heading = heading
            trimmed_heading = _trim_span(text, line_start, line_end)
            if trimmed_heading is not None:
                cur_blocks.append(
                    (trimmed_heading[0], trimmed_heading[1], True)
                )
            continue
        if para_start is None:
            para_start = line_start
        para_end = line_end

    _flush_section()

    sections: list[dict[str, Any]] = []
    all_sentences: list[dict[str, Any]] = []
    tag_map: dict[tuple[int, ...], dict[str, Any]] = {}
    total_paragraphs = 0

    for sec_num, (heading, blocks) in enumerate(raw_sections, start=1):
        paragraphs: list[dict[str, Any]] = []
        para_num = 0
        for blk_start, blk_end, is_heading in blocks:
            if is_heading:
                sent_spans = [(blk_start, blk_end)]
            else:
                sent_spans = split_sentence_spans(text, blk_start, blk_end)
            if not sent_spans:
                continue
            para_num += 1
            total_paragraphs += 1
            para_at = sent_spans[0][0]
            para_end_pos = sent_spans[-1][1]
            para_text = text[para_at:para_end_pos]
            para_tag = [sec_num, para_num]

            sent_entries: list[dict[str, Any]] = []
            for sent_num, (s_at, s_end) in enumerate(sent_spans, start=1):
                sent_text = text[s_at:s_end]
                sent_tag = [sec_num, para_num, sent_num]
                sent_entry: dict[str, Any] = {
                    "section_num": sec_num,
                    "paragraph_num": para_num,
                    "sentence_num": sent_num,
                    "tag": sent_tag,
                    "at": s_at,
                    "end": s_end,
                    "text": sent_text,
                    "is_heading": is_heading,
                }
                sent_entries.append(sent_entry)
                all_sentences.append(sent_entry)
                tag_map[(sec_num, para_num, sent_num)] = {
                    "tag": list(sent_tag),
                    "at": s_at,
                    "end": s_end,
                    "text": sent_text,
                }

            tag_map[(sec_num, para_num)] = {
                "tag": list(para_tag),
                "at": para_at,
                "end": para_end_pos,
                "text": para_text,
            }
            paragraphs.append(
                {
                    "section_num": sec_num,
                    "paragraph_num": para_num,
                    "tag": para_tag,
                    "at": para_at,
                    "end": para_end_pos,
                    "text": para_text,
                    "sentences": sent_entries,
                }
            )
        if paragraphs:
            sections.append(
                {
                    "section_num": sec_num,
                    "heading": heading,
                    "paragraphs": paragraphs,
                }
            )

    return {
        "sections": sections,
        "sentences": all_sentences,
        "tag_map": tag_map,
        "n_sections": len(sections),
        "n_paragraphs": total_paragraphs,
        "n_sentences": len(all_sentences),
    }


# %%
def format_tag(tag: Sequence[int]) -> str:
    """Format a 2- or 3-integer coordinate tag as `[s,p]` or `[s,p,sent]`."""
    return "[" + ",".join(str(part) for part in tag) + "]"


def render_tagged_span(sentences: Sequence[Mapping[str, Any]]) -> str:
    """Render a sequence of sentence dicts prefixed with `[s,p,sent]`.

    Sentences sharing the same `(section_num, paragraph_num)` are separated by
    single newlines; paragraph transitions are separated by blank lines.

    Args:
        sentences: Ordered sequence of sentence dicts containing `tag` and
            `text`.

    Returns:
        Deterministic tagged text string.
    """
    if not sentences:
        return ""
    blocks: list[list[str]] = []
    prev_para: tuple[int, int] | None = None
    for sent in sentences:
        tag = sent["tag"]
        para_key = (int(tag[0]), int(tag[1]))
        rendered = f"{format_tag(tag)} {_collapse_ws(str(sent['text']))}"
        if prev_para is None or para_key != prev_para:
            blocks.append([rendered])
            prev_para = para_key
        else:
            blocks[-1].append(rendered)
    return "\n\n".join("\n".join(lines) for lines in blocks)


def render_tagged_text(doc_or_text: str | Mapping[str, Any]) -> str:
    """Render an entire document with `[s,p,sent]` coordinate prefixes.

    Args:
        doc_or_text: Either raw source text or a parsed dict returned by
            `parse_document_structure`.

    Returns:
        Full coordinate-tagged document string.
    """
    doc = (
        parse_document_structure(doc_or_text)
        if isinstance(doc_or_text, str)
        else doc_or_text
    )
    return render_tagged_span(doc.get("sentences", []))


def normalize_tag(raw_tag: Any) -> tuple[int, ...] | None:
    """Validate and convert a raw `[s, p]` or `[s, p, sent]` tag to a tuple.

    Rejects booleans, floats, strings, non-positive integers, and lengths other
    than 2 or 3.

    Args:
        raw_tag: Candidate coordinate tag from caller input.

    Returns:
        Normalized 2- or 3-tuple of positive ints, or None if malformed.
    """
    if not isinstance(raw_tag, (list, tuple)) or len(raw_tag) not in (2, 3):
        return None
    parts: list[int] = []
    for item in raw_tag:
        if type(item) is not int or item < 1:
            return None
        parts.append(item)
    return tuple(parts)


def resolve_tag(
    doc: Mapping[str, Any], raw_tag: Any
) -> dict[str, Any] | None:
    """Look up a single `[s, p]` or `[s, p, sent]` tag in `doc['tag_map']`.

    Args:
        doc: Parsed structure dict from `parse_document_structure`.
        raw_tag: Candidate 2- or 3-element integer coordinate tag.

    Returns:
        Span dictionary (`tag`, `at`, `end`, `text`) if valid and present, else
        None.
    """
    key = normalize_tag(raw_tag)
    if key is None:
        return None
    tag_map = doc.get("tag_map")
    if not isinstance(tag_map, Mapping):
        return None
    entry = tag_map.get(key)
    if entry is None:
        return None
    return {
        "tag": list(entry["tag"]),
        "at": entry["at"],
        "end": entry["end"],
        "text": entry["text"],
    }


def resolve_evidence_tags(
    text: str,
    evidence_tags: Sequence[Any],
    doc: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministically resolve evidence tags into exact verbatim source spans.

    Args:
        text: Canonical cached source text.
        evidence_tags: Sequence of `[s, p]` or `[s, p, sent]` integer tags.
        doc: Optional pre-parsed structure from
            `parse_document_structure(text)`.

    Returns:
        Tuple `(resolved, invalid)`:
        - `resolved`: Deduplicated list of dicts with `tag`, `at`, `end`, and
          `source_text` (always equal to `text[at:end]`).
        - `invalid`: List of dicts with `tag` and `reason` for every malformed
          or out-of-range tag.
    """
    parsed = doc if doc is not None else parse_document_structure(text)
    resolved: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    seen: set[tuple[int, ...]] = set()
    for raw_tag in evidence_tags:
        key = normalize_tag(raw_tag)
        if key is None:
            invalid.append(
                {
                    "tag": raw_tag,
                    "reason": (
                        "expected [section, paragraph] or "
                        "[section, paragraph, sentence] of positive integers"
                    ),
                }
            )
            continue
        entry = resolve_tag(parsed, key)
        if entry is None:
            invalid.append(
                {
                    "tag": list(key),
                    "reason": "coordinate tag not found in source text",
                }
            )
            continue
        if key in seen:
            continue
        seen.add(key)
        at, end = entry["at"], entry["end"]
        source_text = text[at:end]
        resolved.append(
            {
                "tag": list(key),
                "at": at,
                "end": end,
                "source_text": source_text,
            }
        )
    return resolved, invalid


# %%
def wrap_untrusted(
    text: str,
    tag: str,
    escape_tags: tuple[str, ...] = (),
) -> str:
    r"""Wrap untrusted text in `<tag>...</tag>` while escaping closing tags.

    Deterministically neutralizes any closing XML tag `</tag` (case-insensitive,
    with optional interior whitespace) and any additional closing tags named in
    `escape_tags` by replacing `</` with `<\/` so untrusted source or
    manuscript content cannot close delimiter blocks or spoof sibling blocks.

    Args:
        text: Untrusted text (e.g. cited paper text, claims, or context).
        tag: Outer XML wrapper tag name (e.g. `cited_paper`, `claims`).
        escape_tags: Additional sibling tag names whose closing tags must also
            be escaped inside `text`.

    Returns:
        Wrapped string `<tag>\n<escaped>\n</tag>`.

    Raises:
        ValueError: If `tag` or any non-empty item in `escape_tags` is not a
            valid XML tag identifier.
    """
    clean_tag = tag.strip()
    if not clean_tag or not _TAG_NAME_RE.fullmatch(clean_tag):
        raise ValueError(f"invalid wrapper tag name: {tag!r}")
    all_tags: list[str] = [clean_tag]
    for extra in escape_tags:
        stripped = extra.strip()
        if not stripped:
            continue
        if not _TAG_NAME_RE.fullmatch(stripped):
            raise ValueError(f"invalid escape tag name: {extra!r}")
        if stripped.lower() not in {t.lower() for t in all_tags}:
            all_tags.append(stripped)
    pattern = "|".join(re.escape(name) for name in all_tags)
    escaped = re.sub(
        rf"</(\s*(?:{pattern}))",
        r"<\/\1",
        text,
        flags=re.IGNORECASE,
    )
    return f"<{clean_tag}>\n{escaped}\n</{clean_tag}>"
