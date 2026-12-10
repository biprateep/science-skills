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
# # Deterministic PDF Cleaning, JATS/GROBID XML, and Citation Link Parsing
#
# Pure-Python deterministic cleaning utilities for extracted PDF pages, PMC OA
# JATS XML, OpenAlex GROBID TEI XML, and publisher landing-page citation PDF
# links. Zero LLM calls and zero third-party runtime dependencies.

# %% Imports
from collections.abc import Sequence
import html.parser
import re
import urllib.parse
import xml.etree.ElementTree as ET

# %% [markdown]
# ## Normalization Pass Registry and Patterns
#
# Constants naming every normalization pass recorded in source snapshot
# metadata, plus compiled regular expressions for PDF artifact stripping.

# %% Constants and compiled patterns
BASE_NORMALIZATION_PASSES: frozenset[str] = frozenset({
    "whitespace",
    "line-dehyphenation",
    "references-removed",
})

PDF_CLEANING_PASSES: frozenset[str] = frozenset({
    "cover-page-removed",
    "running-headers-removed",
    "copyright-footer-removed",
    "draft-line-numbers-removed",
    "pua-normalized",
    "orcid-removed",
    "paragraph-breaks-recovered",
})

ALL_NORMALIZATION_PASSES: frozenset[str] = (
    BASE_NORMALIZATION_PASSES | PDF_CLEANING_PASSES
)

_PAGE_MARKER_RE = re.compile(r"^#{1,3}\s*Page\s+(\d+)\s*$", re.IGNORECASE)
_DRAFT_LINE_RE = re.compile(r"^\s*\d{1,5}\s*$")
_PUA_CHARS_RE = re.compile(r"[\ue000-\uf8ff]+")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")

_ORCID_HEADER_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?ORCID\s+iDs?\s*$",
    re.IGNORECASE,
)
_ORCID_LINE_RE = re.compile(
    r"^\s*(?:ORCID\s+iDs?|.*https?\s*:\s*//\s*orcid\.org\s*/"
    r"\s*\d{4}-\d{4}-.*)$",
    re.IGNORECASE,
)
_ORCID_INCOMPLETE_URL_RE = re.compile(
    r"https?\s*:\s*//\s*orcid\.org\s*/\s*\d{4}-\d{4}-(?:\d{4}-)?\s*$",
    re.IGNORECASE,
)
_INLINE_ORCID_URL_RE = re.compile(
    r"\s*\(?https?\s*:\s*//\s*orcid\.org\s*/\s*\d{4}-\d{4}-"
    r"(?:\d{4}-\d{3}[\dXx]|\d{4}-?)?\)?",
    re.IGNORECASE,
)
_ORCID_CONTINUATION_RE = re.compile(r"^\s*(?:\d{4}-)?\d{3}[\dXx]\s*$")

_REPO_COVER_PAGE_RE = re.compile(
    r"\b(?:HAL\s+Id:\s*hal-\d+"
    r"|SSRN\b.*Electronic\s+Paper"
    r"|ssrn\.com/abstract=\d+"
    r"|researchgate\.net/publication/\d+"
    r"|See\s+discussions,\s+stats,\s+and\s+author\s+profiles\s+for\s+this"
    r"\s+publication)",
    re.IGNORECASE | re.DOTALL,
)
_RUNNING_HEADER_NUM_RE = re.compile(
    r"^(?:\d{1,4}\s+[A-Z][A-Z0-9\s.,&'\u2013\u2014-]{2,65}"
    r"|[A-Z][A-Z0-9\s.,&'\u2013\u2014-]{2,65}\s+\d{1,4}|\d{1,4})$"
)
_COPYRIGHT_FOOTER_RE = re.compile(
    r"^(?:\u00a9|\(c\)|c)\s*(?:19|20)\d{2}\b.*"
    r"(?:Publishers?|Press|Foundation|Society|Rights\s+Reserved|"
    r"Springer|Elsevier|ACM|IEEE|Nature|Wiley|Oxford|Cambridge)",
    re.IGNORECASE,
)
_EDGE_NUM_RE = re.compile(r"^\d{1,4}\s+|\s+\d{1,4}$")

