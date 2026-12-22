"""Manuscript parsing, review mappings and isolated PDF extraction."""

from collections import Counter
from collections.abc import Callable, Iterator, Sequence
import ctypes
import dataclasses
import functools
import hashlib
import importlib
import importlib.metadata
import importlib.util
import io
import json
import logging
import os
import re
import subprocess
import sys
from typing import Any

from cite_check_engine import budgets as _engine_budgets
from cite_check_engine import config as _engine_config
from cite_check_engine import identifiers as _engine_identifiers
from cite_check_engine import models as _engine_models
from cite_check_engine import parsing as _engine_parsing
from cite_check_engine import persistence as _engine_persistence
from cite_check_engine import text as _engine_text

_INPUT_POLICY = "manuscript-input-v1"

_INPUT_MAX_BYTES = 20 * 1024 * 1024

_INPUT_MAX_PAGES = 500

_INPUT_MAX_TEXT = 2 * 1024 * 1024

_INPUT_PDF_TIMEOUT = 30.0

_INPUT_MAX_LINKS_PER_PAGE = 500

_INPUT_MAX_TOTAL_LINKS = 5000

_INPUT_MAX_URI_LENGTH = 2048

_INPUT_KEY = re.compile(r"[\w][\w:./+\-]*", re.UNICODE)

_ID_PREFIXES: dict[str, str] = {
    "doi": "doi",
    "arxiv": "arXiv",
    "bibcode": "bibcode",
    "openalex": "openalex",
    "inspire": "inspire",
    "github": "github",
}

_BIB_HEADING_RE = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+)?"
    r"(?:\*\*|__)?"
    r"(?:(?:\d+\\?\.?|[IVXLCDM]+\.)[ \t]+)?"
    r"(?:\*\*|__)?"
    r"(?P<title>References(?:\s+and\s+Notes)?|Literature\s+Cited"
    r"|Works\s+Cited|Bibliography)"
    r"(?:\*\*|__)?[ \t]*:?[ \t]*$",
    re.IGNORECASE,
)

_BIB_END_HEADING_RE = re.compile(
    r"^[ \t]*(?:"
    r"(?:#{1,6}[ \t]+)?(?:\*\*|__)?"
    r"(?:(?:\d{1,2}\\?\.?|[IVXLCDM]+\.)[ \t]+)?(?:\*\*|__)?"
    r"(?:Appendix|Appendices|Supplementary|Supplemental"
    r"|Acknowledge?ments?|Checklist|(?:NeurIPS\s+)?(?:Paper\s+)?Checklist"
    r"|Author\s+Contributions|Ethics\s+Statement|Impact\s+Statement"
    r"|Broader\s+Impact|Competing\s+Interests|Data\s+Availability"
    r"|Extended\s+Data)\b"
    r"|#{1,6}[ \t]*(?:\*\*|__)?(?-i:[A-Z])(?:\.|[ \t]+)[ \t]*(?=\w)"
    r")"
    r"(?!.*(?:[,;]|\b(?:1[89]|20)\d{2}\b))",
    re.IGNORECASE,
)

_ENTRY_START_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?"
    r"(?:\[(?P<bracket>\d+)\]|(?P<paren>\(\d+\))|(?P<dot>\d+)\.[ \t]+)"
)

_ENTRY_STRIP_NUM_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(?:\[\d+\]|\(\d+\)|\d+\\?\.|\d+(?=[ \t]))[ \t]*"
)

_AUTHOR_START_RE = re.compile(
    r"^[ \t]*(?:[A-Z][A-Za-z'\-]{1,30}(?:[ \t]+(?:van|von|de|del|der|la|le|"
    r"di|da))?[ \t]*,[ \t]*[A-Z]|"
    r"(?:Van|Von|De|Del|Der|La|Le)[ \t]+[A-Z][A-Za-z'\-]{1,30},[ \t]*[A-Z])"
)

_INLINE_ARXIV_RE = re.compile(
    r"(?:arXiv[:\s]+|arxiv\.org/(?:abs|pdf|html)/)"
    r"(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+(?:\.[A-Za-z]{2})?/\d{7}(?:v\d+)?)",
    re.IGNORECASE,
)

_INLINE_ADS_RE = re.compile(
    r"(?:ui\.)?adsabs\.harvard\.edu/abs/([^/\s,;\])>]+)",
    re.IGNORECASE,
)

_INLINE_URL_RE = re.compile(r"https?://[^\s<>)\]]+", re.IGNORECASE)

_PDF_PAGE_MARKER_RE = re.compile(r"^Page\s+(\d+)\s*$")

def _input_format(path: str) -> str:
    """Select only supported manuscript formats from their extensions."""
    extension = os.path.splitext(path)[1].lower()
    formats = {
        ".tex": "latex",
        ".ltx": "latex",
        ".latex": "latex",
        ".md": "markdown",
        ".markdown": "markdown",
        ".txt": "text",
        ".pdf": "pdf",
        "": "latex",
    }
    if extension not in formats:
        raise ValueError("unsupported manuscript format")
    return formats[extension]

def _input_manifest_path(path: str) -> str:
    """Keep review mappings separate for each main manuscript."""
    identifier = hashlib.sha256(os.path.abspath(path).encode()).hexdigest()
    return os.path.join(
        os.path.dirname(os.path.abspath(path)),
        _engine_config.PROJECT_DIR,
        "input-" + identifier + ".json",
    )

def _should_skip_pdf_uri(uri: str) -> bool:
    """Return True if a PDF URI annotation is empty, unsafe or non-citation."""
    cleaned = uri.strip()
    if not cleaned or len(cleaned) > _INPUT_MAX_URI_LENGTH:
        return True
    lowered = cleaned.lower()
    if not lowered.startswith(("http://", "https://", "ftp://", "doi:")):
        return True
    return "orcid.org" in lowered


def _classify_pdf_uri(uri: str) -> dict[str, Any]:
    """Classify an embedded PDF URI into a canonical scholarly identifier."""
    cleaned = uri.strip()
    probe = re.sub(
        r"^(https?://)?export\.arxiv\.org/",
        r"\1arxiv.org/",
        cleaned,
        flags=re.IGNORECASE,
    )
    probe = re.sub(
        r"^(https?://)?(?:www\.)?adsabs\.harvard\.edu/abs/",
        r"\1ui.adsabs.harvard.edu/abs/",
        probe,
        flags=re.IGNORECASE,
    )
    kind, value = _engine_identifiers._classify(probe)  # noqa: SLF001 - package internal
    if kind != "unknown":
        prefix = _ID_PREFIXES.get(kind, kind)
        return {
            "uri": cleaned,
            "kind": kind,
            "identifier": f"{prefix}:{value}",
            "value": value,
        }
    return {
        "uri": cleaned,
        "kind": "uri",
        "identifier": None,
        "value": cleaned,
    }


def _normalize_pdf_rect(raw_rect: Any) -> list[float] | None:
    """Normalize a 4-number PDF /Rect into [left, bottom, right, top]."""
    resolved = (
        raw_rect.get_object() if hasattr(raw_rect, "get_object") else raw_rect
    )
    if not isinstance(resolved, (list, tuple)) or len(resolved) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(item) for item in resolved)
    except (TypeError, ValueError):
        return None
    return [
        round(min(x0, x1), 2),
        round(min(y0, y1), 2),
        round(max(x0, x1), 2),
        round(max(y0, y1), 2),
    ]


def _extract_pypdf_line_bands(page: Any) -> list[tuple[int, float, float]]:
    """Collect (1-based page_line, y_bottom, y_top) vertical bands via pypdf."""
    line_ranges: dict[int, list[float]] = {}
    state = {"line": 1}

    def visit(
        text: str,
        cm: Sequence[float],
        tm: Sequence[float],
        font_dict: Any,
        font_size: float,
    ) -> None:
        del font_dict  # Unused.
        if not text:
            return
        try:
            y_pos = (
                float(cm[1]) * float(tm[4])
                + float(cm[3]) * float(tm[5])
                + float(cm[5])
            )
            size = abs(float(font_size)) or 10.0
        except (TypeError, ValueError, IndexError):
            y_pos, size = 0.0, 10.0
        parts = text.split("\n")
        for idx, part in enumerate(parts):
            if idx > 0:
                state["line"] += 1
            if part.strip():
                bottom = y_pos - 0.35 * size
                top = y_pos + 1.1 * size
                band = line_ranges.get(state["line"])
                if band is None:
                    line_ranges[state["line"]] = [bottom, top]
                else:
                    band[0] = min(band[0], bottom)
                    band[1] = max(band[1], top)

    try:
        page.extract_text(visitor_text=visit)
    except (TypeError, ValueError, RuntimeError, AttributeError):
        return []
    return [
        (line_num, bounds[0], bounds[1])
        for line_num, bounds in sorted(line_ranges.items())
    ]


def _match_bbox_to_line(
    bbox: list[float] | None,
    bands: Sequence[tuple[int, float, float]],
) -> int | None:
    """Match a link rectangle to the best vertically overlapping page line."""
    if bbox is None or not bands:
        return None
    _, bottom, _, top = bbox
    best_line: int | None = None
    best_overlap = 0.0
    for line_num, band_bottom, band_top in bands:
        overlap = min(top, band_top) - max(bottom, band_bottom)
        if overlap > best_overlap:
            best_overlap = overlap
            best_line = line_num
    return best_line


