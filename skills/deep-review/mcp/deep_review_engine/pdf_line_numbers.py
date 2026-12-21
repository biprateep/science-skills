r"""PDF printed line-number detection and margin superimposition.

Detects whether an input PDF already carries printed manuscript line numbers
(such as AASTeX ``\linenumbers``, ICLR/NeurIPS/ICML, or journal review copies
under either ``pypdfium2`` or ``pypdf`` extraction), strips those margin digits
cleanly from body text while preserving exact printed line numbers, and—when a
PDF lacks printed line numbers—stamps vector margin line numbers onto a
read-only copy ``numbered_manuscript.pdf`` inside the run directory.
"""

from __future__ import annotations

import importlib
import pathlib
import re
from typing import Any

from deep_review_engine import persistence


def _optional_import(module_name: str) -> Any:
    """Imports an optional dependency module, returning None if absent."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


pypdfium2: Any = _optional_import("pypdfium2")
pypdf: Any = _optional_import("pypdf")

_LEADING_NUM_RE = re.compile(r"^\s*(\d{1,5})\s+(\S.*)$")
_TRAILING_NUM_RE = re.compile(r"^(.*?[A-Za-z.,;:)\]])\s*(\d{1,5})\s*$")
_STANDALONE_NUM_RE = re.compile(r"^\s*(\d{1,5})\s*$")
_HYPHEN_NUM_SPLIT_RE = re.compile(r"\ufffe(?=\s*\d{1,5}\s+\S)")


def split_pdf_page_lines(page_text: str) -> list[str]:
    r"""Splits extracted PDF page text into physical lines cleanly.

    Handles ``pypdfium2`` U+FFFE soft-hyphen line-join markers so hyphenated
    lines (and glued printed line numbers after ``\ufffe``) split back into
    distinct physical lines without leaking replacement glyphs into quotes.

    Args:
        page_text: Raw extracted text for a single PDF page.

    Returns:
        List of cleaned physical lines for the page.
    """
    text = page_text.replace("\r\n", "\n").replace("\r", "\n")
    # pypdfium2 joins hyphenated line wraps with U+FFFE; restore line break.
    text = _HYPHEN_NUM_SPLIT_RE.sub("-\n", text)
    text = text.replace("\ufffe", "-\n")
    text = text.replace("\u00ad", "")
    return text.splitlines()


def _extract_candidates(
    pages_lines: list[tuple[int, list[str]]],
    mode: str,
) -> list[tuple[int, int, int, str]]:
    """Extracts ``(page_no, line_idx, number, stripped_text)`` candidates."""
    hits: list[tuple[int, int, int, str]] = []
    for page_no, lines in pages_lines:
        for line_idx, raw in enumerate(lines):
            if mode == "leading":
                m = _LEADING_NUM_RE.match(raw)
                if m:
                    num = int(m.group(1))
                    body = m.group(2)
                    if 1 <= num <= 25000 and not body.startswith((".", ")")):
                        hits.append((page_no, line_idx, num, body))
            elif mode == "trailing":
                m = _TRAILING_NUM_RE.match(raw)
                if m:
                    body = m.group(1).rstrip()
                    num = int(m.group(2))
                    # Avoid 4-digit years like "(2025)" or lone short headers.
                    if 1 <= num <= 25000 and len(body) >= 12:
                        hits.append((page_no, line_idx, num, body))
    return hits


def _score_monotonic_sequence(
    hits: list[tuple[int, int, int, str]],
) -> tuple[int, float, str, dict[tuple[int, int], tuple[int, str]]]:
    """Scores candidate margin numbers for continuous or per-page sequencing.

    Returns:
        Tuple ``(accepted_count, sequential_ratio, scope, accepted_map)`` where
        ``accepted_map`` maps ``(page_no, line_idx) -> (line_number, body)``.
    """
    if not hits:
        return 0, 0.0, "none", {}

    def _run_greedy(
        items: list[tuple[int, int, int, str]],
        *,
        per_page: bool,
    ) -> dict[tuple[int, int], tuple[int, str]]:
        accepted: dict[tuple[int, int], tuple[int, str]] = {}
        # Try finding the strongest ascending chain (step 1..5).
        prev_num: int | None = None
        prev_page: int | None = None
        for idx, (page_no, line_idx, num, body) in enumerate(items):
            if per_page and prev_page is not None and page_no != prev_page:
                prev_num = None
            if prev_num is None:
                # Seed only if the next few items confirm a small step.
                confirmed = False
                for look_ahead in items[idx + 1 : idx + 6]:
                    la_page, _, la_num, _ = look_ahead
                    if per_page and la_page != page_no:
                        break
                    diff = la_num - num
                    if 1 <= diff <= 5:
                        confirmed = True
                        break
                if confirmed and (num <= 120 or not per_page):
                    accepted[(page_no, line_idx)] = (num, body)
                    prev_num = num
                    prev_page = page_no
                continue

            diff = num - prev_num
            if 1 <= diff <= 5:
                accepted[(page_no, line_idx)] = (num, body)
                prev_num = num
                prev_page = page_no
            elif 6 <= diff <= 18:
                # Allow short unnumbered gaps (figures/tables/captions) when
                # the following hit continues incrementing by 1..5.
                continues = False
                for look_ahead in items[idx + 1 : idx + 4]:
                    la_page, _, la_num, _ = look_ahead
                    if per_page and la_page != page_no:
                        break
                    if 1 <= la_num - num <= 5:
                        continues = True
                        break
                if continues:
                    accepted[(page_no, line_idx)] = (num, body)
                    prev_num = num
                    prev_page = page_no
        return accepted

    cont_map = _run_greedy(hits, per_page=False)
    page_map = _run_greedy(hits, per_page=True)

    # Check if per-page resets actually happen across pages.
    page_resets = 0
    last_max = 0
    by_page_nums: dict[int, list[int]] = {}
    for (pno, _), (num, _) in page_map.items():
        by_page_nums.setdefault(pno, []).append(num)
    for pno in sorted(by_page_nums):
        p_nums = by_page_nums[pno]
        if last_max >= 10 and min(p_nums) <= 5:
            page_resets += 1
        last_max = max(p_nums)

    if page_resets >= 1 and len(page_map) >= len(cont_map):
        chosen = page_map
        scope = "per_page"
    else:
        chosen = cont_map
        scope = "continuous"

    if not chosen:
        return 0, 0.0, "none", {}

    ordered_nums = [
        num for _, (num, _) in sorted(chosen.items(), key=lambda kv: kv[0])
    ]
    step_hits = 0
    transitions = max(1, len(ordered_nums) - 1)
    for a, b in zip(ordered_nums, ordered_nums[1:]):
        diff = b - a
        if 1 <= diff <= 5 or (scope == "per_page" and b <= 5):
            step_hits += 1
    ratio = step_hits / transitions if len(ordered_nums) > 1 else 0.0
    return len(chosen), ratio, scope, chosen


def detect_printed_line_numbers(
    pages: list[tuple[int, str]],
) -> dict[str, Any]:
    """Detects printed line numbers in extracted PDF pages.

    Checks both leading-margin (typical of ``pypdfium2``) and trailing-margin
    (typical of ``pypdf``) printed line numbers, validates monotonic ascending
    sequences to prevent false positives on equations/years/lists, strips the
    printed margin digits from body text, and maps every line to its exact
    printed line number when present.

    Args:
        pages: List of ``(page_number, raw_page_text)`` pairs (1-indexed).

    Returns:
        Dictionary containing ``has_printed_line_numbers``, ``mode``,
        ``numbering_scope``, ``position``, ``detected_count``,
        ``sample_range``, and ``mapped_lines`` (list of
        ``(cleaned_text, line_number, page_number)`` tuples).
    """
    pages_lines = [
        (page_no, split_pdf_page_lines(page_text))
        for page_no, page_text in pages
    ]

    best_score: tuple[
        int, float, str, dict[tuple[int, int], tuple[int, str]]
    ] = (
        0,
        0.0,
        "none",
        {},
    )
    best_pos = "none"
    for pos in ("leading", "trailing"):
        hits = _extract_candidates(pages_lines, pos)
        scored = _score_monotonic_sequence(hits)
        if scored[0] > best_score[0]:
            best_score = scored
            best_pos = pos

    count, ratio, scope, accepted_map = best_score
    total_pages = len(pages_lines)
    min_required = 5 if total_pages <= 1 else 10
    has_printed = count >= min_required and ratio >= 0.70

    if not has_printed:
        mapped_synthetic: list[tuple[str, int, int]] = []
        running = 0
        for page_no, lines in pages_lines:
            for line in lines:
                running += 1
                mapped_synthetic.append((line, running, page_no))
        return {
            "has_printed_line_numbers": False,
            "mode": "synthetic",
            "numbering_scope": "continuous",
            "position": "none",
            "detected_count": 0,
            "sample_range": ([1, running] if running > 0 else None),
            "numbered_pdf_path": None,
            "mapped_lines": mapped_synthetic,
        }

    # Build clean lines with true printed line numbers, dropping standalone
    # margin-only number tokens that match the active sequence.
    mapped_printed: list[tuple[str, int, int]] = []
    last_line_no = 0
    all_nums: list[int] = []
    for page_no, lines in pages_lines:
        if scope == "per_page":
            last_line_no = 0
        for line_idx, raw in enumerate(lines):
            key = (page_no, line_idx)
            if key in accepted_map:
                pnum, cleaned_body = accepted_map[key]
                last_line_no = pnum
                all_nums.append(pnum)
                mapped_printed.append((cleaned_body, pnum, page_no))
                continue
            standalone = _STANDALONE_NUM_RE.match(raw)
            if standalone:
                snum = int(standalone.group(1))
                # Drop standalone margin line numbers (e.g. author block).
                if last_line_no > 0 and 1 <= snum - last_line_no <= 3:
                    last_line_no = snum
                    all_nums.append(snum)
                    continue
            fallback_no = last_line_no if last_line_no > 0 else 1
            mapped_printed.append((raw, fallback_no, page_no))

    return {
        "has_printed_line_numbers": True,
        "mode": "printed",
        "numbering_scope": scope,
        "position": best_pos,
        "detected_count": len(accepted_map),
        "sample_range": ([min(all_nums), max(all_nums)] if all_nums else None),
        "numbered_pdf_path": None,
        "mapped_lines": mapped_printed,
    }


def _extract_page_line_anchors_pdfium(
    pdf_path: pathlib.Path,
) -> dict[int, list[tuple[float, float, str]]]:
    """Extracts ``page_no -> [(x_left, y_bottom, text)]`` via ``pypdfium2``."""
    if pypdfium2 is None:
        return {}
    result: dict[int, list[tuple[float, float, str]]] = {}
    try:
        doc = pypdfium2.PdfDocument(str(pdf_path))
    except Exception:  # noqa: BLE001
        return {}
    try:
        for idx in range(len(doc)):
            page = doc[idx]
            tp = page.get_textpage()
            raw_rects: list[tuple[float, float, str]] = []
            try:
                n_rects = tp.count_rects()
                for r_idx in range(n_rects):
                    left, bottom, right, top = tp.get_rect(r_idx)
                    txt = tp.get_text_bounded(left, bottom, right, top) or ""
                    txt = txt.replace("\x02", "-").strip()
                    if txt:
                        raw_rects.append((float(left), float(bottom), txt))
            finally:
                tp.close()
                page.close()
            # Merge rects sharing the same visual line (within 4pt y on same
            # column half).
            w_mid = 306.0
            merged: list[tuple[float, float, str]] = []
            for lx, by, txt in raw_rects:
                side = 0 if lx < w_mid * 0.90 else 1
                if merged:
                    prev_x, prev_y, prev_t = merged[-1]
                    prev_side = 0 if prev_x < w_mid * 0.90 else 1
                    if side == prev_side and abs(by - prev_y) <= 4.0:
                        merged[-1] = (
                            min(prev_x, lx),
                            min(prev_y, by),
                            f"{prev_t} {txt}".strip(),
                        )
                        continue
                merged.append((lx, by, txt))
            result[idx + 1] = merged
    finally:
        doc.close()
    return result


def _build_overlay_stream(
    stamps: list[tuple[float, float, int]],
) -> bytes:
    """Builds a minimal PDF content stream stamping gray Helvetica numbers."""
    ops: list[str] = [
        "q",
        "0.42 0.42 0.42 rg",
        "BT",
        "/F_DRLN 6.5 Tf",
    ]
    for x_pos, y_pos, line_no in stamps:
        ops.append(f"1 0 0 1 {x_pos:.2f} {y_pos:.2f} Tm ({line_no}) Tj")
    ops.extend(["ET", "Q"])
    return ("\n".join(ops) + "\n").encode("ascii")


def superimpose_pdf_line_numbers(
    pdf_path: pathlib.Path | str,
    mapped_lines: list[tuple[str, int, int]],
    output_pdf_path: pathlib.Path | str,
) -> dict[str, Any]:
    """Creates a read-only PDF copy with superimposed margin line numbers.

    Never modifies ``pdf_path``. Stamps lightweight vector Helvetica line
    numbers in the left margin (single-column and left column) and right margin
    (right column of two-column pages) aligned to extracted text lines.

    Args:
        pdf_path: Path to the original unnumbered PDF.
        mapped_lines: Sequence of ``(line_text, line_number, page_number)``.
        output_pdf_path: Destination path (typically
            ``<run_dir>/numbered_manuscript.pdf``).

    Returns:
        Dictionary with ``written``, ``numbered_pdf_path``, ``pages_stamped``,
        ``lines_stamped``, and optional ``reason`` if skipped.
    """
    src = pathlib.Path(pdf_path).expanduser().resolve()
    dst = pathlib.Path(output_pdf_path).expanduser().resolve()
    if pypdf is None:
        return {
            "written": False,
            "numbered_pdf_path": None,
            "pages_stamped": 0,
            "lines_stamped": 0,
            "reason": "pypdf is not installed",
        }

    lines_by_page: dict[int, list[tuple[str, int]]] = {}
    for text, line_no, page_no in mapped_lines:
        if text.strip():
            lines_by_page.setdefault(page_no, []).append((text, line_no))

    anchors_by_page = _extract_page_line_anchors_pdfium(src)

    try:
        reader = pypdf.PdfReader(str(src))
        writer = pypdf.PdfWriter()
        generic = pypdf.generic
    except Exception as exc:  # noqa: BLE001
        return {
            "written": False,
            "numbered_pdf_path": None,
            "pages_stamped": 0,
            "lines_stamped": 0,
            "reason": f"Failed to open PDF for numbering: {exc}",
        }

    font_dict = generic.DictionaryObject(
        {
            generic.NameObject("/Type"): generic.NameObject("/Font"),
            generic.NameObject("/Subtype"): generic.NameObject("/Type1"),
            generic.NameObject("/BaseFont"): generic.NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font_dict)  # noqa: SLF001

    pages_stamped = 0
    lines_stamped = 0

    for page_idx, orig_page in enumerate(reader.pages, start=1):
        writer.add_page(orig_page)
        page = writer.pages[-1]
        page_items = lines_by_page.get(page_idx) or []
        if not page_items:
            continue

        box = page.mediabox
        x0 = float(box.left)
        y0 = float(box.bottom)
        width = float(box.right) - x0
        height = float(box.top) - y0

        anchors = anchors_by_page.get(page_idx) or []
        stamps: list[tuple[float, float, int]] = []
        used_slots: set[tuple[int, int]] = set()

        if anchors:
            # Match extracted lines to visual rects in reading order.
            cursor = 0
            for text, line_no in page_items:
                probe = text.strip()[:16].lower()
                matched_anchor: tuple[float, float, str] | None = None
                search_end = min(len(anchors), cursor + 8)
                for a_idx in range(cursor, search_end):
                    ax, ay, atxt = anchors[a_idx]
                    if probe and (
                        probe[:10] in atxt.lower() or atxt.lower()[:10] in probe
                    ):
                        matched_anchor = (ax, ay, atxt)
                        cursor = a_idx + 1
                        break
                if matched_anchor is None and cursor < len(anchors):
                    matched_anchor = anchors[cursor]
                    cursor += 1
                if matched_anchor is None:
                    continue
                ax, ay, _ = matched_anchor
                is_right_col = ax >= x0 + width * 0.48
                side = 1 if is_right_col else 0
                y_slot = int(round(ay / 5.0))
                if (side, y_slot) in used_slots:
                    continue
                used_slots.add((side, y_slot))
                stamp_x = (x0 + width - 26.0) if is_right_col else (x0 + 12.0)
                stamp_y = max(y0 + 10.0, min(y0 + height - 10.0, ay))
                stamps.append((stamp_x, stamp_y, line_no))
        else:
            # Pure-pypdf fallback: distribute down the left margin cleanly.
            top_y = y0 + height - 54.0
            bot_y = y0 + 42.0
            n_items = len(page_items)
            step = (top_y - bot_y) / max(1, n_items - 1)
            for idx_in_page, (_, line_no) in enumerate(page_items):
                stamp_y = top_y - idx_in_page * min(step, 14.0)
                if stamp_y < bot_y:
                    break
                stamps.append((x0 + 12.0, stamp_y, line_no))

        if not stamps:
            continue

        # Attach /F_DRLN Helvetica font resource safely without clobbering.
        resources = page.get("/Resources")
        if resources is None:
            resources = generic.DictionaryObject()
            page[generic.NameObject("/Resources")] = resources
        elif hasattr(resources, "get_object"):
            resources = resources.get_object()
        fonts = resources.get("/Font")
        if fonts is None:
            fonts = generic.DictionaryObject()
            resources[generic.NameObject("/Font")] = fonts
        elif hasattr(fonts, "get_object"):
            fonts = fonts.get_object()
        fonts[generic.NameObject("/F_DRLN")] = font_ref

        overlay = generic.DecodedStreamObject()
        overlay.set_data(_build_overlay_stream(stamps))
        overlay_ref = writer._add_object(overlay)  # noqa: SLF001

        existing = page.get("/Contents")
        if existing is None:
            page[generic.NameObject("/Contents")] = overlay_ref
        elif isinstance(existing, generic.ArrayObject):
            existing.append(overlay_ref)
        else:
            page[generic.NameObject("/Contents")] = generic.ArrayObject(
                [existing, overlay_ref]
            )

        pages_stamped += 1
        lines_stamped += len(stamps)

    persistence.ensure_run_dir(dst.parent)
    tmp_dst = dst.with_suffix(".pdf.tmp")
    with tmp_dst.open("wb") as handle:
        writer.write(handle)
    tmp_dst.replace(dst)

    return {
        "written": True,
        "numbered_pdf_path": str(dst),
        "pages_stamped": pages_stamped,
        "lines_stamped": lines_stamped,
    }