_ABBREV_END_RE = re.compile(
    r"(?:\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec|Gov|Gen|Hon|Dr|Prof"
    r"|Mr|Ms|Mrs|Jr|Sr|Co|Corp|Inc|Ltd|vs|e\.g|i\.e|ca|cf|Vol|Ed|Eds|Pp|Fig"
    r"|Figs|Tab|Eq|Eqs|Sec|Secs|Sect|Sects|Thm|Lem|Prop|Cor|Def|Alg|sp|spp"
    r"|PhD|Univ|Assoc|Est|App|SOM|Ma|al|a\.s|i\.i\.d|w\.r\.t|s\.t)\."
    r"|(?:\b[A-Z][a-z]+|\b(?:[A-Z]\.\s*)+)\s+[A-Z]\.)$"
)
_SENTENCE_END_RE = re.compile(r"[.?!]['\"\u201d)\]]*$")
_ABSTRACT_HEADING_RE = re.compile(
    r"^(?:#{1,3}\s*)?\*{0,2}Abstract\*{0,2}(?:\s*[.:\u2014\u2013-]\s*(.*))?$",
    re.IGNORECASE,
)
_KEYWORDS_LINE_RE = re.compile(
    r"^(?:\*{0,2})(?:Keywords?|Key\s+words)(?:\*{0,2})\s*[.:\u2014\u2013-]",
    re.IGNORECASE,
)
_PLAIN_NUMBERED_HEADING_RE = re.compile(
    r"^((?:(?:\d+|[A-Z])(?:\.\d+){0,3}\.?|[IVXLC]+\.)\s+"
    r"[A-Z][A-Za-z0-9\s.,:()&/'\u2013\u2014-]{1,85})$"
)
_AUTHOR_INITIALS_LINE_RE = re.compile(
    r"^[A-Z]\.\s+(?:[A-Z]\.|.*(?:,\s*[A-Z]\.|\band\s+[A-Z]\.))"
)
_PARA_STARTER_RE = re.compile(
    r"^(?:Definition|Theorem|Lemma|Proposition|Corollary|Proof|Remark|Example)"
    r"\s*(?:\d+(?:\.\d+)*)?[.:]\s+"
)
_STANDALONE_REF_HEADING_RE = re.compile(
    r"^\s*(?:#{1,3}\s*)?(?:\*\*)?(?:\d+\\?\.?\s*)?"
    r"(?:R\s*E\s*F\s*E\s*R\s*E\s*N\s*C\s*E\s*S"
    r"|References(?:\s+and\s+Notes)?"
    r"|Full\s+Scientific\s+References"
    r"|Literature\s+Cited"
    r"|Works\s+Cited"
    r"|Bibliography)(?:\*\*)?\s*$",
    re.IGNORECASE,
)
_UNNUMBERED_SECTION_HEADINGS: frozenset[str] = frozenset({
    "introduction",
    "background",
    "related work",
    "preliminaries",
    "methods",
    "methodology",
    "experiments",
    "results",
    "discussion",
    "conclusion",
    "conclusions",
    "acknowledgments",
    "acknowledgements",
})

_LINE_WRAP_HYPHEN_RE = re.compile(r"(\w)[-\u2010\u2011]\n(?=[a-z])")
_SOFT_HYPHEN_RE = re.compile(r"([A-Za-z])\xad\s*([a-z])")
_TRAILING_REFS_RE = re.compile(
    r"\n\s*(?:\d+\.?\s*)?"
    r"(?:References|REFERENCES|Bibliography|BIBLIOGRAPHY)\s*\n"
)

# %% [markdown]
# ## Line and Page Cleaning Helpers
#
# Deterministic helpers for normalizing page edges, stripping PUA glyphs,
# ORCID blocks, LaTeX draft line numbers, and recovering wrapped paragraphs.


# %% Page-edge and heading helpers
def _norm_edge(line: str) -> str:
    """Normalize a candidate header/footer line by stripping page numbers."""
    stripped = _EDGE_NUM_RE.sub("", line.strip())
    return re.sub(r"\s+", " ", stripped).lower().strip()