def _extract_pypdf_page_links(
    page: Any,
    page_number: int,
) -> list[dict[str, Any]]:
    """Extract and classify embedded /Annots /URI links from one pypdf page."""
    raw_annots = page.get("/Annots")
    if raw_annots is None:
        return []
    annots = (
        raw_annots.get_object()
        if hasattr(raw_annots, "get_object")
        else raw_annots
    )
    if not isinstance(annots, (list, tuple)):
        return []
    raw_entries: list[tuple[str, list[float] | None]] = []
    for annot_ref in annots[:_INPUT_MAX_LINKS_PER_PAGE]:
        annot = (
            annot_ref.get_object()
            if hasattr(annot_ref, "get_object")
            else annot_ref
        )
        if not hasattr(annot, "get"):
            continue
        raw_action = annot.get("/A")
        if raw_action is None:
            continue
        action = (
            raw_action.get_object()
            if hasattr(raw_action, "get_object")
            else raw_action
        )
        if not hasattr(action, "get"):
            continue
        raw_uri = action.get("/URI")
        if raw_uri is None:
            continue
        uri_obj = (
            raw_uri.get_object() if hasattr(raw_uri, "get_object") else raw_uri
        )
        uri_str = (
            uri_obj.decode("utf-8", errors="replace")
            if isinstance(uri_obj, bytes)
            else str(uri_obj)
        ).strip()
        if _should_skip_pdf_uri(uri_str):
            continue
        bbox = _normalize_pdf_rect(annot.get("/Rect"))
        raw_entries.append((uri_str, bbox))
    if not raw_entries:
        return []
    bands = (
        _extract_pypdf_line_bands(page)
        if any(bbox is not None for _, bbox in raw_entries)
        else []
    )
    collected: list[dict[str, Any]] = []
    for index, (uri_str, bbox) in enumerate(raw_entries):
        classified = _classify_pdf_uri(uri_str)
        page_line = _match_bbox_to_line(bbox, bands)
        collected.append(
            {
                "page": page_number,
                "uri": classified["uri"],
                "kind": classified["kind"],
                "identifier": classified["identifier"],
                "value": classified["value"],
                "page_line": page_line,
                "bbox": bbox,
                "_order": index,
            }
        )
    collected.sort(
        key=lambda item: (
            0 if item["bbox"] is not None else 1,
            -item["bbox"][3] if item["bbox"] is not None else 0.0,
            item["bbox"][0] if item["bbox"] is not None else 0.0,
            item["_order"],
        )
    )
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None]] = set()
    for item in collected:
        item.pop("_order", None)
        sig = (item["uri"], item["page_line"])
        if sig in seen:
            continue
        seen.add(sig)
        deduped.append(item)
    return deduped


def _boxes_overlap(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
    min_vertical_ratio: float = 0.4,
) -> bool:
    """Return True if two [left, bottom, right, top] rectangles overlap."""
    y_overlap = min(box_a[3], box_b[3]) - max(box_a[1], box_b[1])
    if y_overlap <= 0:
        return False
    min_height = min(box_a[3] - box_a[1], box_b[3] - box_b[1])
    if min_height <= 0 or (y_overlap / min_height) < min_vertical_ratio:
        return False
    return min(box_a[2], box_b[2]) - max(box_a[0], box_b[0]) > 0


def _extract_pdfium2_page_links(
    raw: bytes,
    page_count: int,
) -> dict[int, list[dict[str, Any]]] | None:
    """Optionally map PDF URI links to page lines via pypdfium2 bboxes."""
    if importlib.util.find_spec("pypdfium2") is None:
        return None
    try:
        pdfium = importlib.import_module("pypdfium2")
        pdfium_c = importlib.import_module("pypdfium2.raw")
    except (ImportError, OSError, RuntimeError):
        return None
    by_page: dict[int, list[dict[str, Any]]] = {}
    doc = None
    try:
        doc = pdfium.PdfDocument(raw)
        limit = min(page_count, len(doc))
        for page_index in range(limit):
            page = doc[page_index]
            textpage = None
            try:
                raw_links: list[tuple[float, float, float, float, str]] = []
                pos = ctypes.c_int(0)
                handle = pdfium_c.FPDF_LINK()
                while pdfium_c.FPDFLink_Enumerate(
                    page.raw, ctypes.byref(pos), ctypes.byref(handle)
                ):
                    if len(raw_links) >= _INPUT_MAX_LINKS_PER_PAGE:
                        break
                    action = pdfium_c.FPDFLink_GetAction(handle)
                    if not action:
                        continue
                    if (
                        pdfium_c.FPDFAction_GetType(action)
                        != pdfium_c.PDFACTION_URI
                    ):
                        continue
                    buflen = pdfium_c.FPDFAction_GetURIPath(
                        doc.raw, action, None, 0
                    )
                    if buflen <= 0:
                        continue
                    buf = ctypes.create_string_buffer(buflen)
                    pdfium_c.FPDFAction_GetURIPath(doc.raw, action, buf, buflen)
                    uri = buf.value.decode("utf-8", errors="replace").strip()
                    if _should_skip_pdf_uri(uri):
                        continue
                    rect = pdfium_c.FS_RECTF()
                    if not pdfium_c.FPDFLink_GetAnnotRect(
                        handle, ctypes.byref(rect)
                    ):
                        continue
                    raw_links.append(
                        (
                            min(float(rect.left), float(rect.right)),
                            min(float(rect.bottom), float(rect.top)),
                            max(float(rect.left), float(rect.right)),
                            max(float(rect.bottom), float(rect.top)),
                            uri,
                        )
                    )
                if not raw_links:
                    continue
                raw_links.sort(key=lambda item: (-item[3], item[0]))
                textpage = page.get_textpage()
                n_chars = textpage.count_chars()
                full_text = (
                    textpage.get_text_range(0, n_chars) if n_chars > 0 else ""
                )
                line_boxes: list[
                    tuple[int, list[tuple[float, float, float, float]]]
                ] = []
                if full_text:
                    t_start = 0
                    for c_probe in range(n_chars):
                        t_probe = pdfium_c.FPDFText_GetTextIndexFromCharIndex(
                            textpage, c_probe
                        )
                        if t_probe != -1:
                            t_start = t_probe
                            break
                    offset = 0
                    for line_num, raw_line in enumerate(
                        full_text.split("\n"), 1
                    ):
                        clean_line = raw_line.rstrip("\r")
                        char_boxes: list[tuple[float, float, float, float]] = []
                        for k in range(len(clean_line)):
                            c_idx = (
                                pdfium_c.FPDFText_GetCharIndexFromTextIndex(
                                    textpage, t_start + offset + k
                                )
                            )
                            if c_idx < 0:
                                continue
                            c_rect = pdfium_c.FS_RECTF()
                            if pdfium_c.FPDFText_GetLooseCharBox(
                                textpage, c_idx, ctypes.byref(c_rect)
                            ):
                                c_l = min(
                                    float(c_rect.left), float(c_rect.right)
                                )
                                c_r = max(
                                    float(c_rect.left), float(c_rect.right)
                                )
                                c_b = min(
                                    float(c_rect.bottom), float(c_rect.top)
                                )
                                c_t = max(
                                    float(c_rect.bottom), float(c_rect.top)
                                )
                                if c_r > c_l and c_t > c_b:
                                    char_boxes.append((c_l, c_b, c_r, c_t))
                        if char_boxes:
                            line_boxes.append((line_num, char_boxes))
                        offset += len(raw_line) + 1
                page_links: list[dict[str, Any]] = []
                seen_page: set[tuple[str, int | None]] = set()
                for left, bottom, right, top, uri in raw_links:
                    link_box = (left, bottom, right, top)
                    matched_line: int | None = None
                    for line_num, char_boxes in line_boxes:
                        if any(
                            _boxes_overlap(c_box, link_box)
                            for c_box in char_boxes
                        ):
                            matched_line = line_num
                            break
                    sig = (uri, matched_line)
                    if sig in seen_page:
                        continue
                    seen_page.add(sig)
                    classified = _classify_pdf_uri(uri)
                    page_links.append(
                        {
                            "page": page_index + 1,
                            "uri": classified["uri"],
                            "kind": classified["kind"],
                            "identifier": classified["identifier"],
                            "value": classified["value"],
                            "page_line": matched_line,
                            "bbox": [
                                round(left, 2),
                                round(bottom, 2),
                                round(right, 2),
                                round(top, 2),
                            ],
                        }
                    )
                if page_links:
                    by_page[page_index + 1] = page_links
            finally:
                if textpage is not None:
                    textpage.close()
                page.close()
    except (OSError, RuntimeError, ValueError, AttributeError):
        return None
    finally:
        if doc is not None:
            doc.close()
    return by_page


