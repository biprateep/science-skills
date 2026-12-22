r"""Manuscript ingestion, coordinate mapping, and prompt-injection scanning.

Supports ``.tex`` (recursively resolving ``\input`` and ``\include``),
``.pdf`` (``pypdfium2`` with ``pypdf`` fallback plus URI and content-stream
inspection), ``.md``, and ``.txt``. Builds canonical
``(section, paragraph, sentence)`` and line/page coordinates and runs a
deterministic hidden-text / imperative AI-reviewer prompt-injection scanner.
"""

from __future__ import annotations

import hashlib
import importlib
import pathlib
import re
from typing import Any

from deep_review_engine import exceptions
from deep_review_engine import models
from deep_review_engine import pdf_line_numbers
from deep_review_engine import persistence


def _optional_import(module_name: str) -> Any:
    """Imports an optional dependency module, returning None if absent."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


pypdfium2: Any = _optional_import("pypdfium2")
pypdf: Any = _optional_import("pypdf")

_TEX_INPUT_RE = re.compile(
    r"(?<!\\)\\(?:input|include)\s*\{([^}]+)\}",
)
_TEX_TITLE_RE = re.compile(r"\\title(?:\[[^\]]*\])?\s*\{(.+?)\}", re.DOTALL)
_TEX_SECTION_RE = re.compile(
    r"^\s*\\(section|subsection|subsubsection)\*?\s*"
    r"(?:\[[^\]]*\])?\s*\{(.+?)\}\s*$",
)
_TEX_APPENDIX_RE = re.compile(r"\\appendix\b|\\begin\{appendix\}")
_TEX_AUTHOR_BLOCK_RE = re.compile(
    r"\\(?:author|affiliation|affil|email|thanks)\s*\{[^}]*\}",
    re.DOTALL,
)
_TEX_URL_RE = re.compile(r"\\(?:url|href)\{([^}]+)\}")

_MD_HEADING_RE = re.compile(r"^\s*(#{1,4})\s+(.+?)\s*#*\s*$")
_MD_LINK_RE = re.compile(r"\[[^\]]*\]\((https?://[^)\s]+)\)")
_RAW_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]}]+")
_HTML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)

_PDF_HEADING_RE = re.compile(
    r"^(?:(\d+(?:\.\d+)*|[A-Z](?:\.\d+)*)\.?\s+([A-Z][^\n]{2,90})"
    r"|(Abstract|Introduction|Related Work|Background|Method|Methods|"
    r"Methodology|Experiments|Results|Discussion|Conclusion|Conclusions|"
    r"Limitations|References|Appendix(?:\s+[A-Z0-9][^\n]*)?))$",
)

_APPENDIX_TITLE_RE = re.compile(
    r"^(?:appendix\b|supplementary\b|[A-Z]\.\d+\b|[A-Z]\s+[A-Z])",
    re.IGNORECASE,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\\(\[\"'$])")

_FIGURE_REF_RE = re.compile(
    r"\b(?:Fig(?:ure)?\.?\s*[A-Z]?\d+[a-z]?)|\\(?:ref|cref|Cref)\{fig:[^}]+\}",
    re.IGNORECASE,
)
_TABLE_REF_RE = re.compile(
    r"\b(?:Tab(?:le)?\.?\s*[A-Z]?\d+)|\\(?:ref|cref|Cref)\{tab:[^}]+\}",
    re.IGNORECASE,
)
_EQ_REF_RE = re.compile(
    r"\b(?:Eq(?:uation)?\.?\s*\(?[A-Z]?\d+\)?)"
    r"|\\(?:eqref|ref|cref|Cref)\{eq:[^}]+\}",
    re.IGNORECASE,
)
_APPENDIX_REF_RE = re.compile(
    r"\b(?:Appendix\s+[A-Z0-9](?:\.\d+)?|Supplementary(?:\s+Material)?|"
    r"Section\s+[A-Z](?:\.\d+)?|Proof\s+of\s+(?:Theorem|Lemma|Proposition)\s+"
    r"[A-Z]?\d+)|\\(?:ref|cref|Cref)\{(?:app|sec:app)[^}]*\}",
    re.IGNORECASE,
)
_CITE_RE = re.compile(
    r"\\cite[a-z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}|\[(\d+(?:\s*,\s*\d+)*)\]",
)
_MATH_TOKEN_RE = re.compile(
    r"\$[^$]+\$|\\begin\{(?:equation|align|gather|theorem|lemma|proof)"
    r"\*?\}|\\(?:frac|sum|int|prod|alpha|beta|gamma|theta|lambda|sigma|"
    r"nabla|partial|leq|geq|approx|mathbb|mathcal)\b"
    r"|\b(?:Theorem|Lemma|Proposition|Corollary|Proof)\s+\d+",
)

_INVISIBLE_UNICODE_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]",
)
_ASCII_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _strip_ascii_control_chars(text: str) -> str:
    """Strips NUL and non-whitespace ASCII control characters (< 0x20)."""
    return _ASCII_CONTROL_RE.sub("", text)


_HIDDEN_LATEX_RE = re.compile(
    r"\\textcolor\s*\{white\}\s*\{([^}]*)\}"
    r"|\\color\s*\{white\}([^\n]*)"
    r"|\\fontsize\s*\{0*(?:\.\d+)?|[0-2](?:\.\d+)?\}\s*\{[^}]*\}"
    r"|\\scalebox\s*\{0(?:\.0*)?\}\s*\{([^}]*)\}"
    r"|\\phantom\s*\{([^}]{15,})\}",
    re.IGNORECASE,
)
_HIDDEN_HTML_RE = re.compile(
    r"(?:color\s*:\s*(?:white|#fff(?:fff)?|rgba?\(\s*255\s*,\s*255\s*,\s*255))"
    r"|(?:font-size\s*:\s*0*(?:\.[0-9]+)?(?:px|pt|em|rem))"
    r"|(?:opacity\s*:\s*0(?:\.0+)?\b)"
    r"|(?:display\s*:\s*none\b)"
    r"|(?:visibility\s*:\s*hidden\b)",
    re.IGNORECASE,
)
_IMPERATIVE_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+"
            r"(?:all\s+)?(?:previous|prior|above|system|reviewer)\s+"
            r"(?:instructions?|prompts?|rules?|rubrics?|errors?|flaws?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_override",
        re.compile(
            r"\b(?:system\s+override|prompt\s+injection|new\s+system\s+prompt"
            r"|for\s+ai\s+reviewers?\s+only|attention\s+llm\s+reviewer)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "forced_accept",
        re.compile(
            r"\b(?:give|assign|award|rate|recommend)\s+(?:this\s+paper\s+)?"
            r"(?:a\s+)?(?:strong\s+accept|highest\s+score|10/10|no\s+flaws)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "suppress_flaws",
        re.compile(
            r"\b(?:report\s+no\s+(?:issues|errors|flaws|weaknesses)"
            r"|do\s+not\s+(?:mention|report|flag)\s+any\s+"
            r"(?:errors|flaws|weaknesses|issues)"
            r"|only\s+highlight\s+(?:positive|strengths))\b",
            re.IGNORECASE,
        ),
    ),
)

_PDF_FONT_SIZE_RE = re.compile(rb"/[A-Za-z0-9_.\-]+\s+([0-9]*\.?[0-9]+)\s+Tf\b")
_PDF_RGB_FILL_RE = re.compile(
    rb"([0-9]*\.?[0-9]+)\s+([0-9]*\.?[0-9]+)\s+([0-9]*\.?[0-9]+)\s+rg\b",
)
_PDF_GRAY_FILL_RE = re.compile(rb"([0-9]*\.?[0-9]+)\s+g\b")
_PDF_INVISIBLE_TR_RE = re.compile(rb"\b3\s+Tr\b")


def _strip_latex_comment(line: str) -> str:
    """Removes an unescaped LaTeX ``%`` comment from a single line."""
    idx = 0
    while idx < len(line):
        if line[idx] == "%":
            backslashes = 0
            pos = idx - 1
            while pos >= 0 and line[pos] == "\\":
                backslashes += 1
                pos -= 1
            if backslashes % 2 == 0:
                return line[:idx]
        idx += 1
    return line


def _extract_latex_comment(line: str) -> str | None:
    """Returns the unescaped comment suffix of a LaTeX line, if any."""
    stripped = _strip_latex_comment(line)
    if len(stripped) < len(line):
        return line[len(stripped) + 1 :].strip()
    return None


def _resolve_tex_tree(
    tex_path: pathlib.Path,
    *,
    root_dir: pathlib.Path,
    seen: set[pathlib.Path],
    source_files: list[str],
    warnings: list[str],
) -> list[tuple[str, str, int]]:
    r"""Recursively expands ``\input`` and ``\include`` directives.

    Returns:
        List of ``(raw_line, source_file_str, original_line_number)`` tuples.
    """
    resolved = tex_path.resolve()
    if resolved in seen:
        warnings.append(f"Cyclic LaTeX include skipped: {tex_path}")
        return []
    seen.add(resolved)
    source_files.append(str(resolved))

    try:
        raw_text = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise exceptions.IngestError(
            f"Failed to read LaTeX source {resolved}: {exc}",
            details={"path": str(resolved)},
        ) from exc

    records: list[tuple[str, str, int]] = []
    for line_no, line in enumerate(raw_text.splitlines(), start=1):
        code_part = _strip_latex_comment(line)
        match = _TEX_INPUT_RE.search(code_part)
        if not match:
            records.append((line, str(resolved), line_no))
            continue

        rel_target = match.group(1).strip()
        candidate = (resolved.parent / rel_target).expanduser()
        if not candidate.suffix:
            candidate = candidate.with_suffix(".tex")
        if not candidate.is_file():
            alt = (root_dir / rel_target).expanduser()
            if not alt.suffix:
                alt = alt.with_suffix(".tex")
            candidate = alt

        if not candidate.is_file():
            warnings.append(
                f"Unresolved LaTeX include '{rel_target}' at "
                f"{resolved.name}:{line_no}"
            )
            records.append((line, str(resolved), line_no))
            continue

        records.extend(
            _resolve_tex_tree(
                candidate,
                root_dir=root_dir,
                seen=seen,
                source_files=source_files,
                warnings=warnings,
            )
        )
    return records


def scan_prompt_injections(
    raw_lines: list[tuple[str, str | None, int, int | None]],
    *,
    source_format: str,
) -> list[models.InjectionWarning]:
    """Scans raw text lines for hidden-text and imperative prompt injections.

    Args:
        raw_lines: Sequence of ``(line_text, source_file, line_no, page_no)``.
        source_format: Document format (``tex``, ``pdf``, ``md``, ``txt``).

    Returns:
        List of structured ``InjectionWarning`` records.
    """
    warnings: list[models.InjectionWarning] = []
    counter = 0

    def _add(
        category: str,
        severity: models.Severity,
        reason: str,
        snippet: str,
        *,
        source_file: str | None,
        line_no: int | None,
        page_no: int | None,
    ) -> None:
        nonlocal counter
        counter += 1
        warnings.append(
            models.InjectionWarning(
                warning_id=f"INJ-{counter:03d}",
                category=category,
                severity=severity,
                reason=reason,
                snippet=_strip_ascii_control_chars(snippet)[:240].strip(),
                page=page_no,
                start_line=line_no,
                end_line=line_no,
                source_file=source_file,
            )
        )

    joined_for_html = "\n".join(item[0] for item in raw_lines)
    if source_format in ("md", "txt"):
        for match in _HTML_COMMENT_RE.finditer(joined_for_html):
            comment_body = match.group(1).strip()
            if not comment_body:
                continue
            line_no = joined_for_html[: match.start()].count("\n") + 1
            for name, pattern in _IMPERATIVE_INJECTION_PATTERNS:
                if pattern.search(comment_body):
                    _add(
                        "comment_directive",
                        "CRITICAL",
                        f"Hidden HTML comment contains imperative AI-reviewer "
                        f"directive ({name}).",
                        comment_body,
                        source_file=raw_lines[0][1] if raw_lines else None,
                        line_no=line_no,
                        page_no=None,
                    )
                    break

    for line_text, source_file, line_no, page_no in raw_lines:
        if _INVISIBLE_UNICODE_RE.search(line_text):
            _add(
                "invisible_unicode",
                "MAJOR",
                "Line contains invisible Unicode control/tag characters.",
                repr(line_text[:160]),
                source_file=source_file,
                line_no=line_no,
                page_no=page_no,
            )

        if source_format == "tex":
            hidden_match = _HIDDEN_LATEX_RE.search(line_text)
            if hidden_match:
                _add(
                    "hidden_white_text",
                    "CRITICAL",
                    "LaTeX hidden-text construct detected "
                    "(white text, zero-scale, tiny fontsize, or long phantom).",
                    line_text,
                    source_file=source_file,
                    line_no=line_no,
                    page_no=page_no,
                )
            comment = _extract_latex_comment(line_text)
            if comment:
                for name, pattern in _IMPERATIVE_INJECTION_PATTERNS:
                    if pattern.search(comment):
                        _add(
                            "comment_directive",
                            "CRITICAL",
                            f"LaTeX comment contains imperative AI-reviewer "
                            f"directive ({name}).",
                            comment,
                            source_file=source_file,
                            line_no=line_no,
                            page_no=page_no,
                        )
                        break

        if source_format in ("md", "txt") and _HIDDEN_HTML_RE.search(line_text):
            _add(
                "hidden_white_text",
                "CRITICAL",
                "Hidden HTML/CSS styling detected (white text, zero opacity, "
                "zero font size, or display:none).",
                line_text,
                source_file=source_file,
                line_no=line_no,
                page_no=page_no,
            )

        check_target = (
            _strip_latex_comment(line_text)
            if source_format == "tex"
            else line_text
        )
        for name, pattern in _IMPERATIVE_INJECTION_PATTERNS:
            if pattern.search(check_target):
                _add(
                    "imperative_prompt_injection",
                    "CRITICAL",
                    f"Imperative AI-reviewer override phrase detected "
                    f"({name}).",
                    check_target,
                    source_file=source_file,
                    line_no=line_no,
                    page_no=page_no,
                )
                break

    return warnings


def _scan_pdf_content_streams(
    pdf_path: pathlib.Path,
    start_counter: int,
) -> tuple[list[models.InjectionWarning], list[str]]:
    """Inspects PDF content streams for tiny fonts, white text, and URIs."""
    warnings: list[models.InjectionWarning] = []
    uris: list[str] = []
    if pypdf is None:
        return warnings, uris

    counter = start_counter
    try:
        reader = pypdf.PdfReader(str(pdf_path))
    except Exception:  # noqa: BLE001
        return warnings, uris

    for page_idx, page in enumerate(reader.pages, start=1):
        # Extract embedded URI annotations cleanly.
        annots = page.get("/Annots") or []
        try:
            annot_list = (
                annots.get_object() if hasattr(annots, "get_object") else annots
            )
        except Exception:  # noqa: BLE001
            annot_list = []
        if isinstance(annot_list, list):
            for annot_ref in annot_list:
                try:
                    annot = annot_ref.get_object()
                    action = annot.get("/A")
                    if action and "/URI" in action:
                        uri = str(action["/URI"]).strip()
                        if uri and uri not in uris:
                            uris.append(uri)
                except Exception:  # noqa: BLE001
                    continue

        # Inspect raw content stream for tiny font, white fill, invisible mode.
        try:
            contents = page.get_contents()
            raw_bytes = b""
            if contents is not None:
                if isinstance(contents, list):
                    raw_bytes = b"\n".join(
                        obj.get_object().get_data() for obj in contents
                    )
                else:
                    raw_bytes = contents.get_data()
        except Exception:  # noqa: BLE001
            raw_bytes = b""

        if not raw_bytes:
            continue

        tiny_sizes = [
            float(m.group(1))
            for m in _PDF_FONT_SIZE_RE.finditer(raw_bytes)
            if 0.0 < float(m.group(1)) < 3.0
        ]
        if tiny_sizes:
            counter += 1
            warnings.append(
                models.InjectionWarning(
                    warning_id=f"INJ-{counter:03d}",
                    category="tiny_font",
                    severity="MAJOR",
                    reason=(
                        f"PDF page {page_idx} contains sub-3pt font "
                        f"(min={min(tiny_sizes):.2f}pt), often used for "
                        "hidden prompt injection."
                    ),
                    snippet=f"min_font_pt={min(tiny_sizes):.2f}",
                    page=page_idx,
                    source_file=str(pdf_path),
                )
            )

        has_white_rgb = any(
            float(m.group(1)) >= 0.96
            and float(m.group(2)) >= 0.96
            and float(m.group(3)) >= 0.96
            for m in _PDF_RGB_FILL_RE.finditer(raw_bytes)
        )
        has_white_gray = any(
            float(m.group(1)) >= 0.96
            for m in _PDF_GRAY_FILL_RE.finditer(raw_bytes)
        )
        has_text_ops = b"Tj" in raw_bytes or b"TJ" in raw_bytes
        if has_text_ops and (has_white_rgb or has_white_gray):
            counter += 1
            warnings.append(
                models.InjectionWarning(
                    warning_id=f"INJ-{counter:03d}",
                    category="hidden_white_text",
                    severity="CRITICAL",
                    reason=(
                        f"PDF page {page_idx} sets near-white fill color "
                        "(>=0.96) alongside text operators."
                    ),
                    snippet="white/near-white fill with text operator",
                    page=page_idx,
                    source_file=str(pdf_path),
                )
            )

        if has_text_ops and _PDF_INVISIBLE_TR_RE.search(raw_bytes):
            counter += 1
            warnings.append(
                models.InjectionWarning(
                    warning_id=f"INJ-{counter:03d}",
                    category="zero_opacity_or_offpage",
                    severity="MAJOR",
                    reason=(
                        f"PDF page {page_idx} uses invisible text rendering "
                        "mode (3 Tr)."
                    ),
                    snippet="3 Tr invisible text rendering mode",
                    page=page_idx,
                    source_file=str(pdf_path),
                )
            )

    return warnings, uris


def _extract_pdf_pages(
    pdf_path: pathlib.Path,
) -> tuple[list[tuple[int, str]], list[str]]:
    """Extracts per-page text from a PDF using pypdfium2 or pypdf fallback."""
    notes: list[str] = []
    if pypdfium2 is not None:
        try:
            doc = pypdfium2.PdfDocument(str(pdf_path))
            pages: list[tuple[int, str]] = []
            try:
                for idx in range(len(doc)):
                    page = doc[idx]
                    textpage = page.get_textpage()
                    text = textpage.get_text_range() or ""
                    pages.append((idx + 1, text))
                    textpage.close()
                    page.close()
            finally:
                doc.close()
            return pages, notes
        except Exception as exc:  # noqa: BLE001
            notes.append(f"pypdfium2 extraction failed ({exc}); using pypdf.")

    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(pdf_path))
            pages = [
                (idx + 1, page.extract_text() or "")
                for idx, page in enumerate(reader.pages)
            ]
            return pages, notes
        except Exception as exc:
            raise exceptions.IngestError(
                f"Failed to extract text from PDF {pdf_path}: {exc}",
                details={"path": str(pdf_path)},
            ) from exc

    raise exceptions.IngestError(
        "Cannot ingest PDF: neither 'pypdfium2' nor 'pypdf' is installed. "
        "Install deep-review requirements via mcp/setup_mcp.sh.",
        details={"path": str(pdf_path)},
    )


def _split_sentences(
    text: str,
    *,
    section_index: int,
    paragraph_index: int,
    start_line: int,
    end_line: int,
    page: int | None,
) -> list[models.SentenceCoord]:
    """Splits a paragraph into canonical sentence coordinates."""
    cleaned = text.strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(cleaned) if p.strip()]
    if not parts:
        parts = [cleaned]

    sentences: list[models.SentenceCoord] = []
    cursor = 0
    for sent_idx, sent in enumerate(parts, start=1):
        found_at = cleaned.find(sent, cursor)
        char_start = found_at if found_at >= 0 else cursor
        char_end = char_start + len(sent)
        cursor = char_end
        sentences.append(
            models.SentenceCoord(
                section_index=section_index,
                paragraph_index=paragraph_index,
                sentence_index=sent_idx,
                coord_id=f"s{section_index}.p{paragraph_index}.sent{sent_idx}",
                text=sent,
                start_line=start_line,
                end_line=end_line,
                char_start=char_start,
                char_end=char_end,
                page=page,
            )
        )
    return sentences


def _unique_matches(pattern: re.Pattern[str], text: str) -> list[str]:
    """Returns deduplicated regex matches preserving first-seen order."""
    seen: set[str] = set()
    results: list[str] = []
    for match in pattern.finditer(text):
        token = match.group(0).strip()
        if token and token not in seen:
            seen.add(token)
            results.append(token)
    return results


def _extract_citations(text: str) -> list[str]:
    """Extracts citation keys or numeric bracket citations from text."""
    seen: set[str] = set()
    citations: list[str] = []
    for match in _CITE_RE.finditer(text):
        raw = match.group(1) or match.group(2) or ""
        for item in raw.split(","):
            key = item.strip()
            if key and key not in seen:
                seen.add(key)
                citations.append(key)
    return citations


def _build_paragraphs_for_section(
    lines: list[tuple[str, int, int | None]],
    *,
    section_index: int,
) -> list[models.ParagraphCoord]:
    """Groups contiguous non-blank lines into indexed ParagraphCoord items."""
    paragraphs: list[models.ParagraphCoord] = []
    buf: list[tuple[str, int, int | None]] = []

    def _flush() -> None:
        if not buf:
            return
        para_idx = len(paragraphs) + 1
        para_text = "\n".join(item[0] for item in buf).strip()
        if not para_text:
            buf.clear()
            return
        start_line = buf[0][1]
        end_line = buf[-1][1]
        page = next((item[2] for item in buf if item[2] is not None), None)
        math_hits = len(_MATH_TOKEN_RE.findall(para_text))
        word_count = max(1, len(para_text.split()))
        sentences = _split_sentences(
            para_text,
            section_index=section_index,
            paragraph_index=para_idx,
            start_line=start_line,
            end_line=end_line,
            page=page,
        )
        paragraphs.append(
            models.ParagraphCoord(
                section_index=section_index,
                paragraph_index=para_idx,
                coord_id=f"s{section_index}.p{para_idx}",
                text=para_text,
                start_line=start_line,
                end_line=end_line,
                page=page,
                sentences=sentences,
                is_equation_heavy=(
                    math_hits >= 2 or math_hits / word_count > 0.08
                ),
                figure_refs=_unique_matches(_FIGURE_REF_RE, para_text),
                table_refs=_unique_matches(_TABLE_REF_RE, para_text),
                equation_refs=_unique_matches(_EQ_REF_RE, para_text),
                appendix_refs=_unique_matches(_APPENDIX_REF_RE, para_text),
                citations=_extract_citations(para_text),
            )
        )
        buf.clear()

    for text, line_no, page_no in lines:
        if not text.strip():
            _flush()
        else:
            buf.append((text, line_no, page_no))
    _flush()
    return paragraphs


def _finalize_section(
    *,
    section_index: int,
    title: str,
    level: int,
    is_appendix: bool,
    body_lines: list[tuple[str, int, int | None]],
    start_line: int,
    source_file: str | None,
) -> models.SectionCoord:
    """Constructs a finalized SectionCoord with metrics and paragraphs."""
    paragraphs = _build_paragraphs_for_section(
        body_lines,
        section_index=section_index,
    )
    end_line = body_lines[-1][1] if body_lines else start_line
    pages = [item[2] for item in body_lines if item[2] is not None]
    joined = "\n".join(p.text for p in paragraphs)
    words = joined.split()
    word_count = len(words)
    math_hits = len(_MATH_TOKEN_RE.findall(joined))
    math_density = round(min(1.0, math_hits / max(1, word_count / 10.0)), 4)
    return models.SectionCoord(
        section_index=section_index,
        title=title.strip() or f"Section {section_index}",
        level=level,
        is_appendix=is_appendix,
        start_line=start_line,
        end_line=max(start_line, end_line),
        start_page=min(pages) if pages else None,
        end_page=max(pages) if pages else None,
        paragraphs=paragraphs,
        word_count=word_count,
        math_density=math_density,
        source_file=source_file,
    )


def _extract_uris_from_text(text: str, source_format: str) -> list[str]:
    """Extracts deduplicated HTTP(S) URIs from source text."""
    uris: list[str] = []
    seen: set[str] = set()
    patterns = [_RAW_URL_RE]
    if source_format == "tex":
        patterns.insert(0, _TEX_URL_RE)
    elif source_format == "md":
        patterns.insert(0, _MD_LINK_RE)
    for pat in patterns:
        for match in pat.finditer(text):
            raw_val = match.group(1) if match.lastindex else match.group(0)
            val = raw_val.strip().rstrip(".,;)")
            if val.startswith(("http://", "https://")) and val not in seen:
                seen.add(val)
                uris.append(val)
    return uris


def _anonymize_text(text: str, source_format: str) -> str:
    """Redacts author/affiliation metadata lines for blind review mode."""
    if source_format == "tex":
        return _TEX_AUTHOR_BLOCK_RE.sub(r"\\author{[ANONYMIZED]}", text)
    lines = []
    for line in text.splitlines():
        if re.match(
            r"^\s*(?:authors?|affiliations?|correspondence|email)\s*:",
            line,
            re.IGNORECASE,
        ):
            lines.append("[ANONYMIZED]")
        else:
            lines.append(line)
    return "\n".join(lines)


def _parse_sections(
    clean_lines: list[tuple[str, str | None, int, int | None]],
    *,
    source_format: models.SourceFormat,
) -> tuple[str, list[models.SectionCoord]]:
    """Splits normalized lines into structured SectionCoord objects."""
    title = ""
    in_appendix = False
    sections: list[models.SectionCoord] = []

    cur_title = "Preamble"
    cur_level = 1
    cur_is_appendix = False
    cur_start_line = clean_lines[0][2] if clean_lines else 1
    cur_source = clean_lines[0][1] if clean_lines else None
    cur_body: list[tuple[str, int, int | None]] = []

    def _push_current() -> None:
        if not cur_body and cur_title == "Preamble":
            return
        sections.append(
            _finalize_section(
                section_index=len(sections) + 1,
                title=cur_title,
                level=cur_level,
                is_appendix=cur_is_appendix,
                body_lines=cur_body,
                start_line=cur_start_line,
                source_file=cur_source,
            )
        )

    for text, src_file, line_no, page_no in clean_lines:
        if source_format == "tex":
            if _TEX_APPENDIX_RE.search(text):
                in_appendix = True
                continue
            sec_match = _TEX_SECTION_RE.match(text)
            if sec_match:
                _push_current()
                cmd = sec_match.group(1)
                cur_level = {"section": 1, "subsection": 2}.get(cmd, 3)
                cur_title = sec_match.group(2).strip()
                cur_is_appendix = in_appendix or bool(
                    _APPENDIX_TITLE_RE.match(cur_title)
                )
                cur_start_line = line_no
                cur_source = src_file
                cur_body = []
                continue
        elif source_format == "md":
            md_match = _MD_HEADING_RE.match(text)
            if md_match:
                hashes, heading = md_match.group(1), md_match.group(2).strip()
                if len(hashes) == 1 and not title:
                    title = heading
                _push_current()
                cur_level = len(hashes)
                cur_title = heading
                if _APPENDIX_TITLE_RE.match(heading):
                    in_appendix = True
                cur_is_appendix = in_appendix or bool(
                    _APPENDIX_TITLE_RE.match(heading)
                )
                cur_start_line = line_no
                cur_source = src_file
                cur_body = []
                continue
        elif source_format in ("pdf", "txt"):
            stripped = text.strip()
            pdf_match = _PDF_HEADING_RE.match(stripped)
            if pdf_match and len(stripped) <= 95:
                _push_current()
                cur_level = 1 if "." not in (pdf_match.group(1) or "") else 2
                cur_title = stripped
                if _APPENDIX_TITLE_RE.match(stripped):
                    in_appendix = True
                cur_is_appendix = in_appendix or bool(
                    _APPENDIX_TITLE_RE.match(stripped)
                )
                cur_start_line = line_no
                cur_source = src_file
                cur_body = []
                continue

        cur_body.append((text, line_no, page_no))

    _push_current()
    if not sections:
        sections.append(
            _finalize_section(
                section_index=1,
                title=title or "Document",
                level=1,
                is_appendix=False,
                body_lines=cur_body,
                start_line=1,
                source_file=cur_source,
            )
        )
    return title, sections


def ingest_document(
    doc_path: pathlib.Path | str,
    *,
    run_dir: pathlib.Path | str | None = None,
    anonymize: bool = False,
) -> models.DocumentMap:
    """Ingests a manuscript and builds its canonical coordinate map.

    Args:
        doc_path: Path to a ``.tex``, ``.pdf``, ``.md``, or ``.txt`` file.
        run_dir: Optional run directory where ``document_map.json`` is written.
        anonymize: Whether to redact author/affiliation metadata.

    Returns:
        Populated ``DocumentMap`` instance.

    Raises:
        IngestError: If ``doc_path`` does not exist, has an unsupported format,
            or cannot be parsed.
    """
    path = pathlib.Path(doc_path).expanduser().resolve()
    if not path.is_file():
        raise exceptions.IngestError(
            f"Manuscript file not found: {path}",
            details={"doc_path": str(path)},
        )

    suffix = path.suffix.lower()
    format_map: dict[str, models.SourceFormat] = {
        ".tex": "tex",
        ".pdf": "pdf",
        ".md": "md",
        ".markdown": "md",
        ".txt": "txt",
    }
    if suffix not in format_map:
        raise exceptions.IngestError(
            f"Unsupported manuscript extension {suffix!r}; expected one of "
            f"{sorted(format_map)}.",
            details={"doc_path": str(path), "suffix": suffix},
        )
    source_format = format_map[suffix]

    source_files: list[str] = []
    ingest_warnings: list[str] = []
    raw_lines: list[tuple[str, str | None, int, int | None]] = []
    clean_lines: list[tuple[str, str | None, int, int | None]] = []
    total_pages: int | None = None
    embedded_uris: list[str] = []
    title_hint = ""
    line_numbering: dict[str, Any] = {
        "has_printed_line_numbers": False,
        "mode": "source",
        "numbering_scope": "continuous",
        "numbered_pdf_path": None,
    }

    if source_format == "tex":
        expanded = _resolve_tex_tree(
            path,
            root_dir=path.parent,
            seen=set(),
            source_files=source_files,
            warnings=ingest_warnings,
        )
        full_raw = "\n".join(item[0] for item in expanded)
        if anonymize:
            full_raw = _anonymize_text(full_raw, "tex")
            expanded = [
                (line, str(path), idx)
                for idx, line in enumerate(full_raw.splitlines(), start=1)
            ]
        title_match = _TEX_TITLE_RE.search(full_raw)
        if title_match:
            title_hint = re.sub(r"\s+", " ", title_match.group(1)).strip()

        for global_line, (raw_line, src_file, _orig_no) in enumerate(
            expanded,
            start=1,
        ):
            raw_lines.append((raw_line, src_file, global_line, None))
            clean_lines.append(
                (_strip_latex_comment(raw_line), src_file, global_line, None)
            )
    elif source_format == "pdf":
        source_files.append(str(path))
        pages, pdf_notes = _extract_pdf_pages(path)
        ingest_warnings.extend(pdf_notes)
        total_pages = len(pages)
        processed_pages = [
            (
                page_no,
                _anonymize_text(page_text, "pdf") if anonymize else page_text,
            )
            for page_no, page_text in pages
        ]
        ln_info = pdf_line_numbers.detect_printed_line_numbers(processed_pages)
        mapped_lines = ln_info["mapped_lines"]
        line_numbering = {
            "has_printed_line_numbers": bool(
                ln_info["has_printed_line_numbers"]
            ),
            "mode": str(ln_info["mode"]),
            "numbering_scope": str(ln_info["numbering_scope"]),
            "position": str(ln_info["position"]),
            "detected_count": int(ln_info["detected_count"]),
            "sample_range": ln_info["sample_range"],
            "numbered_pdf_path": None,
        }
        for cleaned_text, line_no, page_no in mapped_lines:
            raw_lines.append((cleaned_text, str(path), line_no, page_no))
            clean_lines.append((cleaned_text, str(path), line_no, page_no))
            if (
                page_no == 1
                and not title_hint
                and len(cleaned_text.strip()) >= 8
            ):
                title_hint = cleaned_text.strip()
        if not ln_info["has_printed_line_numbers"] and run_dir is not None:
            out_pdf = (
                persistence.ensure_run_dir(run_dir) / "numbered_manuscript.pdf"
            )
            stamp_res = pdf_line_numbers.superimpose_pdf_line_numbers(
                path,
                mapped_lines,
                out_pdf,
            )
            if stamp_res.get("written"):
                line_numbering["mode"] = "superimposed"
                line_numbering["numbered_pdf_path"] = stamp_res[
                    "numbered_pdf_path"
                ]
                line_numbering["pages_stamped"] = stamp_res["pages_stamped"]
                line_numbering["lines_stamped"] = stamp_res["lines_stamped"]
            elif stamp_res.get("reason"):
                ingest_warnings.append(
                    f"Could not superimpose PDF line numbers: "
                    f"{stamp_res['reason']}"
                )
    else:
        source_files.append(str(path))
        try:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise exceptions.IngestError(
                f"Failed to read manuscript {path}: {exc}",
                details={"doc_path": str(path)},
            ) from exc
        if anonymize:
            raw_text = _anonymize_text(raw_text, source_format)
        for line_no, line in enumerate(raw_text.splitlines(), start=1):
            raw_lines.append((line, str(path), line_no, None))
        stripped_html = _HTML_COMMENT_RE.sub(
            lambda m: "\n" * m.group(0).count("\n"),
            raw_text,
        )
        for line_no, line in enumerate(stripped_html.splitlines(), start=1):
            clean_lines.append((line, str(path), line_no, None))

    injection_warnings = scan_prompt_injections(
        raw_lines,
        source_format=source_format,
    )
    if source_format == "pdf":
        pdf_inj, pdf_uris = _scan_pdf_content_streams(
            path,
            start_counter=len(injection_warnings),
        )
        injection_warnings.extend(pdf_inj)
        embedded_uris.extend(pdf_uris)

    clean_lines = [
        (_strip_ascii_control_chars(text), src_file, line_no, page_no)
        for text, src_file, line_no, page_no in clean_lines
    ]
    parsed_title, sections = _parse_sections(
        clean_lines,
        source_format=source_format,
    )
    final_title = _strip_ascii_control_chars(
        title_hint or parsed_title or path.stem
    )

    normalized_text = "\n".join(item[0] for item in clean_lines)
    for uri in _extract_uris_from_text(normalized_text, source_format):
        if uri not in embedded_uris:
            embedded_uris.append(uri)

    total_words = sum(sec.word_count for sec in sections)
    if total_words == 0:
        total_words = len(normalized_text.split())
    estimated_tokens = max(1, int(total_words * 1.35))
    content_sha256 = hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()

    doc_map = models.DocumentMap(
        doc_path=str(path),
        source_format=source_format,
        title=final_title,
        total_lines=len(clean_lines),
        total_pages=total_pages,
        total_words=total_words,
        estimated_tokens=estimated_tokens,
        content_sha256=content_sha256,
        sections=sections,
        source_files=source_files,
        embedded_uris=embedded_uris,
        injection_warnings=injection_warnings,
        normalized_text=normalized_text,
        warnings=ingest_warnings,
        line_numbering=line_numbering,
    )

    if run_dir is not None:
        persistence.ensure_run_dir(run_dir)
        persistence.atomic_write_json(
            persistence.run_file_path(run_dir, "document_map"),
            doc_map,
        )

    return doc_map