def _next_non_empty_line(
    lines: Sequence[str], start_idx: int, fallback: str = ""
) -> str:
    """Return the first non-empty content line strictly after `start_idx`."""
    for idx in range(start_idx + 1, len(lines)):
        candidate = lines[idx].strip()
        if (
            not candidate
            or re.match(r"^(?:##\s*)?---\s*$", candidate)
            or _PAGE_MARKER_RE.match(candidate)
        ):
            continue
        return candidate
    return fallback.strip()


def _is_plain_section_heading(
    stripped: str, next_non_empty: str = ""
) -> str | None:
    """Return heading text if `stripped` is an un-hashed section heading."""
    if (
        not stripped
        or len(stripped) > 90
        or stripped.endswith((".", ",", ";", ":"))
    ):
        return None
    if next_non_empty and next_non_empty[0].islower():
        return None
    if any(ch in stripped for ch in ("=", ">", "<", "{", "}")):
        return None
    if stripped.lower() in _UNNUMBERED_SECTION_HEADINGS:
        return stripped
    if _AUTHOR_INITIALS_LINE_RE.match(stripped):
        return None
    match = _PLAIN_NUMBERED_HEADING_RE.match(stripped)
    if match and len(stripped.split()) <= 12:
        if _RUNNING_HEADER_NUM_RE.match(stripped):
            return None
        return match.group(1).strip()
    return None


# %% Line-level artifact stripping
def _clean_line_artifacts(
    lines: Sequence[str],
    *,
    strip_draft_numbers: bool,
) -> tuple[list[str], set[str]]:
    """Strip PUA glyphs, ORCID blocks, and optional LaTeX draft line numbers."""
    cleaned: list[str] = []
    passes: set[str] = set()
    in_orcid_block = False
    prev_was_orcid = False

    for raw_line in lines:
        line = raw_line.replace("\x0c", "")
        if _PUA_CHARS_RE.search(line):
            line = _PUA_CHARS_RE.sub(" ", line)
            line = _MULTI_SPACE_RE.sub(" ", line).strip()
            passes.add("pua-normalized")
        if _ORCID_HEADER_RE.match(line):
            in_orcid_block = True
            prev_was_orcid = False
            passes.add("orcid-removed")
            continue
        if prev_was_orcid and _ORCID_CONTINUATION_RE.match(line):
            prev_was_orcid = False
            passes.add("orcid-removed")
            continue
        prev_was_orcid = False
        if in_orcid_block:
            if not line.strip():
                cleaned.append(line)
                continue
            if _ORCID_LINE_RE.match(line):
                prev_was_orcid = bool(_ORCID_INCOMPLETE_URL_RE.search(line))
                passes.add("orcid-removed")
                continue
            in_orcid_block = False
        elif _INLINE_ORCID_URL_RE.search(line):
            prev_was_orcid = bool(_ORCID_INCOMPLETE_URL_RE.search(line))
            line = _INLINE_ORCID_URL_RE.sub("", line)
            line = _MULTI_SPACE_RE.sub(" ", line).strip()
            passes.add("orcid-removed")
            if not line:
                continue
        if strip_draft_numbers and _DRAFT_LINE_RE.fullmatch(line):
            passes.add("draft-line-numbers-removed")
            continue
        cleaned.append(line)
    return cleaned, passes