def _merge_page_links(
    base_links: list[dict[str, Any]],
    spatial_links: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Prefer spatial pypdfium2 line mappings while preserving pypdf URIs."""
    if not spatial_links:
        return base_links
    spatial_by_uri: dict[str, list[dict[str, Any]]] = {}
    for link in spatial_links:
        spatial_by_uri.setdefault(link["uri"], []).append(link)
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None]] = set()
    for link in spatial_links:
        sig = (link["uri"], link.get("page_line"))
        if sig not in seen:
            seen.add(sig)
            merged.append(link)
    for link in base_links:
        if link["uri"] in spatial_by_uri:
            continue
        sig = (link["uri"], link.get("page_line"))
        if sig not in seen:
            seen.add(sig)
            merged.append(link)
    return merged


def _input_pdf_backend() -> dict[str, Any]:
    """Identify the extractor independently of manuscript contents."""
    try:
        version = importlib.metadata.version("pypdf")
    except importlib.metadata.PackageNotFoundError:
        version = None
    spatial_backend: str | None = None
    spatial_version: str | None = None
    if importlib.util.find_spec("pypdfium2") is not None:
        spatial_backend = "pypdfium2"
        try:
            spatial_version = importlib.metadata.version("pypdfium2")
        except importlib.metadata.PackageNotFoundError:
            spatial_version = None
    return {
        "name": "pypdf",
        "version": version,
        "policy": _INPUT_POLICY,
        "options": {"strict": True, "mode": "plain"},
        "extract_links": True,
        "spatial_backend": spatial_backend,
        "spatial_version": spatial_version,
    }


def _input_pdf_worker() -> None:
    """Extract bounded page text and URI links in a time-limited process."""
    pypdf = importlib.import_module("pypdf")

    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    raw = sys.stdin.buffer.read(_INPUT_MAX_BYTES + 1)
    if len(raw) > _INPUT_MAX_BYTES:
        raise ValueError("PDF exceeds the 20 MiB input limit")
    reader = pypdf.PdfReader(io.BytesIO(raw), strict=True)
    if reader.is_encrypted:
        raise ValueError("encrypted PDF cannot establish extraction scope")
    count = len(reader.pages)
    if not 0 < count <= _INPUT_MAX_PAGES:
        raise ValueError("PDF must have between 1 and 500 pages")
    pdfium_links = _extract_pdfium2_page_links(raw, count)
    pages: list[dict[str, Any]] = []
    all_links: list[dict[str, Any]] = []
    size = 0
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        size += len(text.encode("utf-8"))
        if size > _INPUT_MAX_TEXT:
            raise ValueError("PDF exceeds the 2 MiB extracted-text limit")
        page_links = _merge_page_links(
            _extract_pypdf_page_links(page, number),
            pdfium_links.get(number) if pdfium_links else None,
        )
        remaining = max(0, _INPUT_MAX_TOTAL_LINKS - len(all_links))
        if len(page_links) > remaining:
            page_links = page_links[:remaining]
        all_links.extend(page_links)
        pages.append({"page": number, "text": text})
    print(
        json.dumps(
            {
                "pages": pages,
                "extractor": _input_pdf_backend(),
                "links": all_links,
            },
            ensure_ascii=False,
        )
    )

def _input_pdf_extract(raw: bytes) -> dict[str, Any]:
    """Isolate PDF decoding with a deadline; never silently fall back to OCR."""
    budget = _engine_budgets._request_budget.get()  # noqa: SLF001 - package internal
    timeout = (
        min(_INPUT_PDF_TIMEOUT, budget.remaining())
        if budget
        else _INPUT_PDF_TIMEOUT
    )
    try:
        completed = subprocess.run(
            [sys.executable, _engine_config.ENTRYPOINT, "_extract-pdf"],
            input=raw,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError(
            "PDF extraction timed out; scope is unknown"
        ) from error
    if budget:
        budget.remaining()
    if completed.returncode:
        raise ValueError(
            "PDF extraction failed (missing pypdf, encrypted, "
            "malformed or oversized PDF); scope is unknown"
        )
    if len(completed.stdout) > _INPUT_MAX_TEXT * 6 + 100000:
        raise ValueError("PDF extractor output exceeds its bound")
    try:
        result = json.loads(completed.stdout)
    except (ValueError, UnicodeError) as error:
        raise ValueError("invalid PDF extractor output") from error
    return result

def _input_snapshot(path: str) -> dict[str, Any]:
    """Read one original byte snapshot and its format-specific text views."""
    kind = _input_format(path)
    if kind == "latex":
        raise ValueError("explicit mappings apply to Markdown, text or PDF")
    if not os.path.isfile(path):
        raise ValueError("manuscript must be a regular file")
    with open(path, "rb") as source:
        raw = source.read(_INPUT_MAX_BYTES + 1)
    if len(raw) > _INPUT_MAX_BYTES:
        raise ValueError("manuscript exceeds the 20 MiB input limit")
    if kind == "pdf":
        data = _input_pdf_extract(raw)
        if (
            not isinstance(data, dict)
            or not {"pages", "extractor"}
            <= set(data)
            <= {"pages", "extractor", "links"}
            or not isinstance(data["pages"], list)
            or not 0 < len(data["pages"]) <= _INPUT_MAX_PAGES
            or data["extractor"] != _input_pdf_backend()
        ):
            raise ValueError("malformed or inconsistent PDF extraction")
        raw_top_links = data.get("links", [])
        if not isinstance(raw_top_links, list) or any(
            not isinstance(item, dict)
            or not isinstance(item.get("uri"), str)
            or not isinstance(item.get("kind"), str)
            or type(item.get("page")) is not int
            for item in raw_top_links
        ):
            raise ValueError("malformed PDF link extraction")
        links_by_page_num: dict[int, list[dict[str, Any]]] = {}
        for item in raw_top_links:
            links_by_page_num.setdefault(item["page"], []).append(item)
        pages = data["pages"]
        normalized_pages: list[dict[str, Any]] = []
        for number, page in enumerate(pages, 1):
            if (
                not isinstance(page, dict)
                or not (
                    {"page", "text"} <= set(page) <= {"page", "text", "links"}
                )
                or type(page["page"]) is not int
                or page["page"] != number
                or not isinstance(page["text"], str)
            ):
                raise ValueError("malformed PDF page extraction")
            raw_links = page.get("links")
            if raw_links is not None:
                if not isinstance(raw_links, list) or any(
                    not isinstance(item, dict)
                    or not isinstance(item.get("uri"), str)
                    or not isinstance(item.get("kind"), str)
                    for item in raw_links
                ):
                    raise ValueError("malformed PDF link extraction")
                page_links = raw_links
            else:
                page_links = links_by_page_num.get(number, [])
            normalized_pages.append(
                {
                    "page": number,
                    "text": page["text"],
                    "links": page_links,
                }
            )
        pages = normalized_pages
        if sum(len(page["text"].encode()) for page in pages) > _INPUT_MAX_TEXT:
            raise ValueError("PDF exceeds the extracted-text limit")
        if not any(page["text"].strip() for page in pages):
            raise ValueError(
                "PDF has no extractable text; scan/OCR scope is unknown"
            )
        extractor = data["extractor"]
    else:
        pages = [{"page": None, "text": raw.decode("utf-8"), "links": []}]
        if not pages[0]["text"].strip():
            raise ValueError("empty manuscript; citation scope is unknown")
        extractor = {"name": "utf-8", "policy": _INPUT_POLICY}
    fingerprint = {
        "format": kind,
        "extractor": extractor,
        "pages": [
            hashlib.sha256(page["text"].encode()).hexdigest() for page in pages
        ],
    }
    return {
        "input_format": kind,
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "pages": pages,
        "fingerprint": fingerprint,
    }

def _input_blank(value: str) -> str:
    """Mask excluded syntax without changing character offsets or newlines."""
    return "".join("\n" if character == "\n" else " " for character in value)

def _input_mask(text: str, kind: str, *, math: bool = True) -> str:
    """Exclude Markdown code/comments/link syntax and URLs from markers."""
    if kind == "markdown":
        lines = text.splitlines(keepends=True)
        fence, width = None, 0
        masked = []
        for line in lines:
            match = re.match(r" {0,3}(`{3,}|~{3,})", line)
            if fence:
                masked.append(_input_blank(line))
                if (
                    match
                    and match[1][0] == fence
                    and len(match[1]) >= width
                    and not line[match.end() :].strip()
                ):
                    fence = None
            elif match:
                fence, width = match[1][0], len(match[1])
                masked.append(_input_blank(line))
            elif line.startswith("    ") or line.startswith("\t"):
                masked.append(_input_blank(line))
            else:
                masked.append(line)
        text = "".join(masked)
        text = re.sub(
            r"<!--.*?(?:-->|\Z)",
            lambda match: _input_blank(match[0]),
            text,
            flags=re.S,
        )
        if math:
            text = re.sub(
                r"(?<!\\)(`+)(?!`)(.*?)\1(?!`)",
                lambda match: _input_blank(match[0]),
                text,
                flags=re.S,
            )
        text = re.sub(
            r"\[[^\]\n]*\]\([^\n)]*\)",
            lambda match: (
                match[0][: match[0].index("]") + 1]
                + _input_blank(match[0][match[0].index("]") + 1 :])
            ),
            text,
        )
        # Front matter is metadata, not manuscript prose. The caller passes
        # the authoritative bibliography explicitly to audit/job tools.
        text = re.sub(
            r"\A---\s*\r?\n.*?\r?\n(?:---|\.\.\.)[^\n]*(?:\n|\Z)",
            lambda match: _input_blank(match[0]),
            text,
            flags=re.S,
        )
    text = re.sub(
        r"(?:https?://|mailto:)[^\s<>]+",
        lambda match: _input_blank(match[0]),
        text,
    )
    return (
        _engine_parsing._TEX_MATH.sub(  # noqa: SLF001 - package internal
            lambda match: _input_blank(match[0]), text
        )
        if math
        else text
    )

def detect_bibliography_section(
    text: str,
    kind: str = "text",
) -> dict[str, Any] | None:
    """Detect a bibliography section boundary and stop at trailing sections.

    Recognizes standard headings (References, Literature Cited, Works Cited,
    Bibliography, including numbered/Markdown variants) while ignoring masked
    code/comment regions, and stops cleanly at trailing non-bibliography
    headings such as Appendix, Supplementary, Acknowledgements, Checklist,
    Author Contributions, Ethics Statement, or Impact Statement.

    Args:
        text: Manuscript text (single-document or combined multi-page view).
        kind: Manuscript format (``"markdown"``, ``"text"``, or ``"pdf"``).

    Returns:
        Structured section boundary metadata including 1-based line bounds,
        0-based character offsets, heading text, stopping section metadata,
        and ``L<line>| ...`` line-anchored text, or ``None`` if no heading
        is detected.
    """
    if not text:
        return None
    visible = _input_mask(text, kind, math=False)
    raw_lines = text.splitlines(keepends=True)
    visible_lines = visible.splitlines(keepends=True)
    if not raw_lines:
        return None
    line_starts: list[int] = []
    line_ends: list[int] = []
    cursor = 0
    for line in raw_lines:
        line_starts.append(cursor)
        cursor += len(line)
        line_ends.append(cursor)
    headings: list[tuple[int, re.Match[str]]] = []
    for idx, line in enumerate(visible_lines):
        match = _BIB_HEADING_RE.match(line.rstrip("\r\n"))
        if match:
            headings.append((idx, match))
    if not headings:
        return None
    heading_idx, heading_match = headings[-1]
    stop_idx = len(raw_lines)
    stopped_heading: str | None = None
    stopped_line: int | None = None
    for idx in range(heading_idx + 1, len(raw_lines)):
        candidate = visible_lines[idx].rstrip("\r\n")
        if _BIB_END_HEADING_RE.match(candidate):
            stop_idx = idx
            stopped_heading = raw_lines[idx].strip()
            stopped_line = idx + 1
            break
    effective_end_idx = stop_idx
    while (
        effective_end_idx > heading_idx + 1
        and not raw_lines[effective_end_idx - 1].strip()
    ):
        effective_end_idx -= 1
    start_char = line_starts[heading_idx]
    end_char = line_ends[effective_end_idx - 1]
    anchored_lines = [
        f"L{idx + 1}| {raw_lines[idx].rstrip(chr(13) + chr(10))}"
        for idx in range(heading_idx, effective_end_idx)
    ]
    body_start_line = (
        heading_idx + 2
        if heading_idx + 1 < effective_end_idx
        else heading_idx + 1
    )
    return {
        "heading": raw_lines[heading_idx].strip(),
        "heading_title": heading_match.group("title").strip(),
        "start_line": heading_idx + 1,
        "end_line": effective_end_idx,
        "body_start_line": body_start_line,
        "start_char": start_char,
        "end_char": end_char,
        "stopped_at_heading": stopped_heading,
        "stopped_at_line": stopped_line,
        "line_anchored_text": "\n".join(anchored_lines),
    }


def _extract_candidate_ids(
    raw: str,
) -> tuple[dict[str, str], list[str], list[str]]:
    """Extract scholarly IDs and raw URIs directly from reference text."""
    ids: dict[str, str] = {}
    identifiers: list[str] = []
    uris: list[str] = []

    def add_classified(kind: str, value: str) -> None:
        if kind == "unknown" or not value:
            return
        ids.setdefault(kind, value)
        prefix = _ID_PREFIXES.get(kind, kind)
        canonical = f"{prefix}:{value}"
        if canonical not in identifiers:
            identifiers.append(canonical)

    for match in _INLINE_URL_RE.finditer(raw):
        url = match.group(0).rstrip(".,;:")
        if url and url not in uris:
            uris.append(url)
        classified = _classify_pdf_uri(url)
        if classified["kind"] != "uri":
            add_classified(classified["kind"], classified["value"])
    for match in _engine_identifiers._DOI_ANY.finditer(raw):  # noqa: SLF001 - package internal
        token = match.group(0).rstrip(".,;)]}>")
        kind, value = _engine_identifiers._classify(token)  # noqa: SLF001 - package internal
        add_classified(kind, value)
    for match in _INLINE_ARXIV_RE.finditer(raw):
        kind, value = _engine_identifiers._classify(f"arXiv:{match.group(1)}")  # noqa: SLF001 - package internal
        add_classified(kind, value)
    for match in _INLINE_ADS_RE.finditer(raw):
        kind, value = _engine_identifiers._classify(f"bibcode:{match.group(1)}")  # noqa: SLF001 - package internal
        add_classified(kind, value)
    for match in _engine_identifiers._GITHUB_ANY.finditer(raw):  # noqa: SLF001 - package internal
        repo = f"{match.group(1)}/{match.group(2)}"
        kind, value = _engine_identifiers._classify(f"github:{repo}")  # noqa: SLF001 - package internal
        add_classified(kind, value)
    return ids, identifiers, uris


def _split_bibliography_entries(
    body_lines: Sequence[tuple[int, str]],
) -> list[list[tuple[int, str]]]:
    """Split numbered, paragraph-delimited, or author-year reference lines."""
    blocks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    for line_num, content in body_lines:
        if not content.strip():
            if current:
                blocks.append(current)
                current = []
        else:
            current.append((line_num, content))
    if current:
        blocks.append(current)
    entries: list[list[tuple[int, str]]] = []
    for block in blocks:
        numbered_starts = [
            idx
            for idx, (_, line) in enumerate(block)
            if _ENTRY_START_RE.match(line)
        ]
        if len(numbered_starts) >= 2:
            if numbered_starts[0] > 0:
                entries.append(block[: numbered_starts[0]])
            for pos, start_idx in enumerate(numbered_starts):
                next_idx = (
                    numbered_starts[pos + 1]
                    if pos + 1 < len(numbered_starts)
                    else len(block)
                )
                entries.append(block[start_idx:next_idx])
            continue
        if len(blocks) == 1 and not numbered_starts:
            author_starts = [
                idx
                for idx, (_, line) in enumerate(block)
                if _AUTHOR_START_RE.match(line)
            ]
            if len(author_starts) >= 2:
                if author_starts[0] > 0:
                    entries.append(block[: author_starts[0]])
                for pos, start_idx in enumerate(author_starts):
                    next_idx = (
                        author_starts[pos + 1]
                        if pos + 1 < len(author_starts)
                        else len(block)
                    )
                    entries.append(block[start_idx:next_idx])
                continue
        entries.append(block)
    return entries


def _parse_bibliography_candidates(
    text: str,
    section: dict[str, Any] | None,
    *,
    line_page_map: dict[int, tuple[int, int]] | None = None,
    pdf_links: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Parse individual reference entries with anchors, IDs, and PDF URIs."""
    if not section:
        return []
    raw_lines = text.splitlines()
    start_idx = section["start_line"]  # 0-based index of line after heading
    end_idx = section["end_line"]  # 0-based exclusive end
    body_lines: list[tuple[int, str]] = []
    for idx in range(start_idx, min(end_idx, len(raw_lines))):
        global_line = idx + 1
        line_text = raw_lines[idx]
        if (
            line_page_map is not None
            and global_line not in line_page_map
            and _PDF_PAGE_MARKER_RE.match(line_text)
        ):
            continue
        body_lines.append((global_line, line_text))
    entries = _split_bibliography_entries(body_lines)
    candidates: list[dict[str, Any]] = []
    for entry_index, entry_lines in enumerate(entries, 1):
        start_line = entry_lines[0][0]
        end_line = entry_lines[-1][0]
        raw = "\n".join(line.strip() for _, line in entry_lines).strip()
        if not raw:
            continue
        first_line = entry_lines[0][1]
        label_match = _ENTRY_START_RE.match(first_line)
        label: str | None = None
        if label_match:
            label = (
                label_match.group("bracket")
                or (
                    label_match.group("paren").strip("()")
                    if label_match.group("paren")
                    else None
                )
                or label_match.group("dot")
            )
        stripped_first = _ENTRY_STRIP_NUM_RE.sub("", first_line, count=1)
        preview_words = " ".join(stripped_first.split()[:2])
        anchor = f"L{start_line}"
        anchor_preview = f"{anchor} {preview_words}".strip()
        page_coords = [
            line_page_map[ln]
            for ln, _ in entry_lines
            if line_page_map and ln in line_page_map
        ]
        pages = list(dict.fromkeys(page for page, _ in page_coords))
        page = pages[0] if pages else None
        page_line_set = set(page_coords)
        ids, identifiers, uris = _extract_candidate_ids(raw)
        matched_links: list[dict[str, Any]] = []
        raw_lower = raw.lower()
        for link in pdf_links:
            link_page = link.get("page")
            link_line = link.get("page_line")
            by_line = (
                link_line is not None
                and (link_page, link_line) in page_line_set
            )
            by_text = bool(pages) and link_page in pages and (
                link["uri"] in raw
                or (
                    link.get("kind") != "uri"
                    and isinstance(link.get("value"), str)
                    and link["value"].lower() in raw_lower
                )
            )
            if by_line or by_text:
                matched_links.append(link)
                if link["uri"] not in uris:
                    uris.append(link["uri"])
                if link.get("kind") != "uri" and link.get("value"):
                    ids.setdefault(link["kind"], link["value"])
                    canonical = link.get("identifier")
                    if canonical and canonical not in identifiers:
                        identifiers.append(canonical)
        candidates.append(
            {
                "index": entry_index,
                "anchor": anchor,
                "anchor_preview": anchor_preview,
                "start_line": start_line,
                "end_line": end_line,
                "page": page,
                "pages": pages,
                "label": label,
                "raw": raw,
                "ids": ids,
                "identifiers": identifiers,
                "uris": uris,
                "matched_pdf_links": matched_links,
            }
        )
    if pdf_links and candidates:
        candidates_by_page: dict[int, list[dict[str, Any]]] = {}
        for candidate in candidates:
            for page_num in candidate["pages"]:
                candidates_by_page.setdefault(page_num, []).append(candidate)
        matched_uris = {
            (link.get("page"), link["uri"])
            for candidate in candidates
            for link in candidate["matched_pdf_links"]
        }
        for link in pdf_links:
            page_num = link.get("page")
            if (
                link.get("page_line") is not None
                or page_num is None
                or (page_num, link["uri"]) in matched_uris
            ):
                continue
            page_candidates = candidates_by_page.get(page_num, [])
            if len(page_candidates) == 1:
                target = page_candidates[0]
                target["matched_pdf_links"].append(link)
                if link["uri"] not in target["uris"]:
                    target["uris"].append(link["uri"])
                if link.get("kind") != "uri" and link.get("value"):
                    target["ids"].setdefault(link["kind"], link["value"])
                    canonical = link.get("identifier")
                    if canonical and canonical not in target["identifiers"]:
                        target["identifiers"].append(canonical)
    return candidates


def _document_bibliography_plan(
    snapshot: dict[str, Any],
) -> tuple[
    str,
    dict[int, tuple[int, int]] | None,
    dict[str, Any] | None,
    dict[int | None, tuple[int, int]],
]:
    """Build combined text, page-line map, and per-page bibliography spans."""
    kind = snapshot["input_format"]
    if kind != "pdf":
        raw = snapshot["pages"][0]["text"]
        section = detect_bibliography_section(raw, kind)
        spans: dict[int | None, tuple[int, int]] = {}
        if section is not None:
            spans[None] = (section["start_char"], section["end_char"])
        return raw, None, section, spans
    views: list[str] = []
    line_page_map: dict[int, tuple[int, int]] = {}
    page_char_ranges: dict[int, tuple[int, int]] = {}
    global_line = 0
    char_cursor = 0
    for page in snapshot["pages"]:
        number = page["page"]
        raw = page["text"]
        if views:
            char_cursor += 1  # joining newline between page views
        header = f"Page {number}\n"
        views.append(header + raw)
        global_line += 1  # synthetic "Page N" line
        content_start = char_cursor + len(header)
        content_end = content_start + len(raw)
        page_char_ranges[number] = (content_start, content_end)
        page_lines = raw.splitlines()
        if not page_lines:
            page_lines = [""]
        for page_line_num in range(1, len(page_lines) + 1):
            global_line += 1
            line_page_map[global_line] = (number, page_line_num)
        if raw.endswith("\n"):
            global_line += 1
            line_page_map[global_line] = (number, len(page_lines) + 1)
        char_cursor = content_end
    combined = "\n".join(views)
    section = detect_bibliography_section(combined, kind)
    spans = {}
    if section is not None:
        sec_start, sec_end = section["start_char"], section["end_char"]
        sec_pages: list[int] = []
        for page in snapshot["pages"]:
            number = page["page"]
            p_start, p_end = page_char_ranges[number]
            ov_start = max(sec_start, p_start)
            ov_end = min(sec_end, p_end)
            if ov_start < ov_end:
                spans[number] = (ov_start - p_start, ov_end - p_start)
                sec_pages.append(number)
        section["pages"] = sec_pages
    return combined, line_page_map, section, spans


def _input_references(
    text: str,
    kind: str,
    bib_span: tuple[int, int] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Retain printed references as raw, unverified manuscript records."""
    records = []
    visible = _input_mask(text, kind, math=False)
    native_keys = {
        key
        for marker in _input_native_markers(_input_mask(text, kind))[0]
        for key in marker["keys"]
    }
    spans: list[tuple[int, int, str | None]] = []
    if kind == "markdown":
        metadata = re.match(
            r"\A---[^\n]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[^\n]*(?:\n|\Z)",
            text,
            re.S,
        )
        if metadata and re.search(
            r"(?im)^[ \t]*[\"']?references[\"']?[ \t]*:", metadata[1]
        ):
            spans.append((metadata.start(), metadata.end(), None))
    if bib_span is not None:
        spans.append((bib_span[0], bib_span[1], None))
    else:
        section = detect_bibliography_section(text, kind)
        if section is not None:
            spans.append((section["start_char"], section["end_char"], None))
    for match in re.finditer(
        r"(?m)^[ \t]{0,3}\[(@?[\w][\w:./+\-]*)\]:[^\n]*(?:\n(?:[ \t]+[^\n]*))*",
        visible,
    ):
        # Ordinary Markdown link definitions contain only a URL/title;
        # citation-looking definitions remain explicit unverified metadata.
        body = text[match.start() : match.end()].split("]:", 1)[1].strip()
        if match[1].lstrip("@") not in native_keys and re.fullmatch(
            r"<?https?://[^\s>]+>?(?:\s+[\"'].+[\"'])?", body
        ):
            continue
        if not any(start <= match.start() < end for start, end, _ in spans):
            spans.append((match.start(), match.end(), match[1].lstrip("@")))
    chars = list(text)
    for start, end, key in spans:
        records.append(
            {
                "key": key,
                "raw": text[start:end],
                "start": start,
                "end": end,
                "kind": "printed-reference-block",
                "line": text.count("\n", 0, start) + 1,
            }
        )
        chars[start:end] = _input_blank(text[start:end])
    return "".join(chars), records

def _input_native_markers(
    text: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse explicit Pandoc-style keys, retaining uncertain marker syntax."""
    markers, diagnostics, occupied = [], [], []
    for match in re.finditer(r"(?<!\\)\[([^\[\]\n]*)\]", text):
        body = match[1]
        keys = re.findall(r"(?<![\w\\])@([\w][\w:./+\-]*)", body)
        if "@" in body and (not keys or body.rstrip().endswith(";")):
            diagnostics.append(
                {
                    "code": "malformed-citation-marker",
                    "message": "Malformed explicit citation marker",
                    "start": match.start(),
                    "end": match.end(),
                }
            )
            occupied.append((match.start(), match.end()))
        elif keys:
            if "@" in re.sub(r"(?<![\w\\])@[\w][\w:./+\-]*", "", body):
                diagnostics.append(
                    {
                        "code": "malformed-citation-marker",
                        "message": "Ambiguous explicit citation marker",
                        "start": match.start(),
                        "end": match.end(),
                    }
                )
            else:
                markers.append(
                    {"start": match.start(), "end": match.end(), "keys": keys}
                )
            occupied.append((match.start(), match.end()))
        elif re.fullmatch(r"\s*\d+(?:\s*[,;\-–]\s*\d+)*\s*", body):
            diagnostics.append(
                {
                    "code": "unsupported-citation-syntax",
                    "message": (
                        "Numeric marker needs an explicit review mapping"
                    ),
                    "start": match.start(),
                    "end": match.end(),
                }
            )
    for match in re.finditer(
        r"\[\s*\d+(?:[ ,;–-]\d+)*(?=[^\]\n]*(?:\n|\Z))", text
    ):
        if (
            "]"
            not in text[
                match.end() : text.find("\n", match.end())
                if "\n" in text[match.end() :]
                else len(text)
            ]
        ):
            diagnostics.append(
                {
                    "code": "malformed-citation-marker",
                    "message": "Unclosed numeric citation marker",
                    "start": match.start(),
                    "end": match.end(),
                }
            )
    remainder = list(text)
    for start, end in occupied:
        remainder[start:end] = _input_blank(text[start:end])
    remaining = "".join(remainder)
    for match in re.finditer(r"(?<![\w\\@])@([\w][\w:./+\-]*)", remaining):
        # Unclosed bracket syntax is never silently reinterpreted as a
        # complete narrative citation.
        before = remaining[
            max(0, remaining.rfind("\n", 0, match.start())) : match.start()
        ]
        if before.count("[") > before.count("]"):
            diagnostics.append(
                {
                    "code": "malformed-citation-marker",
                    "message": "Unclosed citation cluster",
                    "start": match.start(),
                    "end": match.end(),
                }
            )
        else:
            key = match[1].rstrip(".:/")
            markers.append(
                {
                    "start": match.start(),
                    "end": match.start() + 1 + len(key),
                    "keys": [key],
                }
            )
    for match in re.finditer(
        r"[\[(][^()\[\]\n]*(?:18|19|20)\d{2}[a-z]?"
        r"[^()\[\]\n]*(?:[\])]|(?=\n|\Z))",
        remaining,
    ):
        diagnostics.append(
            {
                "code": "unsupported-citation-syntax",
                "message": (
                    "Author-year marker needs an explicit review mapping"
                ),
                "start": match.start(),
                "end": match.end(),
            }
        )
    return sorted(markers, key=lambda item: item["start"]), diagnostics

def _input_validate_mappings(
    snapshot: dict[str, Any], values: Any
) -> list[dict[str, Any]]:
    """Validate exact, nonoverlapping review bindings."""
    if not isinstance(values, list) or len(values) > 2000:
        raise ValueError("citations must be a list of at most 2000 mappings")
    pages = {page["page"]: page["text"] for page in snapshot["pages"]}
    _, _, _, bib_spans = _document_bibliography_plan(snapshot)
    result: list[dict[str, Any]] = []
    visible_pages = {
        page: _input_mask(
            _input_references(
                text, snapshot["input_format"], bib_spans.get(page)
            )[0],
            snapshot["input_format"],
        )
        for page, text in pages.items()
    }
    native_pages = {
        page: _input_native_markers(text)[0]
        for page, text in visible_pages.items()
    }
    for item in values:
        value = (
            dataclasses.asdict(item)
            if isinstance(item, _engine_models.InputCitation)
            else item
        )
        if (
            not isinstance(value, dict)
            or not {"start", "end", "key", "marker"} <= set(value)
            or set(value) - {"start", "end", "key", "marker", "page"}
        ):
            raise ValueError(
                "mapping requires start, end, key and exact marker"
            )
        value = dict(value)
        value.setdefault("page", None)
        start, end, page = value["start"], value["end"], value["page"]
        if (
            type(start) is not int
            or type(end) is not int
            or (page is not None and type(page) is not int)
            or page not in pages
            or not 0 <= start < end <= len(pages[page])
            or not isinstance(value["marker"], str)
            or pages[page][start:end] != value["marker"]
            or not isinstance(value["key"], str)
            or _INPUT_KEY.fullmatch(value["key"]) is None
        ):
            raise ValueError(
                "mapping does not match exact current page/text offsets"
            )
        visible = visible_pages[page]
        if visible[start:end] != pages[page][start:end]:
            raise ValueError(
                "mapping overlaps excluded code, math, comments or URL syntax"
            )
        native = native_pages[page]
        if any(
            start < marker["end"] and end > marker["start"] for marker in native
        ):
            raise ValueError(
                "explicit native citations do not need review mappings"
            )
        for previous in result:
            if previous["page"] != page:
                continue
            if start < previous["end"] and end > previous["start"]:
                if (start, end) != (
                    previous["start"],
                    previous["end"],
                ) or value["key"] == previous["key"]:
                    raise ValueError(
                        "overlapping or duplicate citation mappings"
                    )
        result.append(value)
    return sorted(
        result,
        key=lambda value: (
            value["page"] or 0,
            value["start"],
            value["end"],
            value["key"],
        ),
    )

def _input_manifest_safe(path: str, manuscript: str) -> None:
    """Protect original inputs and ledger before creating a mapping lock."""
    if os.path.islink(os.path.dirname(path)):
        raise ValueError("input manifest directory is a symlink")
    inputs = [
        manuscript,
        os.path.join(
            os.path.dirname(manuscript),
            _engine_config.PROJECT_DIR,
            "ledger.json",
        ),
    ]
    for output in (path, path + ".lock"):
        if (
            os.path.islink(output)
            or os.path.exists(output)
            and os.stat(output).st_nlink > 1
        ):
            raise ValueError("input manifest or lock is a symlink or hardlink")
        for source in inputs:
            if (
                os.path.realpath(output) == os.path.realpath(source)
                or os.path.exists(output)
                and os.path.exists(source)
                and os.path.samefile(output, source)
            ):
                raise ValueError("input manifest or lock aliases an input")

def register_input(
    tex_path: str, citations: list[_engine_models.InputCitation], reason: str
) -> dict[str, Any]:
    """Bind explicit review mappings to unchanged Markdown/text/PDF snapshots.

    Args:
        tex_path: Manuscript path; the legacy parameter name is retained.
        citations: Exact offset/key/marker mappings, with a page for PDFs.
        reason: Substantive explanation of the caller's interpretation.

    Returns:
        The saved manifest location. Mappings never establish identity or
        completeness and always remain review-only when nonempty.
    """
    try:
        if (
            not isinstance(tex_path, str)
            or not tex_path
            or not isinstance(reason, str)
            or len(reason.strip()) < 15
        ):
            raise ValueError(
                "give a manuscript path and substantive mapping reason"
            )
        path = os.path.abspath(tex_path)
        snapshot = _input_snapshot(path)
        mappings = _input_validate_mappings(snapshot, citations)
        manifest = _input_manifest_path(path)
        _input_manifest_safe(manifest, path)
        with _engine_persistence._file_lock(manifest):  # noqa: SLF001 - package internal
            digest = _engine_persistence._audit_file_digest(path)  # noqa: SLF001 - package internal
            if digest != snapshot["raw_sha256"]:
                raise ValueError(
                    "manuscript changed while mapping; extract again"
                )
            _input_manifest_safe(manifest, path)
            value = {
                "schema_version": 1,
                "path": path,
                "raw_sha256": snapshot["raw_sha256"],
                "fingerprint": snapshot["fingerprint"],
                "citations": mappings,
                "reason": reason.strip(),
                "policy": _INPUT_POLICY,
            }
            serialized = json.dumps(value, ensure_ascii=False, indent=2)
            if len(serialized.encode("utf-8")) > 1024 * 1024:
                raise ValueError("input mapping manifest exceeds 1 MiB")
            _engine_persistence._atomic_write(manifest, serialized)  # noqa: SLF001 - package internal
        return {
            "ok": True,
            "registered": True,
            "manifest_path": manifest,
            "n_mappings": len(mappings),
            "review_only": True,
        }
    except (OSError, ValueError, RuntimeError) as error:
        return {"ok": False, "registered": False, "error": str(error)}

def _input_mappings(
    path: str, snapshot: dict[str, Any]
) -> tuple[list[dict[str, Any]], str | None]:
    """Read mappings bound to the exact bytes and extraction policy."""
    manifest = _input_manifest_path(path)
    _input_manifest_safe(manifest, path)
    if not os.path.exists(manifest):
        return [], None
    with open(manifest, "rb") as source:
        raw = source.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("input manifest exceeds its size limit")
    value = json.loads(raw)
    if (
        not isinstance(value, dict)
        or set(value)
        != {
            "schema_version",
            "path",
            "raw_sha256",
            "fingerprint",
            "citations",
            "reason",
            "policy",
        }
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["path"] != path
        or value["raw_sha256"] != snapshot["raw_sha256"]
        or value["fingerprint"] != snapshot["fingerprint"]
        or value["policy"] != _INPUT_POLICY
        or not isinstance(value["reason"], str)
        or len(value["reason"].strip()) < 15
    ):
        raise ValueError(
            "input mapping is stale or malformed; register_input again"
        )
    return _input_validate_mappings(
        snapshot, value["citations"]
    ), hashlib.sha256(raw).hexdigest()

def _strip_tex_comments(text: str) -> str:
    """Blank comments while preserving source character offsets and lines."""
    def blank(match: re.Match[str]) -> str:
        return "".join("\n" if char == "\n" else " " for char in match[0])

    text = re.sub(r"(?<!\\)%[^\n]*", blank, text)
    text = re.sub(
        r"\\begin\{comment\}.*?\\end\{comment\}", blank, text, flags=re.S
    )
    return re.sub(r"\\iffalse.*?\\fi", blank, text, flags=re.S)

def _braced(text: str, i: int) -> tuple[str, int]:
    """text[i] == '{' → (inner, index after the matching '}')."""
    j = _engine_parsing._find_close(text, i)  # noqa: SLF001 - package internal
    return (text[i + 1:j], j + 1) if j > 0 else ("", i + 1)

def _tex_file_arguments(text: str, commands: tuple[str, ...]) -> list[str]:
    """Read literal filenames, failing on malformed or dynamic declarations."""
    arguments = []
    pattern = r"\\(" + "|".join(re.escape(cmd) for cmd in commands) + r")\b"
    for match in re.finditer(pattern, text):
        index = match.end()
        while index < len(text) and text[index].isspace():
            index += 1
        if index < len(text) and text[index] == "[":
            closing = text.find("]", index + 1)
            if closing < 0:
                raise ValueError(f"unterminated options for \\{match[1]}")
            index = closing + 1
            while index < len(text) and text[index].isspace():
                index += 1
        if index < len(text) and text[index] == "{":
            closing = _engine_parsing._find_close(text, index)  # noqa: SLF001 - package internal
            if closing < 0:
                raise ValueError(f"unterminated filename for \\{match[1]}")
            argument = text[index + 1:closing].strip()
        elif match[1] == "input":
            filename = re.match(r"[^\\{}\s]+", text[index:])
            argument = filename[0] if filename else ""
        else:
            argument = ""
        if not argument or re.search(r"[\\{}#$]", argument):
            raise ValueError(
                f"missing, malformed or dynamic filename for \\{match[1]}"
            )
        arguments.append(argument)
    return arguments

def _gather_tex(
    main_path: str,
    seen: set[str] | None = None,
    root: str | None = None,
    snapshots: dict[str, str] | None = None,
) -> list[tuple[str, str]]:
    r"""Gather (path, comment-stripped text) for main and included TeX files.

    Follows ``\input``, ``\include``, and ``\subfile`` directives.
    """
    seen = seen if seen is not None else set()
    main_path = os.path.abspath(main_path)
    root = root if root is not None else os.path.dirname(main_path)
    if main_path in seen:
        return []
    if not os.path.isfile(main_path):
        raise ValueError(f"missing included TeX file: {main_path}")
    seen.add(main_path)
    with open(main_path, encoding="utf-8", newline="") as fh:
        original = fh.read()
    if snapshots is not None:
        snapshots[main_path] = original
    text = _strip_tex_comments(original)
    files = [(main_path, text)]
    for argument in _tex_file_arguments(text, ("input", "include", "subfile")):
        cand = os.path.join(root, argument)
        if not os.path.splitext(cand)[1]:
            cand += ".tex"
        files += _gather_tex(cand, seen, root, snapshots)
    return files

def _cite_instances(
    text: str,
) -> Iterator[tuple[str, list[str], int, int]]:
    r"""Yield (cmd, keys, start, end) for each TeX citation command.

    Multi-group ``\cites``-style commands carry several ``([pre][post]{keys})``
    groups.
    """
    n = len(text)
    for m in _engine_parsing._CITE_CMD.finditer(text):  # noqa: SLF001 - package internal
        cmd = m.group("cmd")
        if cmd.lower() in _engine_parsing._CITE_EXCLUDE:  # noqa: SLF001 - package internal
            continue
        i, keys, groups = m.end(), [], 0
        while True:
            j = i
            while j < n and text[j].isspace():
                j += 1
            while j < n and text[j] == "[":
                k = text.find("]", j)
                if k < 0:
                    break
                j = k + 1
                while j < n and text[j].isspace():
                    j += 1
            if j < n and text[j] == "{":
                inner, i = _braced(text, j)
                keys += [k.strip() for k in inner.split(",") if k.strip()]
                groups += 1
                if cmd.lower().endswith("cites"):
                    continue
            break
        if groups:
            yield cmd, keys, m.start(), i

def _replace_cmd_arg(
    text: str, cmd: str, fn: Callable[[str], str]
) -> str:
    r"""Replace \cmd[opt]{arg} with fn(arg), brace-aware, everywhere."""
    pat = re.compile(r"\\" + cmd + r"\*?\s*(?:\[[^\]]*\])?\s*\{")
    out, i = [], 0
    while True:
        m = pat.search(text, i)
        if not m:
            out.append(text[i:])
            return "".join(out)
        inner, end = _braced(text, m.end() - 1)
        out.append(text[i:m.start()])
        out.append(fn(inner))
        i = end

def _clean_tex(t: str) -> str:
    """LaTeX → readable prose, preserving citations and mathematical content."""
    math: list[str] = []

    def _stash_math(match: re.Match[str]) -> str:
        math.append(re.sub(r"\s+", " ", match[0]))
        return f"\u27e8m{len(math) - 1}\u27e9"

    t = _engine_parsing._TEX_MATH.sub(_stash_math, t)  # noqa: SLF001 - package internal
    t = re.sub(
        r"\\(?:includegraphics|label|vspace|hspace|bibliographystyle|"
        r"bibliography|addbibresource|graphicspath|usepackage|documentclass|"
        r"setlength|newcommand|renewcommand|def|input|include|subfile|"
        r"affiliation|affil|author|email|correspondingauthor|orcid|keywords|"
        r"received|revised|accepted|submitjournal|shorttitle|shortauthors|"
        r"thanks|date)\*?(?:\[[^\]]*\])?(?:\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})?",
        " ",
        t,
    )
    t = _replace_cmd_arg(t, "footnote", lambda a: f" (footnote: {a.strip()}) ")
    t = _replace_cmd_arg(t, "href", lambda _: "")  # url part
    for cmd in (
        "section",
        "subsection",
        "subsubsection",
        "paragraph",
        "chapter",
        "title",
    ):
        t = _replace_cmd_arg(t, cmd, lambda a: f"\n\n{a.strip()}.\n\n")
    for cmd in (
        "emph",
        "textbf",
        "textit",
        "texttt",
        "textsc",
        "textrm",
        "textsf",
        "text",
        "mbox",
        "underline",
        "url",
        "caption",
        "textsuperscript",
        "textsubscript",
        "textcolor",
        "abstract",
        "quote",
    ):
        t = _replace_cmd_arg(t, cmd, lambda a: a)
    t = re.sub(
        r"\\(?:ref|eqref|cref|Cref|autoref|pageref|citetext|nameref)"
        r"\*?\{[^}]*\}",
        "[ref]",
        t,
    )
    t = re.sub(
        r"\\(?:begin|end)\{[^}]*\}(?:\[[^\]]*\])?(?:\{[^{}]*\})*", "\n", t
    )
    t = re.sub(r"\\item\b", "\n- ", t)
    for a, b in (
        ("\\ldots", "..."),
        ("\\dots", "..."),
        ("\\%", "%"),
        ("\\&", "&"),
        ("\\_", "_"),
        ("\\#", "#"),
        ("\\$", "$"),
        ("~", " "),
        ("---", " -- "),
        ("``", '"'),
        ("''", '"'),
        ("\\,", " "),
        ("\\ ", " "),
    ):
        t = t.replace(a, b)
    t = re.sub(r"\\[a-zA-Z]+\*?(?![a-zA-Z])", " ", t)
    t = re.sub(r"[{}]", "", t)
    t = re.sub(r"\u27e8m(\d+)\u27e9", lambda m: math[int(m.group(1))], t)
    t = re.sub(r"[ \t]+", " ", t)
    return t

def _extract_tex_cites(tex_path: str) -> dict[str, Any]:
    r"""Extract every citation instance in a LaTeX document.

    Follows ``\input`` / ``\include``, capturing the claim sentence, context,
    file, line, cite keys, declared ``.bib`` files, and documentclass.
    ``\nocite`` instances are flagged ``nocite=true``.
    """
    tex_path = os.path.abspath(tex_path)
    if not os.path.exists(tex_path):
        return {"error": f"{tex_path} not found"}
    source_snapshots: dict[str, str] = {}
    try:
        files = _gather_tex(tex_path, snapshots=source_snapshots)
    except (OSError, ValueError) as exc:
        return {"ok": False, "complete": False, "error": str(exc)}
    cites: list[_engine_models.CitationInstance] = []
    bib_files, docclass = [], None
    inline_bibliography = []
    sentences = []
    for path, text in files:
        for env in re.finditer(
            r"\\begin\{thebibliography\}(?:\{[^}]*\})?"
            r"(.*?)\\end\{thebibliography\}", text, re.S
        ):
            items = list(
                re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}", env[1])
            )
            parsed_items = {item.start() for item in items}
            if (
                not items
                or any(token.start() not in parsed_items
                       for token in re.finditer(r"\\bibitem\b", env[1]))
                or any(_INPUT_KEY.fullmatch(item[1]) is None for item in items)
            ):
                return {
                    "ok": False,
                    "complete": False,
                    "scope_complete": False,
                    "error": "malformed or unsupported inline "
                             "bibliography item",
                }
            for index, item in enumerate(items):
                start = env.start(1) + item.start()
                end = env.start(1) + (
                    items[index + 1].start()
                    if index + 1 < len(items)
                    else len(env[1])
                )
                raw = source_snapshots[path]
                inline_bibliography.append({
                    "key": item[1], "raw": raw[start:end], "file": path,
                    "line": raw.count("\n", 0, start) + 1,
                    "start": start, "end": end,
                    "kind": "inline-bibliography-entry",
                    "source_byte_start": len(raw[:start].encode("utf-8")),
                    "source_byte_end": len(raw[:end].encode("utf-8")),
                })
        text = re.sub(
            r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}",
            lambda match: _input_blank(match[0]),
            text,
            flags=re.S,
        )
        if re.search(r"\\(?:bibitem|begin\{thebibliography\})", text):
            return {
                "ok": False,
                "complete": False,
                "error": "malformed inline bibliography",
            }
        m = re.search(r"\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}", text)
        if m and not docclass:
            docclass = m.group(1)
        try:
            declarations = _tex_file_arguments(
                text, ("bibliography", "addbibresource")
            )
        except ValueError as exc:
            return {"ok": False, "complete": False, "error": f"{path}: {exc}"}
        for declaration in declarations:
            for b in declaration.split(","):
                b = b.strip()
                if b:
                    p = os.path.join(os.path.dirname(tex_path), b)
                    bib_files.append(p if p.endswith(".bib") else p + ".bib")
        instances = list(_cite_instances(text))
        parsed_starts = {instance[2] for instance in instances}
        for command in _engine_parsing._CITE_CMD.finditer(text):  # noqa: SLF001 - package internal
            cmd_name = command.group("cmd").lower()
            if (
                cmd_name not in _engine_parsing._CITE_EXCLUDE  # noqa: SLF001 - package internal
                and command.start() not in parsed_starts
            ):
                return {"ok": False, "complete": False,
                        "error": f"malformed citation in {path}"}
        if any(not item[1] for item in instances):
            return {"ok": False, "complete": False,
                    "error": f"empty or malformed citation in {path}"}
        tokens: dict[int, dict[str, Any]] = {}
        out: list[str] = []
        last = 0
        for n, (cmd, keys, s, e) in enumerate(instances):
            out.append(text[last:s])
            out.append(f" \u27e8cite#{n}\u27e9 ")
            last = e
            tokens[n] = {
                "cmd": cmd, "keys": keys, "line": text.count("\n", 0, s) + 1,
                "source_start": s, "source_end": e, "source_index": n,
            }
        out.append(text[last:])
        joined = "".join(out)
        m = re.search(r"\\begin\{document\}", joined)
        document = joined[m.end():] if m else joined
        prose = _clean_tex(document)
        doc_tokens = _engine_parsing._CITE_TOKEN.findall(document)  # noqa: SLF001 - package internal
        prose_tokens = _engine_parsing._CITE_TOKEN.findall(prose)  # noqa: SLF001 - package internal
        if Counter(doc_tokens) != Counter(prose_tokens):
            return {
                "ok": False,
                "complete": False,
                "error": (
                    f"citation lost in unsupported TeX structure in {path}"
                ),
            }

        render = functools.partial(_input_render, tokens=tokens)

        sents = []
        for para in re.split(r"\n\s*\n", prose):
            cleaned_para = re.sub(r"\s+", " ", para).strip()
            sents.extend(_engine_text._split_sentences(cleaned_para))  # noqa: SLF001 - package internal
        source_text = source_snapshots[path]
        for si, sent in enumerate(sents):
            matches = list(_engine_parsing._CITE_TOKEN.finditer(sent))  # noqa: SLF001 - package internal
            if not matches:
                continue
            claim = render(sent)
            context = " ".join(
                render(value) for value in sents[max(0, si - 1):si + 2]
            )
            anchors = [tokens[int(match[1])] for match in matches]
            location_id = _engine_identifiers._atomic_digest(  # noqa: SLF001 - package internal
                [tex_path, path, anchors[0]["source_index"]]
            )
            sentence_id = _engine_identifiers._atomic_digest(  # noqa: SLF001 - package internal
                [tex_path, path, anchors, claim, context]
            )
            citation_ids: list[str] = []
            sentence: dict[str, Any] = {
                "sentence_id": sentence_id, "location_id": location_id,
                "file": path, "tex_path": tex_path,
                "claim": claim, "context": context,
                "citation_ids": citation_ids,
                "offset_unit": "unicode-codepoint",
            }
            for tm in matches:
                t = tokens[int(tm.group(1))]
                marker = "⟨cite:" + ",".join(t["keys"]) + "⟩"
                marker_start = len(render(sent[:tm.start()]))
                marker_end = marker_start + len(marker)
                for key_index, key in enumerate(t["keys"]):
                    occurrence_id = _engine_identifiers._atomic_digest(  # noqa: SLF001 - package internal
                        [sentence_id, t["source_index"], key_index, key]
                    )
                    citation_ids.append(occurrence_id)
                    cites.append({
                        "key": key, "cmd": t["cmd"], "file": path,
                        "tex_path": tex_path,
                        "line": t["line"], "claim": claim, "context": context,
                        "nocite": t["cmd"].lower() == "nocite" or key == "*",
                        "occurrence_id": occurrence_id,
                        "sentence_id": sentence_id,
                        "location_id": location_id,
                        "marker_start": marker_start, "marker_end": marker_end,
                        "source_start": t["source_start"],
                        "source_end": t["source_end"],
                        "source_byte_start": len(
                            source_text[:t["source_start"]].encode("utf-8")
                        ),
                        "source_byte_end": len(
                            source_text[:t["source_end"]].encode("utf-8")
                        ),
                        "source_command": source_text[
                            t["source_start"]:t["source_end"]
                        ],
                    })
            sentences.append(sentence)
    keys = sorted({c["key"] for c in cites if c["key"] != "*"})
    by_key: dict[str, list[int]] = {}
    for i, c in enumerate(cites):
        by_key.setdefault(c["key"], []).append(i)
    return {
        "input_format": "latex",
        "scope_complete": len({item["key"] for item in inline_bibliography})
        == len(inline_bibliography),
        "review_only": bool(inline_bibliography),
        "inline_bibliography": inline_bibliography,
        "diagnostics": [
            {
                "code": "inline-bibliography-unverified",
                "message": "Printed inline references require migration "
                           "to verified official exports",
                **item,
            }
            for item in inline_bibliography
        ],
        "complete": True,
        "main": tex_path,
        "files": [p for p, _ in files],
        "documentclass": docclass,
        "bib_files": list(dict.fromkeys(bib_files)),
        "n_instances": len(cites),
        "n_keys": len(keys),
        "keys": keys,
        "cites": cites,
        "by_key": by_key,
        "sentences": sentences,
        "source_digests": {
            path: hashlib.sha256(raw.encode("utf-8")).hexdigest()
            for path, raw in source_snapshots.items()
        },
    }

