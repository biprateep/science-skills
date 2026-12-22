"""Multimodal figure/table visual extraction and PDF rendering pipeline.

Renders PDF pages and cropped figure/table regions via ``pypdfium2`` +
``Pillow`` (with ``pdftoppm`` fallback), extracts LaTeX/Markdown/PDF figure and
table captions plus text cross-references, runs deterministic layout checks,
and writes ``visual_manifest.json``. Degrades cleanly with structured reasons
when optional PDF libraries are unavailable or input is non-PDF.
"""

from __future__ import annotations

import importlib
import pathlib
import re
import shutil
import subprocess
from typing import Any

from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import ingest
from deep_review_engine import models
from deep_review_engine import persistence


def _optional_import(module_name: str) -> Any:
    """Imports an optional dependency module, returning None if absent."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


pypdfium2: Any = _optional_import("pypdfium2")
_pil_image_mod: Any = _optional_import("PIL.Image")
PilImage: Any = _pil_image_mod

_TEX_ENV_RE = re.compile(
    r"\\begin\{(figure|table)\*?\}(.*?)\\end\{\1\*?\}",
    re.DOTALL,
)
_TEX_CAPTION_RE = re.compile(
    r"\\caption(?:\[[^\]]*\])?\s*\{(.+?)\}",
    re.DOTALL,
)
_TEX_LABEL_RE = re.compile(r"\\label\s*\{([^}]+)\}")
_TEX_INCLUDEGRAPHICS_RE = re.compile(
    r"\\includegraphics(?:\[[^\]]*\])?\s*\{([^}]+)\}",
)

_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_CAPTION_LINE_RE = re.compile(
    r"^\s*(?:\*{0,2})(Figure|Fig\.?|Table|Tab\.?)\s+([A-Z]?\d+[a-z]?)"
    r"\s*[:.\-\u2014]\s*(.+)$",
    re.IGNORECASE,
)


def _normalize_ref_key(kind: str, raw_label: str) -> str:
    """Normalizes figure/table identifiers for cross-reference matching."""
    cleaned = raw_label.strip().lower()
    cleaned = re.sub(r"^(?:figure|fig\.?|table|tab\.?)\s*", "", cleaned)
    cleaned = re.sub(r"^(?:fig:|tab:)", "", cleaned)
    return f"{kind}:{cleaned}"


def _find_referencing_coords(
    doc_map: models.DocumentMap | None,
    kind: str,
    label: str,
    latex_label: str | None = None,
    *,
    definition_line: int | None = None,
) -> list[str]:
    """Finds body-text paragraph coordinates referencing a figure or table."""
    if doc_map is None:
        return []
    target_key = _normalize_ref_key(kind, label)
    alt_key = _normalize_ref_key(kind, latex_label) if latex_label else None
    coords: list[str] = []
    for sec in doc_map.sections:
        for para in sec.paragraphs:
            if (
                definition_line is not None
                and para.start_line <= definition_line <= para.end_line
            ):
                continue
            stripped = para.text.strip()
            if _MD_IMAGE_RE.fullmatch(stripped) or _CAPTION_LINE_RE.match(
                stripped
            ):
                continue
            refs = para.figure_refs if kind == "figure" else para.table_refs
            for ref in refs:
                ref_key = _normalize_ref_key(kind, ref)
                if ref_key == target_key or (alt_key and ref_key == alt_key):
                    if para.coord_id not in coords:
                        coords.append(para.coord_id)
                    break
                if latex_label and latex_label in ref:
                    if para.coord_id not in coords:
                        coords.append(para.coord_id)
                    break
    return coords


def _gray_pixels(gray_img: Any) -> list[int]:
    """Returns flattened grayscale pixel values without Pillow 14 warnings."""
    if hasattr(gray_img, "get_flattened_data"):
        return list(gray_img.get_flattened_data())
    return list(gray_img.getdata())


def _inspect_image_layout(
    image_path: pathlib.Path,
    *,
    is_full_page: bool = False,
) -> tuple[int | None, int | None, list[str]]:
    """Inspects an image for resolution and deterministic layout defects."""
    if PilImage is None or not image_path.is_file():
        return None, None, []

    warnings: list[str] = []
    try:
        with PilImage.open(image_path) as img:
            width, height = img.size
            if width < 200 or height < 200:
                warnings.append(
                    f"Low-resolution image ({width}x{height}px); labels may "
                    "be illegible."
                )

            gray = img.convert("L")
            pixels = _gray_pixels(gray)
            total = max(1, len(pixels))
            dark_pixels = sum(1 for val in pixels if val < 240)
            ink_ratio = dark_pixels / total

            if is_full_page and ink_ratio < 0.004:
                warnings.append(
                    f"Near-blank or orphan spillover page detected "
                    f"(ink_ratio={ink_ratio:.4f})."
                )

            if is_full_page and width >= 100 and height >= 100:
                border = max(2, int(min(width, height) * 0.01))
                border_dark = 0
                border_total = 0
                for y in range(height):
                    if y < border or y >= height - border:
                        row = pixels[y * width : (y + 1) * width]
                        border_dark += sum(1 for val in row if val < 220)
                        border_total += width
                    else:
                        left = pixels[y * width : y * width + border]
                        right = pixels[
                            (y + 1) * width - border : (y + 1) * width
                        ]
                        border_dark += sum(
                            1 for val in left + right if val < 220
                        )
                        border_total += 2 * border
                if border_total > 0 and (border_dark / border_total) > 0.18:
                    warnings.append(
                        "Potential clipped margin: dense ink detected within "
                        "outer 1% page border."
                    )
            return width, height, warnings
    except OSError as exc:
        warnings.append(f"Image inspection failed: {exc}")
        return None, None, warnings


def _crop_figure_regions_from_page(
    page_img_path: pathlib.Path,
    output_dir: pathlib.Path,
    page_no: int,
    *,
    dpi: int,
    max_crops: int = 2,
) -> list[models.VisualAsset]:
    """Detects high-density non-white horizontal bands as figure/table crops."""
    if PilImage is None or not page_img_path.is_file():
        return []
    crops: list[models.VisualAsset] = []
    try:
        with PilImage.open(page_img_path) as img:
            width, height = img.size
            if width < 200 or height < 200:
                return []
            gray = img.convert("L")
            pixels = _gray_pixels(gray)
            row_ink: list[float] = []
            for y in range(height):
                row = pixels[y * width : (y + 1) * width]
                row_ink.append(sum(1 for val in row if val < 235) / width)

            # Identify contiguous visual bands (ink > 0.04) tall enough to be
            # a figure or table (>= 15% of page height).
            min_band_h = max(60, int(height * 0.15))
            bands: list[tuple[int, int]] = []
            in_band = False
            band_start = 0
            gap = 0
            for y, density in enumerate(row_ink):
                if density >= 0.03:
                    if not in_band:
                        in_band = True
                        band_start = y
                    gap = 0
                elif in_band:
                    gap += 1
                    if gap >= max(10, int(height * 0.02)):
                        band_end = y - gap
                        if band_end - band_start >= min_band_h:
                            bands.append((band_start, band_end))
                        in_band = False
                        gap = 0
            if in_band and (height - band_start) >= min_band_h:
                bands.append((band_start, height - 1))

            # Only emit crops when multiple bands exist or band is a distinct
            # subregion (< 80% of full page height).
            for crop_idx, (y0, y1) in enumerate(bands, start=1):
                if len(crops) >= max_crops:
                    break
                if (y1 - y0) > int(height * 0.82):
                    continue
                pad = max(8, int(height * 0.015))
                top = max(0, y0 - pad)
                bottom = min(height, y1 + pad)
                cropped = img.crop((0, top, width, bottom))
                crop_path = output_dir / f"region_p{page_no}_{crop_idx}.png"
                cropped.save(crop_path, format="PNG")
                cw, ch = cropped.size
                crops.append(
                    models.VisualAsset(
                        asset_id=f"REG-P{page_no}-{crop_idx}",
                        kind="figure",
                        label=f"Page {page_no} Region {crop_idx}",
                        page=page_no,
                        image_path=str(crop_path),
                        width_px=cw,
                        height_px=ch,
                        dpi=dpi,
                        bbox_norm=[
                            0.0,
                            round(top / height, 4),
                            1.0,
                            round(bottom / height, 4),
                        ],
                        caption="",
                    )
                )
    except OSError:
        return []
    return crops


def _render_pdf_pages_pypdfium2(
    pdf_path: pathlib.Path,
    visuals_dir: pathlib.Path,
    *,
    pages: list[int] | None,
    dpi: int,
    max_images: int,
) -> tuple[list[tuple[int, pathlib.Path]], str | None]:
    """Renders PDF pages to PNGs via pypdfium2 + Pillow."""
    if pypdfium2 is None or PilImage is None:
        return [], "pypdfium2 or Pillow not installed"
    rendered: list[tuple[int, pathlib.Path]] = []
    try:
        doc = pypdfium2.PdfDocument(str(pdf_path))
        try:
            total = len(doc)
            target_pages = (
                [p for p in pages if 1 <= p <= total]
                if pages
                else list(range(1, total + 1))
            )
            scale = max(0.5, dpi / 72.0)
            for page_no in target_pages[:max_images]:
                page = doc[page_no - 1]
                try:
                    bitmap = page.render(scale=scale)
                    pil_img = bitmap.to_pil()
                    max_side = config.DEFAULT_VISUAL_MAX_SIDE_PX
                    if max(pil_img.size) > max_side:
                        pil_img.thumbnail((max_side, max_side))
                    out_path = visuals_dir / f"page_{page_no:03d}.png"
                    pil_img.save(out_path, format="PNG")
                    rendered.append((page_no, out_path))
                finally:
                    page.close()
        finally:
            doc.close()
    except Exception as exc:  # noqa: BLE001
        return rendered, f"pypdfium2 render error: {exc}"
    return rendered, None


def _render_pdf_pages_pdftoppm(
    pdf_path: pathlib.Path,
    visuals_dir: pathlib.Path,
    *,
    pages: list[int] | None,
    dpi: int,
    max_images: int,
) -> tuple[list[tuple[int, pathlib.Path]], str | None]:
    """Fallback PDF page renderer using system ``pdftoppm`` if present."""
    pdftoppm_bin = shutil.which("pdftoppm")
    if not pdftoppm_bin:
        return [], "pdftoppm not found on PATH"

    rendered: list[tuple[int, pathlib.Path]] = []
    target_pages = (
        pages[:max_images] if pages else list(range(1, max_images + 1))
    )
    for page_no in target_pages:
        prefix = visuals_dir / f"pdftoppm_p{page_no:03d}"
        proc = subprocess.run(
            [
                pdftoppm_bin,
                "-png",
                "-r",
                str(dpi),
                "-f",
                str(page_no),
                "-l",
                str(page_no),
                str(pdf_path),
                str(prefix),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if proc.returncode != 0:
            break
        matches = sorted(visuals_dir.glob(f"pdftoppm_p{page_no:03d}*.png"))
        if not matches:
            break
        dest = visuals_dir / f"page_{page_no:03d}.png"
        matches[0].replace(dest)
        if PilImage is not None:
            try:
                with PilImage.open(dest) as img:
                    max_side = config.DEFAULT_VISUAL_MAX_SIDE_PX
                    if max(img.size) > max_side:
                        img.thumbnail((max_side, max_side))
                        img.save(dest, format="PNG")
            except OSError:
                pass
        rendered.append((page_no, dest))
    if not rendered:
        return [], "pdftoppm rendered zero pages"
    return rendered, None


def _resolve_local_graphic(
    doc_dir: pathlib.Path,
    raw_ref: str,
) -> pathlib.Path | None:
    """Resolves a relative graphic path from LaTeX or Markdown."""
    cleaned = raw_ref.strip()
    if not cleaned or cleaned.startswith(("http://", "https://")):
        return None
    candidate = (doc_dir / cleaned).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if not candidate.suffix:
        for ext in (".png", ".jpg", ".jpeg", ".webp", ".pdf"):
            alt = candidate.with_suffix(ext)
            if alt.is_file():
                return alt.resolve()
    return None


def _extract_tex_assets(
    doc_path: pathlib.Path,
    text: str,
    doc_map: models.DocumentMap | None,
) -> list[models.VisualAsset]:
    """Extracts figure and table environments from LaTeX text."""
    assets: list[models.VisualAsset] = []
    fig_counter = 0
    tab_counter = 0
    for match in _TEX_ENV_RE.finditer(text):
        env_kind = match.group(1).lower()
        body = match.group(2)
        start_line = text[: match.start()].count("\n") + 1
        end_line = text[: match.end()].count("\n") + 1
        cap_match = _TEX_CAPTION_RE.search(body)
        caption = (
            re.sub(r"\s+", " ", cap_match.group(1)).strip() if cap_match else ""
        )
        lab_match = _TEX_LABEL_RE.search(body)
        latex_label = lab_match.group(1).strip() if lab_match else None
        gfx_match = _TEX_INCLUDEGRAPHICS_RE.search(body)

        if env_kind == "figure":
            fig_counter += 1
            label = f"Figure {fig_counter}"
            asset_id = f"FIG-{fig_counter:02d}"
            kind: Any = "figure"
        else:
            tab_counter += 1
            label = f"Table {tab_counter}"
            asset_id = f"TAB-{tab_counter:02d}"
            kind = "table"

        img_path: pathlib.Path | None = None
        width_px: int | None = None
        height_px: int | None = None
        layout_warnings: list[str] = []
        if gfx_match:
            img_path = _resolve_local_graphic(
                doc_path.parent,
                gfx_match.group(1),
            )
            if img_path is not None and img_path.suffix.lower() != ".pdf":
                width_px, height_px, layout_warnings = _inspect_image_layout(
                    img_path,
                    is_full_page=False,
                )

        refs = _find_referencing_coords(
            doc_map,
            kind,
            label,
            latex_label=latex_label,
            definition_line=start_line,
        )
        assets.append(
            models.VisualAsset(
                asset_id=asset_id,
                kind=kind,
                label=latex_label or label,
                image_path=str(img_path) if img_path else None,
                width_px=width_px,
                height_px=height_px,
                caption=caption,
                referencing_coords=refs,
                source_file=str(doc_path),
                start_line=start_line,
                end_line=end_line,
                layout_warnings=layout_warnings,
            )
        )
    return assets


def _extract_markdown_or_text_assets(
    doc_path: pathlib.Path,
    text: str,
    doc_map: models.DocumentMap | None,
) -> list[models.VisualAsset]:
    """Extracts Markdown images and Figure/Table captions from text."""
    assets: list[models.VisualAsset] = []
    seen_labels: set[str] = set()
    fig_counter = 0
    tab_counter = 0

    lines = text.splitlines()
    for line_no, line in enumerate(lines, start=1):
        for img_match in _MD_IMAGE_RE.finditer(line):
            alt_text = img_match.group(1).strip()
            raw_target = img_match.group(2).strip()
            fig_counter += 1
            label = f"Figure {fig_counter}"
            caption_match = _CAPTION_LINE_RE.match(alt_text)
            if caption_match:
                label = f"Figure {caption_match.group(2)}"
            seen_labels.add(_normalize_ref_key("figure", label))

            resolved_img = _resolve_local_graphic(doc_path.parent, raw_target)
            width_px: int | None = None
            height_px: int | None = None
            layout_warnings: list[str] = []
            if resolved_img is not None:
                width_px, height_px, layout_warnings = _inspect_image_layout(
                    resolved_img,
                    is_full_page=False,
                )

            refs = _find_referencing_coords(
                doc_map,
                "figure",
                label,
                definition_line=line_no,
            )
            assets.append(
                models.VisualAsset(
                    asset_id=f"FIG-{fig_counter:02d}",
                    kind="figure",
                    label=label,
                    image_path=str(resolved_img) if resolved_img else None,
                    width_px=width_px,
                    height_px=height_px,
                    caption=alt_text,
                    referencing_coords=refs,
                    source_file=str(doc_path),
                    start_line=line_no,
                    end_line=line_no,
                    layout_warnings=layout_warnings,
                )
            )

        cap_match = _CAPTION_LINE_RE.match(line)
        if cap_match:
            raw_kind = cap_match.group(1).lower()
            num = cap_match.group(2)
            caption = cap_match.group(3).strip()
            is_fig = raw_kind.startswith("fig")
            kind: Any = "figure" if is_fig else "table"
            label = f"{'Figure' if is_fig else 'Table'} {num}"
            norm_key = _normalize_ref_key(kind, label)
            if norm_key in seen_labels:
                # Attach full caption text to existing image asset if empty.
                for existing in assets:
                    if (
                        existing.kind == kind
                        and _normalize_ref_key(kind, existing.label) == norm_key
                        and len(caption) > len(existing.caption)
                    ):
                        existing.caption = caption
                continue
            seen_labels.add(norm_key)
            if is_fig:
                fig_counter += 1
                asset_id = f"FIG-{fig_counter:02d}"
            else:
                tab_counter += 1
                asset_id = f"TAB-{tab_counter:02d}"
            refs = _find_referencing_coords(
                doc_map,
                kind,
                label,
                definition_line=line_no,
            )
            assets.append(
                models.VisualAsset(
                    asset_id=asset_id,
                    kind=kind,
                    label=label,
                    caption=caption,
                    referencing_coords=refs,
                    source_file=str(doc_path),
                    start_line=line_no,
                    end_line=line_no,
                )
            )

    return assets


def _compute_cross_ref_gaps(
    assets: list[models.VisualAsset],
    doc_map: models.DocumentMap | None,
) -> list[str]:
    """Detects unreferenced figures/tables and dangling text references."""
    gaps: list[str] = []
    defined_figs: set[str] = set()
    defined_tabs: set[str] = set()

    for asset in assets:
        if asset.kind == "figure":
            defined_figs.add(_normalize_ref_key("figure", asset.label))
            if not asset.referencing_coords and not asset.asset_id.startswith(
                "REG-"
            ):
                gaps.append(
                    f"Unreferenced figure: {asset.label} ({asset.asset_id}) "
                    "is never cited in manuscript body text."
                )
        elif asset.kind == "table":
            defined_tabs.add(_normalize_ref_key("table", asset.label))
            if not asset.referencing_coords:
                gaps.append(
                    f"Unreferenced table: {asset.label} ({asset.asset_id}) "
                    "is never cited in manuscript body text."
                )

    if doc_map is None:
        return gaps

    referenced_figs: set[str] = set()
    referenced_tabs: set[str] = set()
    for sec in doc_map.sections:
        for para in sec.paragraphs:
            for ref in para.figure_refs:
                referenced_figs.add(_normalize_ref_key("figure", ref))
            for ref in para.table_refs:
                referenced_tabs.add(_normalize_ref_key("table", ref))

    for ref_key in sorted(referenced_figs - defined_figs):
        gaps.append(
            f"Dangling figure reference in text ({ref_key}) with no matching "
            "extracted figure caption."
        )
    for ref_key in sorted(referenced_tabs - defined_tabs):
        gaps.append(
            f"Dangling table reference in text ({ref_key}) with no matching "
            "extracted table caption."
        )
    return gaps


def extract_and_render_visuals(
    doc_path: pathlib.Path | str,
    run_dir: pathlib.Path | str,
    *,
    doc_map: models.DocumentMap | None = None,
    pages: list[int] | None = None,
    dpi: int = config.DEFAULT_DPI,
    max_images: int = config.DEFAULT_MAX_VISUAL_IMAGES,
) -> models.VisualManifest:
    """Extracts captions/cross-refs and renders PDF pages & visual regions.

    Args:
        doc_path: Path to the manuscript (``.pdf``, ``.tex``, ``.md``,
            ``.txt``).
        run_dir: Run directory where ``visuals/`` PNGs and
            ``visual_manifest.json`` are written.
        doc_map: Optional pre-ingested ``DocumentMap`` for cross-referencing.
        pages: Optional 1-indexed PDF page numbers to render.
        dpi: Render DPI for PDF pages (default 160).
        max_images: Maximum number of page images to render.

    Returns:
        Populated ``VisualManifest`` written to ``visual_manifest.json``.

    Raises:
        VisualRenderError: If ``doc_path`` does not exist.
    """
    path = pathlib.Path(doc_path).expanduser().resolve()
    if not path.is_file():
        raise exceptions.VisualRenderError(
            f"Manuscript file not found for visual extraction: {path}",
            details={"doc_path": str(path)},
        )

    persistence.ensure_run_dir(run_dir)
    visuals_dir = persistence.ensure_run_subdir(run_dir, "visuals")

    if doc_map is None:
        try:
            doc_map = ingest.ingest_document(path)
        except exceptions.IngestError:
            doc_map = None

    suffix = path.suffix.lower()
    source_format = suffix.lstrip(".") or "txt"
    assets: list[models.VisualAsset] = []
    layout_warnings: list[str] = []
    rendered_available = False
    degraded_reason: str | None = None
    renderer = "none"
    total_pages_rendered = 0

    if suffix == ".pdf":
        rendered_pages, err = _render_pdf_pages_pypdfium2(
            path,
            visuals_dir,
            pages=pages,
            dpi=dpi,
            max_images=max(1, max_images),
        )
        if rendered_pages:
            renderer = "pypdfium2+pillow"
            rendered_available = True
        else:
            ppm_pages, ppm_err = _render_pdf_pages_pdftoppm(
                path,
                visuals_dir,
                pages=pages,
                dpi=dpi,
                max_images=max(1, max_images),
            )
            if ppm_pages:
                rendered_pages = ppm_pages
                renderer = "pdftoppm"
                rendered_available = True
            else:
                degraded_reason = (
                    f"PDF visual rendering unavailable ({err}; {ppm_err}). "
                    "Extracted captions and cross-references only."
                )

        total_pages_rendered = len(rendered_pages)
        for page_no, png_path in rendered_pages:
            width_px, height_px, page_warns = _inspect_image_layout(
                png_path,
                is_full_page=True,
            )
            layout_warnings.extend(f"Page {page_no}: {w}" for w in page_warns)
            assets.append(
                models.VisualAsset(
                    asset_id=f"PAGE-{page_no:03d}",
                    kind="page",
                    label=f"Page {page_no}",
                    page=page_no,
                    image_path=str(png_path),
                    width_px=width_px,
                    height_px=height_px,
                    dpi=dpi,
                    bbox_norm=[0.0, 0.0, 1.0, 1.0],
                    layout_warnings=page_warns,
                )
            )
            assets.extend(
                _crop_figure_regions_from_page(
                    png_path,
                    visuals_dir,
                    page_no,
                    dpi=dpi,
                )
            )

        if doc_map is not None:
            assets.extend(
                _extract_markdown_or_text_assets(
                    path,
                    doc_map.normalized_text,
                    doc_map,
                )
            )
    elif suffix == ".tex":
        raw_text = (
            doc_map.normalized_text
            if doc_map is not None
            else path.read_text(encoding="utf-8", errors="replace")
        )
        assets = _extract_tex_assets(path, raw_text, doc_map)
        has_local_imgs = any(a.image_path for a in assets)
        if has_local_imgs:
            renderer = "pillow_local_assets"
            rendered_available = True
        else:
            renderer = "tex_caption_parser"
            degraded_reason = (
                "Non-PDF LaTeX input without local raster graphics; "
                "extracted figure/table captions and cross-references."
            )
    else:
        raw_text = (
            doc_map.normalized_text
            if doc_map is not None
            else path.read_text(encoding="utf-8", errors="replace")
        )
        assets = _extract_markdown_or_text_assets(path, raw_text, doc_map)
        has_local_imgs = any(a.image_path for a in assets)
        if has_local_imgs:
            renderer = "pillow_local_assets"
            rendered_available = True
        else:
            renderer = "text_caption_parser"
            degraded_reason = (
                f"Non-PDF ({source_format}) input without local images; "
                "extracted captions and cross-references only."
            )

    for asset in assets:
        if asset.kind != "page" and asset.layout_warnings:
            layout_warnings.extend(
                f"{asset.label}: {w}" for w in asset.layout_warnings
            )

    cross_ref_gaps = _compute_cross_ref_gaps(assets, doc_map)

    manifest = models.VisualManifest(
        doc_path=str(path),
        source_format=source_format,
        renderer=renderer,
        rendered_available=rendered_available,
        degraded_reason=degraded_reason,
        total_pages_rendered=total_pages_rendered,
        assets=assets,
        layout_warnings=layout_warnings,
        cross_ref_gaps=cross_ref_gaps,
    )

    persistence.atomic_write_json(
        persistence.run_file_path(run_dir, "visual_manifest"),
        manifest,
    )
    return manifest