# %% Paragraph-break recovery
def _insert_paragraph_breaks(
    lines: Sequence[str], trailing_next_line: str = ""
) -> tuple[list[str], bool]:
    """Recover paragraph breaks from median line widths on single-wrap pages."""
    prose_lens = sorted(
        len(line.strip())
        for line in lines
        if len(line.strip()) >= 40 and not line.strip().startswith("#")
    )
    median_len = prose_lens[len(prose_lens) // 2] if len(prose_lens) >= 3 else 0
    out: list[str] = []
    inserted = False

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            if out and out[-1]:
                out.append("")
            continue
        next_non_empty = _next_non_empty_line(lines, idx, trailing_next_line)
        if out and out[-1]:
            if (
                _PARA_STARTER_RE.match(stripped)
                or _KEYWORDS_LINE_RE.match(stripped)
                or _ABSTRACT_HEADING_RE.match(stripped)
                or _STANDALONE_REF_HEADING_RE.match(stripped)
                or _is_plain_section_heading(stripped, next_non_empty)
                is not None
            ):
                out.append("")
                inserted = True
            elif (
                median_len > 0
                and len(out[-1].strip()) < 0.84 * median_len
                and _SENTENCE_END_RE.search(out[-1].strip())
                and not _ABBREV_END_RE.search(out[-1].strip())
                and not stripped[0].islower()
                and _is_plain_section_heading(out[-1].strip(), stripped) is None
            ):
                out.append("")
                inserted = True
        out.append(line)
    return out, inserted


# %% Final whitespace, dehyphenation, and trailing references pass
def _finalize_cleaned_text(
    text: str, extra_passes: Sequence[str]
) -> tuple[str, list[str]]:
    """Apply dehyphenation, whitespace cleanup, and reference stripping."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.replace("\x0c", "\n")
    cleaned = _LINE_WRAP_HYPHEN_RE.sub(r"\1", cleaned)
    cleaned = _SOFT_HYPHEN_RE.sub(r"\1\2", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)

    passes: list[str] = ["whitespace", "line-dehyphenation"]
    last_ref = None
    for match in _TRAILING_REFS_RE.finditer(cleaned):
        last_ref = match
    if last_ref is not None and last_ref.start() > 0.6 * len(cleaned):
        cleaned = cleaned[: last_ref.start()]
        passes.append("references-removed")

    for name in extra_passes:
        if name not in passes:
            passes.append(name)
    return cleaned.strip(), passes


# %% [markdown]
# ## Public PDF Cleaning API
#
# `clean_pdf_pages` cleans page-segmented PDF output (preserving raw page
# intake facts in `quality.py`), while `clean_extracted_text` cleans already
# joined text streams or page-marked Markdown.


# %% Page-level PDF cleaner
def clean_pdf_pages(pages: Sequence[str]) -> tuple[str, list[str]]:
    """Clean extracted PDF page strings and report applied passes.

    Strips repository cover pages (HAL/SSRN/ResearchGate), statistically
    repeated running headers and footers, publisher copyright footers, LaTeX
    draft line numbers, Unicode Private Use Area glyphs, and ORCID blocks,
    then recovers wrapped paragraph breaks from median line widths.
    Preserves Unicode replacement glyphs (U+FFFD) and control characters so
    downstream quality checks remain intact.

    Args:
        pages: Ordered sequence of raw text strings, one per PDF page.

    Returns:
        A tuple `(cleaned_text, applied_passes)` where `applied_passes`
        lists every normalization pass applied in deterministic order.
    """
    if not pages:
        return "", ["whitespace", "line-dehyphenation"]

    applied: list[str] = []
    page_lines: list[list[str]] = [
        page.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        for page in pages
    ]

    if (
        len(page_lines) >= 2
        and _REPO_COVER_PAGE_RE.search("\n".join(page_lines[0]))
        and any(any(line.strip() for line in rest) for rest in page_lines[1:])
    ):
        page_lines = page_lines[1:]
        applied.append("cover-page-removed")

    edge_counts: dict[str, int] = {}
    sample_pages = page_lines[1:] if len(page_lines) >= 3 else page_lines
    for lines in sample_pages:
        non_empty = [line.strip() for line in lines if line.strip()]
        if not non_empty:
            continue
        candidates = {_norm_edge(non_empty[0]), _norm_edge(non_empty[-1])}
        for norm in candidates:
            if 3 <= len(norm) <= 70:
                edge_counts[norm] = edge_counts.get(norm, 0) + 1

    trimmed_pages: list[list[str]] = []
    removed_running = False
    removed_copyright = False
    for page_idx, lines in enumerate(page_lines):
        trimmed = list(lines)
        while trimmed and not trimmed[0].strip():
            trimmed.pop(0)
        while trimmed and not trimmed[-1].strip():
            trimmed.pop()

        if trimmed:
            top = trimmed[0].strip()
            top_next = _next_non_empty_line(trimmed, 0)
            repeated_top = edge_counts.get(_norm_edge(top), 0) >= 2
            if repeated_top or (
                page_idx >= 1
                and _RUNNING_HEADER_NUM_RE.match(top)
                and _is_plain_section_heading(top, top_next) is None
            ):
                trimmed.pop(0)
                removed_running = True

        if trimmed:
            bot = trimmed[-1].strip()
            repeated_bot = edge_counts.get(_norm_edge(bot), 0) >= 2
            if _COPYRIGHT_FOOTER_RE.match(bot):
                trimmed.pop()
                removed_copyright = True
            elif repeated_bot or (
                page_idx >= 1
                and _RUNNING_HEADER_NUM_RE.match(bot)
                and _is_plain_section_heading(bot) is None
            ):
                trimmed.pop()
                removed_running = True

        trimmed_pages.append(trimmed)

    if removed_running:
        applied.append("running-headers-removed")
    if removed_copyright:
        applied.append("copyright-footer-removed")

    digit_line_count = 0
    for lines in trimmed_pages:
        for line in lines:
            if _DRAFT_LINE_RE.fullmatch(line):
                digit_line_count += 1
    strip_draft_numbers = digit_line_count >= 2

    artifact_passes: set[str] = set()
    cleaned_pages: list[list[str]] = []
    for lines in trimmed_pages:
        cleaned_lines, page_passes = _clean_line_artifacts(
            lines, strip_draft_numbers=strip_draft_numbers
        )
        artifact_passes.update(page_passes)
        cleaned_pages.append(cleaned_lines)

    for pass_name in (
        "draft-line-numbers-removed",
        "pua-normalized",
        "orcid-removed",
    ):
        if pass_name in artifact_passes:
            applied.append(pass_name)

    recovered_pages: list[str] = []
    recovered_any = False
    for page_idx, lines in enumerate(cleaned_pages):
        trailing_next = ""
        for later in cleaned_pages[page_idx + 1 :]:
            candidate = _next_non_empty_line(later, -1)
            if candidate:
                trailing_next = candidate
                break
        broken, inserted = _insert_paragraph_breaks(lines, trailing_next)
        if inserted:
            recovered_any = True
        recovered_pages.append("\n".join(broken))

    if recovered_any:
        applied.append("paragraph-breaks-recovered")

    joined = "\n".join(page for page in recovered_pages if page.strip())
    return _finalize_cleaned_text(joined, applied)


# %% Stream-level text cleaner
def clean_extracted_text(
    text: str, *, is_pdf: bool = False
) -> tuple[str, list[str]]:
    """Clean extracted source text and report applied normalization passes.

    Automatically splits on `## Page N` markers or form-feed (U+000C) page
    breaks when multiple pages are present, delegating to `clean_pdf_pages`.
    Otherwise applies line-level artifact cleaning without modifying clean
    plain text or hiding corruption glyphs.

    Args:
        text: Extracted raw text or page-marked Markdown string.
        is_pdf: True when `text` came from a PDF without explicit page
            boundaries, enabling median-width paragraph-break recovery.

    Returns:
        A tuple `(cleaned_text, applied_passes)` with deterministic pass names.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if any(_PAGE_MARKER_RE.match(line.strip()) for line in lines):
        pages: list[list[str]] = []
        current: list[str] = []
        for line in lines:
            if _PAGE_MARKER_RE.match(line.strip()):
                if current:
                    pages.append(current)
                current = []
            else:
                current.append(line)
        if current:
            pages.append(current)
        if pages:
            return clean_pdf_pages(["\n".join(page) for page in pages])

    if "\x0c" in normalized:
        ff_pages = normalized.split("\x0c")
        if len(ff_pages) >= 2 and any(part.strip() for part in ff_pages):
            return clean_pdf_pages(ff_pages)

    digit_line_count = sum(
        1 for line in lines if _DRAFT_LINE_RE.fullmatch(line)
    )
    cleaned_lines, artifact_passes = _clean_line_artifacts(
        lines, strip_draft_numbers=digit_line_count >= 2
    )
    applied: list[str] = []
    for pass_name in (
        "draft-line-numbers-removed",
        "pua-normalized",
        "orcid-removed",
    ):
        if pass_name in artifact_passes:
            applied.append(pass_name)

    if is_pdf:
        cleaned_lines, inserted = _insert_paragraph_breaks(cleaned_lines)
        if inserted:
            applied.append("paragraph-breaks-recovered")

    return _finalize_cleaned_text("\n".join(cleaned_lines), applied)


# %% [markdown]
# ## JATS XML and GROBID TEI XML Full-Text Extractors
#
# Convert PMC Open Access JATS XML and OpenAlex GROBID TEI XML into clean
# section-headed prose without XML tags or bibliography noise.


# %% XML helpers
def _local_tag(tag: str) -> str:
    """Strip an XML namespace prefix from an ElementTree tag name."""
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def _inline_text(element: ET.Element, skip_tags: frozenset[str]) -> str:
    """Collect normalized inline text while skipping non-prose child tags."""
    parts: list[str] = []
    if element.text:
        parts.append(element.text)
    for child in element:
        tag = _local_tag(child.tag)
        if tag not in skip_tags:
            child_text = _inline_text(child, skip_tags)
            if child_text:
                parts.append(child_text)
        if child.tail:
            parts.append(child.tail)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


_JATS_INLINE_SKIP: frozenset[str] = frozenset({
    "alternatives",
    "graphic",
    "inline-graphic",
    "math",
    "mml:math",
    "object-id",
    "tex-math",
})

_JATS_BLOCK_SKIP: frozenset[str] = frozenset({
    "back",
    "fn-group",
    "glossary",
    "ref-list",
    "table",
})


def _collect_jats_section(
    section: ET.Element, depth: int, blocks: list[str]
) -> None:
    """Append heading and body paragraphs from one JATS `<sec>` recursively."""
    heading_prefix = "#" * min(depth, 4)
    for child in section:
        tag = _local_tag(child.tag)
        if tag in _JATS_BLOCK_SKIP:
            continue
        if tag == "title":
            title = _inline_text(child, _JATS_INLINE_SKIP)
            if title:
                blocks.append(f"{heading_prefix} {title}")
        elif tag == "p":
            para = _inline_text(child, _JATS_INLINE_SKIP)
            if para:
                blocks.append(para)
        elif tag == "sec":
            _collect_jats_section(child, depth + 1, blocks)
        elif tag == "list":
            for item in child:
                if _local_tag(item.tag) == "list-item":
                    item_text = _inline_text(item, _JATS_INLINE_SKIP)
                    if item_text:
                        blocks.append(f"- {item_text}")
        elif tag in ("fig", "table-wrap", "boxed-text"):
            for sub in child:
                sub_tag = _local_tag(sub.tag)
                if sub_tag == "caption":
                    caption = _inline_text(sub, _JATS_INLINE_SKIP)
                    if caption:
                        blocks.append(caption)
                elif sub_tag == "p":
                    para = _inline_text(sub, _JATS_INLINE_SKIP)
                    if para:
                        blocks.append(para)


# %% JATS XML extractor
def extract_jats_xml_text(xml_text: str) -> str:
    """Extract clean section-headed prose from a PMC OA JATS XML article.

    Extracts the article title, main abstract (preferring non-graphical
    abstracts), and body sections recursively while omitting reference lists
    and raw XML/math markup noise. Returns an empty string if the input is
    malformed XML or contains no readable article text.

    Args:
        xml_text: Raw JATS XML document string.

    Returns:
        Clean plain/Markdown-headed prose separated by blank lines, or `""`
        when the XML cannot be parsed.
    """
    if not xml_text or not xml_text.strip():
        return ""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return ""

    if _local_tag(root.tag) == "TEI":
        return extract_grobid_xml_text(xml_text)

    article = root
    if _local_tag(root.tag) != "article":
        found = next(
            (elem for elem in root.iter() if _local_tag(elem.tag) == "article"),
            None,
        )
        if found is None:
            return ""
        article = found

    blocks: list[str] = []

    for elem in article.iter():
        if _local_tag(elem.tag) == "article-title":
            title = _inline_text(elem, _JATS_INLINE_SKIP)
            if title:
                blocks.append(f"# {title}")
            break

    abstracts = [
        elem for elem in article.iter() if _local_tag(elem.tag) == "abstract"
    ]
    if abstracts:
        chosen = abstracts[0]
        for candidate in abstracts:
            abstract_type = (candidate.get("abstract-type") or "").lower()
            if abstract_type in ("", "executive-summary", "summary"):
                chosen = candidate
                break
        abs_parts: list[str] = []
        sub_secs = [ch for ch in chosen if _local_tag(ch.tag) == "sec"]
        if sub_secs:
            for sec in sub_secs:
                sec_title = ""
                sec_paras: list[str] = []
                for sub in sec:
                    sub_tag = _local_tag(sub.tag)
                    if sub_tag == "title":
                        sec_title = _inline_text(sub, _JATS_INLINE_SKIP)
                    elif sub_tag == "p":
                        p_text = _inline_text(sub, _JATS_INLINE_SKIP)
                        if p_text:
                            sec_paras.append(p_text)
                body_str = " ".join(sec_paras)
                if sec_title and body_str:
                    abs_parts.append(f"{sec_title}: {body_str}")
                elif body_str:
                    abs_parts.append(body_str)
        else:
            for sub in chosen:
                if _local_tag(sub.tag) == "p":
                    p_text = _inline_text(sub, _JATS_INLINE_SKIP)
                    if p_text:
                        abs_parts.append(p_text)
            if not abs_parts:
                fallback = _inline_text(chosen, _JATS_INLINE_SKIP)
                if fallback:
                    abs_parts.append(fallback)
        if abs_parts:
            blocks.append("## Abstract")
            blocks.extend(abs_parts)

    body = next(
        (child for child in article if _local_tag(child.tag) == "body"),
        None,
    )
    if body is not None:
        _collect_jats_section(body, 2, blocks)

    return "\n\n".join(blocks).strip()


# %% GROBID TEI XML extractor
def extract_grobid_xml_text(xml_text: str) -> str:
    """Extract clean section-headed prose from a GROBID TEI XML document.

    Used for OpenAlex Content API `.grobid-xml` responses. Extracts title,
    abstract, and body sections while excluding `<back>` and `<listBibl>`.

    Args:
        xml_text: Raw GROBID TEI XML string.

    Returns:
        Clean section-headed prose separated by blank lines, or `""` on error.
    """
    if not xml_text or not xml_text.strip():
        return ""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return ""

    skip = frozenset({"formula", "figure", "table", "listBibl"})
    blocks: list[str] = []

    for elem in root.iter():
        if _local_tag(elem.tag) == "title" and (
            elem.get("level") == "a" or elem.get("type") == "main"
        ):
            title = _inline_text(elem, skip)
            if title:
                blocks.append(f"# {title}")
                break

    for elem in root.iter():
        if _local_tag(elem.tag) == "abstract":
            abs_paras = [
                _inline_text(p, skip)
                for p in elem.iter()
                if _local_tag(p.tag) == "p"
            ]
            abs_paras = [p for p in abs_paras if p]
            if not abs_paras:
                fallback = _inline_text(elem, skip)
                if fallback:
                    abs_paras = [fallback]
            if abs_paras:
                blocks.append("## Abstract")
                blocks.extend(abs_paras)
            break

    body = next(
        (elem for elem in root.iter() if _local_tag(elem.tag) == "body"),
        None,
    )
    if body is not None:
        for child in body:
            tag = _local_tag(child.tag)
            if tag == "div":
                for sub in child:
                    sub_tag = _local_tag(sub.tag)
                    if sub_tag == "head":
                        heading = _inline_text(sub, skip)
                        if heading:
                            blocks.append(f"## {heading}")
                    elif sub_tag == "p":
                        para = _inline_text(sub, skip)
                        if para:
                            blocks.append(para)
            elif tag == "p":
                para = _inline_text(child, skip)
                if para:
                    blocks.append(para)

    return "\n\n".join(blocks).strip()


# %% [markdown]
# ## Publisher Landing-Page PDF Link Extractor
#
# Pure-Python `html.parser` extractor finding `<meta name="citation_pdf_url">`,
# PDF `<link>` elements, and explicit article-PDF anchor links with zero LLM
# calls.

# %% HTML citation PDF URL parser
_PDF_META_NAMES: frozenset[str] = frozenset({
    "citation_pdf_url",
    "bepress_citation_pdf_url",
    "eprints.document_url",
})

_PDF_EXCLUDE_HINT_RE = re.compile(
    r"(?:supplement|supp[_-]|appendix|cover|figure|fig[_-]\d|citation|bibtex|"
    r"ris|endnote|permissions|rightslink|reprints|erratum|corrigendum)",
    re.IGNORECASE,
)

_PDF_URL_HINT_RE = re.compile(
    r"(?:\.pdf(?:$|[?#])|/pdf(?:/|$|[?#])|/article-pdf/|/download/pdf|"
    r"type=pdf|format=pdf)",
    re.IGNORECASE,
)


class _CitationPDFParser(html.parser.HTMLParser):
    """Collect candidate PDF URLs from HTML meta, link, and anchor tags."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self.meta_urls: list[str] = []
        self.link_urls: list[str] = []
        self.anchor_urls: list[str] = []
        self._in_anchor_href: str | None = None
        self._in_anchor_hint: str = ""
        self._anchor_text: list[str] = []

    def _normalize_url(self, raw_url: str | None) -> str | None:
        """Resolve relative URLs and keep only HTTP(S) destinations."""
        if not raw_url:
            return None
        cleaned = raw_url.strip()
        if not cleaned or cleaned.startswith(("#", "javascript:", "mailto:")):
            return None
        resolved = urllib.parse.urljoin(self._base_url, cleaned)
        scheme = urllib.parse.urlparse(resolved).scheme.lower()
        if scheme not in ("http", "https"):
            return None
        return resolved

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        """Inspect `<meta>`, `<link>`, and `<a>` start tags for PDF links."""
        lower_tag = tag.lower()
        attr_map = {
            key.lower(): (value or "") for key, value in attrs if key
        }
        if lower_tag == "meta":
            name = (
                attr_map.get("name") or attr_map.get("property") or ""
            ).lower()
            if name in _PDF_META_NAMES:
                resolved = self._normalize_url(attr_map.get("content"))
                if resolved:
                    self.meta_urls.append(resolved)
        elif lower_tag == "link":
            href = self._normalize_url(attr_map.get("href"))
            if not href:
                return
            content_type = attr_map.get("type", "").lower()
            rel = attr_map.get("rel", "").lower()
            if "application/pdf" in content_type or (
                "alternate" in rel and _PDF_URL_HINT_RE.search(href)
            ):
                self.link_urls.append(href)
        elif lower_tag == "a":
            href = self._normalize_url(attr_map.get("href"))
            if not href:
                return
            content_type = attr_map.get("type", "").lower()
            if "application/pdf" in content_type:
                self.anchor_urls.append(href)
                return
            self._in_anchor_href = href
            hint_attrs = ("title", "aria-label", "class", "data-track-action")
            self._in_anchor_hint = " ".join(
                attr_map.get(name, "") for name in hint_attrs
            )
            self._anchor_text = []

    def handle_data(self, data: str) -> None:
        """Accumulate visible anchor text for PDF link classification."""
        if self._in_anchor_href is not None:
            self._anchor_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        """Finalize an `<a>` element and record strong article-PDF links."""
        if tag.lower() != "a" or self._in_anchor_href is None:
            return
        href = self._in_anchor_href
        hint = f"{self._in_anchor_hint} {' '.join(self._anchor_text)}".strip()
        self._in_anchor_href = None
        self._in_anchor_hint = ""
        self._anchor_text = []

        if _PDF_EXCLUDE_HINT_RE.search(hint) or _PDF_EXCLUDE_HINT_RE.search(
            href
        ):
            return
        if _PDF_URL_HINT_RE.search(href) and (
            "pdf" in hint.lower() or href.lower().endswith(".pdf")
        ):
            self.anchor_urls.append(href)


def extract_citation_pdf_urls(html_body: str, base_url: str) -> list[str]:
    """Extract prioritized PDF URLs from a publisher landing page.

    Inspects `<meta name="citation_pdf_url">` (and equivalent scholar meta
    tags), `<link type="application/pdf">`, and explicit article-PDF anchor
    links using Python's built-in `html.parser` with zero LLM calls.

    Args:
        html_body: Raw HTML content from a publisher or repository page.
        base_url: Final page URL used to resolve relative links.

    Returns:
        Deduplicated list of absolute `http`/`https` PDF URLs ordered from
        highest to lowest confidence.
    """
    if not html_body:
        return []
    parser = _CitationPDFParser(base_url)
    parser.feed(html_body)
    parser.close()

    ordered = parser.meta_urls + parser.link_urls + parser.anchor_urls
    return list(dict.fromkeys(ordered))