def _input_render(value: str, tokens: dict[int, dict[str, Any]]) -> str:
    """Render internal occurrence tokens without altering claim semantics."""
    value = _engine_parsing._CITE_TOKEN.sub(  # noqa: SLF001 - package internal
        lambda token: "⟨cite:" + ",".join(tokens[int(token[1])]["keys"]) + "⟩",
        value,
    )
    return re.sub(r"⟩ (?=[,.;:)\]])", "⟩", value)

def extract_cites(tex_path: str) -> dict[str, Any]:
    """Extract exact citation occurrences from TeX, Markdown, text, or PDF.

    PDF and explicit review mappings never establish complete strict scope.
    Original text offsets are Unicode codepoints; PDF offsets are page-local.

    Args:
        tex_path: Main manuscript path; legacy parameter name is retained.

    Returns:
        Observed citations, exact source locations, extraction diagnostics
        and explicit completeness and review-only flags.
    """
    try:
        path = os.path.abspath(tex_path)
        if _input_format(path) == "latex":
            return _extract_tex_cites(path)
        snapshot = _input_snapshot(path)
        mappings, manifest_digest = _input_mappings(path, snapshot)
        kind = snapshot["input_format"]
        if any(
            _engine_parsing._CITE_TOKEN.search(page["text"])  # noqa: SLF001 - package internal
            for page in snapshot["pages"]
        ):
            raise ValueError("reserved internal citation token in manuscript")
        fingerprint = snapshot["fingerprint"]
        combined_text, line_page_map, bibliography_section, bib_spans = (
            _document_bibliography_plan(snapshot)
        )
        pdf_links: list[dict[str, Any]] = []
        pdf_links_by_page: dict[str, list[dict[str, Any]]] = {}
        if kind == "pdf":
            for page in snapshot["pages"]:
                page_links = list(page.get("links", []))
                pdf_links_by_page[str(page["page"])] = page_links
                pdf_links.extend(page_links)
            if bibliography_section is not None:
                bib_pages = set(bibliography_section.get("pages", []))
                bibliography_section["page_links"] = [
                    link for link in pdf_links if link.get("page") in bib_pages
                ]
        bibliography_candidates = _parse_bibliography_candidates(
            combined_text,
            bibliography_section,
            line_page_map=line_page_map,
            pdf_links=pdf_links,
        )
        cites: list[_engine_models.CitationInstance] = []
        sentences, diagnostics = [], []
        views: list[str] = []
        inline_bibliography = []
        for page in snapshot["pages"]:
            raw, number = page["text"], page["page"]
            body, references = _input_references(
                raw, kind, bib_spans.get(number)
            )
            for item in references:
                item.update(
                    file=path,
                    page=number,
                    offset_unit="extracted-page-unicode-codepoint"
                    if number
                    else "unicode-codepoint",
                    source_byte_start=None
                    if number
                    else len(raw[: item["start"]].encode("utf-8")),
                    source_byte_end=None
                    if number
                    else len(raw[: item["end"]].encode("utf-8")),
                )
                inline_bibliography.append(item)
                diagnostics.append(
                    {
                        "code": "printed-reference-unverified",
                        "message": (
                            "Printed references require migration to "
                            "verified official exports"
                        ),
                        **item,
                    }
                )
            visible = _input_mask(body, kind, math=False)
            detection = _input_mask(body, kind)
            markers, issues = _input_native_markers(detection)
            manual = [item for item in mappings if item.get("page") == number]
            for item in manual:
                existing = next(
                    (
                        marker
                        for marker in markers
                        if marker["start"] == item["start"]
                        and marker["end"] == item["end"]
                    ),
                    None,
                )
                if existing:
                    existing["keys"].append(item["key"])
                else:
                    markers.append(
                        {
                            "start": item["start"],
                            "end": item["end"],
                            "keys": [item["key"]],
                        }
                    )
            issues = [
                item
                for item in issues
                if not any(
                    mapping["start"] <= item["start"]
                    and mapping["end"] >= item["end"]
                    for mapping in manual
                )
            ]
            diagnostics.extend(
                {**item, "file": path, "page": number} for item in issues
            )
            markers.sort(key=lambda item: item["start"])
            parts, last, tokens = [], 0, {}
            display_base = sum(value.count("\n") + 1 for value in views)
            if number is not None:
                views.append(f"Page {number}\n" + raw)
            for index, marker in enumerate(markers):
                parts.extend(
                    [visible[last : marker["start"]], f" ⟨cite#{index}⟩ "]
                )
                last = marker["end"]
                tokens[index] = marker
            parts.append(visible[last:])
            prose = "".join(parts)
            sents = []
            for paragraph in re.split(r"\n\s*\n", prose):
                cleaned_para = re.sub(r"\s+", " ", paragraph).strip()
                sents.extend(_engine_text._split_sentences(cleaned_para))  # noqa: SLF001 - package internal

            render = functools.partial(_input_render, tokens=tokens)

            for index, sent in enumerate(sents):
                matches = list(_engine_parsing._CITE_TOKEN.finditer(sent))  # noqa: SLF001 - package internal
                if not matches:
                    continue
                claim = render(sent)
                context = " ".join(
                    render(value)
                    for value in sents[max(0, index - 1) : index + 2]
                )
                anchors = [tokens[int(match[1])] for match in matches]
                location = _engine_identifiers._atomic_digest(  # noqa: SLF001 - package internal
                    [path, number, anchors[0]["start"]]
                )
                identity = _engine_identifiers._atomic_digest(  # noqa: SLF001 - package internal
                    [
                        path,
                        number,
                        anchors,
                        claim,
                        context,
                        snapshot["raw_sha256"],
                        fingerprint,
                        manifest_digest,
                    ]
                )
                sentence = {
                    "sentence_id": identity,
                    "location_id": location,
                    "file": path,
                    "tex_path": path,
                    "claim": claim,
                    "context": context,
                    "citation_ids": [],
                    "offset_unit": "unicode-codepoint",
                    "page": number,
                }
                for match in matches:
                    marker = tokens[int(match[1])]
                    marker_start = len(render(sent[: match.start()]))
                    for key_index, key in enumerate(marker["keys"]):
                        occurrence = _engine_identifiers._atomic_digest(  # noqa: SLF001 - package internal
                            [identity, int(match[1]), key_index, key]
                        )
                        sentence["citation_ids"].append(occurrence)
                        start, end = marker["start"], marker["end"]
                        page_line = raw.count("\n", 0, start) + 1
                        cites.append(
                            {
                                "key": key,
                                "cmd": "input-cite",
                                "file": path,
                                "tex_path": path,
                                "line": page_line
                                + display_base
                                + (1 if number else 0),
                                "page_line": page_line,
                                "page": number,
                                "claim": claim,
                                "context": context,
                                "nocite": False,
                                "occurrence_id": occurrence,
                                "sentence_id": identity,
                                "location_id": location,
                                "marker_start": marker_start,
                                "marker_end": marker_start
                                + len(
                                    "⟨cite:" + ",".join(marker["keys"]) + "⟩"
                                ),
                                "source_start": start,
                                "source_end": end,
                                "source_command": raw[start:end],
                                "source_byte_start": None
                                if number
                                else len(raw[:start].encode("utf-8")),
                                "source_byte_end": None
                                if number
                                else len(raw[:end].encode("utf-8")),
                                "source_offset_unit": (
                                    "extracted-page-unicode-codepoint"
                                    if number
                                    else "unicode-codepoint"
                                ),
                            }
                        )
                sentences.append(sentence)
        if kind == "pdf":
            diagnostics.append(
                {
                    "code": "pdf-extraction-uncertain",
                    "message": (
                        "PDF layout and citation coverage require manual review"
                    ),
                }
            )
        if mappings:
            diagnostics.append(
                {
                    "code": "manual-input-binding",
                    "message": (
                        "Explicit review mappings do not certify "
                        "citation identity or complete scope"
                    ),
                }
            )
        keys = sorted({cite["key"] for cite in cites})
        by_key = {
            key: [
                index for index, cite in enumerate(cites) if cite["key"] == key
            ]
            for key in keys
        }
        digests = {
            path: snapshot["raw_sha256"],
            _input_manifest_path(path): manifest_digest,
        }
        if any(
            _engine_persistence._audit_file_digest(source) != digest  # noqa: SLF001 - package internal
            for source, digest in digests.items()
        ):
            raise ValueError(
                "manuscript or input mappings changed during extraction"
            )
        return {
            "complete": True,
            "main": path,
            "files": [path],
            "documentclass": None,
            "bib_files": [],
            "input_format": kind,
            "scope_complete": not diagnostics,
            "review_only": kind == "pdf"
            or bool(mappings)
            or bool(inline_bibliography),
            "diagnostics": diagnostics,
            "inline_bibliography": inline_bibliography,
            "bibliography_section": bibliography_section,
            "bibliography_candidates": bibliography_candidates,
            "pdf_links": pdf_links,
            "pdf_links_by_page": pdf_links_by_page,
            "n_instances": len(cites),
            "n_keys": len(keys),
            "keys": keys,
            "cites": cites,
            "by_key": by_key,
            "sentences": sentences,
            "source_digests": digests,
            "extraction_metadata": fingerprint,
            "source_texts": {path: "\n".join(views)} if kind == "pdf" else {},
        }
    except (OSError, ValueError, RuntimeError) as exc:
        return {
            "ok": False,
            "complete": False,
            "scope_complete": False,
            "error": str(exc),
        }
