"""Tests for multimodal visual pipeline and companion-code seam auditor."""

from __future__ import annotations

import pathlib
import sys

import pytest

_MCP_DIR = pathlib.Path(__file__).resolve().parents[1] / "mcp"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

from deep_review_engine import code_audit  # noqa: E402
from deep_review_engine import exceptions  # noqa: E402
from deep_review_engine import ingest  # noqa: E402
from deep_review_engine import persistence  # noqa: E402
from deep_review_engine import visuals  # noqa: E402


def _make_png(
    path: pathlib.Path,
    size: tuple[int, int] = (400, 300),
    *,
    draw_band: bool = False,
) -> None:
    pil_image = pytest.importorskip("PIL.Image")
    img = pil_image.new("RGB", size, color=(255, 255, 255))
    if draw_band:
        px = img.load()
        for y in range(60, 180):
            for x in range(40, size[0] - 40):
                px[x, y] = (20, 40, 120)
    img.save(path, format="PNG")


def test_visuals_markdown_local_images_and_cross_ref_gaps(tmp_path):
    fig1 = tmp_path / "fig_1.png"
    _make_png(fig1, size=(640, 480), draw_band=True)
    tiny_fig = tmp_path / "fig_tiny.png"
    _make_png(tiny_fig, size=(120, 100), draw_band=False)

    md = tmp_path / "paper.md"
    md.write_text(
        "# Visual Consistency Test\n\n"
        "## 1 Results\n"
        "As shown in Figure 1, accuracy increases monotonically. "
        "We also mention Figure 3 which does not exist.\n\n"
        "![Figure 1: Accuracy vs epoch.](fig_1.png)\n\n"
        "![Figure 2: Tiny unreferenced plot.](fig_tiny.png)\n\n"
        "Table 1: Summary metrics across runs.\n",
        encoding="utf-8",
    )

    run_dir = tmp_path / "vis_run"
    doc_map = ingest.ingest_document(md)
    manifest = visuals.extract_and_render_visuals(
        md,
        run_dir,
        doc_map=doc_map,
    )

    assert manifest.rendered_available is True
    assert manifest.renderer == "pillow_local_assets"
    fig_assets = [a for a in manifest.assets if a.kind == "figure"]
    tab_assets = [a for a in manifest.assets if a.kind == "table"]
    assert len(fig_assets) == 2
    assert len(tab_assets) == 1
    assert fig_assets[0].width_px == 640
    assert fig_assets[0].referencing_coords
    assert any("Low-resolution" in w for w in manifest.layout_warnings)
    assert any("Unreferenced figure" in g for g in manifest.cross_ref_gaps)
    assert any(
        "Dangling figure reference" in g for g in manifest.cross_ref_gaps
    )
    assert persistence.run_file_path(run_dir, "visual_manifest").is_file()


def test_visuals_tex_extraction_and_pdf_degradation(tmp_path, monkeypatch):
    tex = tmp_path / "paper.tex"
    tex.write_text(
        "\\section{Experiments}\n"
        "See Fig. 1 and \\ref{tab:res} for details.\n"
        "\\begin{figure}\n"
        "\\caption{Loss curves across learning rates.}\n"
        "\\label{fig:loss}\n"
        "\\end{figure}\n"
        "\\begin{table}\n"
        "\\caption{Benchmark comparison.}\n"
        "\\label{tab:res}\n"
        "\\end{table}\n",
        encoding="utf-8",
    )
    run_dir = tmp_path / "tex_vis"
    manifest = visuals.extract_and_render_visuals(tex, run_dir)
    assert manifest.rendered_available is False
    assert manifest.degraded_reason is not None
    assert len(manifest.assets) == 2

    # Synthetic PDF with mocked unavailable pypdfium2 + pdftoppm degrades
    # cleanly instead of crashing.
    fake_pdf = tmp_path / "dummy.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setattr(visuals, "pypdfium2", None)
    monkeypatch.setattr(visuals.shutil, "which", lambda _name: None)
    pdf_manifest = visuals.extract_and_render_visuals(
        fake_pdf,
        tmp_path / "pdf_degraded",
        doc_map=None,
    )
    assert pdf_manifest.rendered_available is False
    assert "unavailable" in (pdf_manifest.degraded_reason or "")


def test_visuals_pdf_mocked_pypdfium2_rendering_and_crop(
    tmp_path,
    monkeypatch,
):
    pil_image = pytest.importorskip("PIL.Image")

    class _FakeBitmap:
        def __init__(self, img):
            self._img = img

        def to_pil(self):
            return self._img.copy()

    class _FakePage:
        def __init__(self, img):
            self._img = img

        def render(self, scale=1.0):
            del scale
            return _FakeBitmap(self._img)

        def close(self):
            return None

    class _FakeDoc:
        def __init__(self, _path):
            blank = pil_image.new("RGB", (400, 500), color=(255, 255, 255))
            banded = pil_image.new("RGB", (400, 500), color=(255, 255, 255))
            px = banded.load()
            for y in range(100, 260):
                for x in range(40, 360):
                    px[x, y] = (10, 10, 10)
            self._pages = [banded, blank]

        def __len__(self):
            return len(self._pages)

        def __getitem__(self, idx):
            return _FakePage(self._pages[idx])

        def close(self):
            return None

    class _FakePypdfium2:
        PdfDocument = _FakeDoc

    fake_pdf = tmp_path / "rendered.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setattr(visuals, "pypdfium2", _FakePypdfium2)

    run_dir = tmp_path / "pdf_rendered"
    manifest = visuals.extract_and_render_visuals(
        fake_pdf,
        run_dir,
        doc_map=None,
    )
    assert manifest.rendered_available is True
    assert manifest.renderer == "pypdfium2+pillow"
    assert manifest.total_pages_rendered == 2
    page_assets = [a for a in manifest.assets if a.kind == "page"]
    region_assets = [
        a for a in manifest.assets if a.asset_id.startswith("REG-")
    ]
    assert len(page_assets) == 2
    assert len(region_assets) >= 1
    assert any("Near-blank" in w for w in manifest.layout_warnings)


def test_code_audit_ast_seams_leakage_and_manuscript_alignment(tmp_path):
    repo = tmp_path / "companion_repo"
    repo.mkdir()

    (repo / "model.py").write_text(
        "from sklearn.preprocessing import StandardScaler\n"
        "from sklearn.model_selection import train_test_split\n\n"
        "LEARNING_RATE = 0.01\n"
        "BATCH_SIZE = 32\n\n"
        "def ridge_loss(theta, lam=0.1):\n"
        "    return lam * sum(w ** 2 for w in theta)\n\n"
        "def prepare_data(X, y):\n"
        "    scaler = StandardScaler()\n"
        "    X_scaled = scaler.fit_transform(X)\n"
        "    return train_test_split(X_scaled, y, test_size=0.2)\n",
        encoding="utf-8",
    )
    (repo / "kernel.cpp").write_text(
        "const double STEP_SIZE = 0.001;\n"
        "double compute_norm(double x) { return x * x; }\n",
        encoding="utf-8",
    )

    ms = tmp_path / "paper.md"
    ms.write_text(
        "# Ridge Regression Study\n\n"
        "## 2 Method\n"
        "We minimize the L2 penalty $\\lambda / 2 \\|\\theta\\|_2^2$ with "
        "learning rate = 0.001 and batch size = 64. "
        "Standard scaling is fitted on training set only.\n",
        encoding="utf-8",
    )
    doc_map = ingest.ingest_document(ms)
    run_dir = tmp_path / "code_run"

    manifest = code_audit.audit_code_seams(
        repo,
        run_dir=run_dir,
        doc_map=doc_map,
    )

    assert "python" in manifest.languages
    assert "cpp" in manifest.languages
    assert len(manifest.scanned_files) == 2
    assert any(s.name == "compute_norm" for s in manifest.symbols)

    seam_cats = {s.category for s in manifest.seam_candidates}
    assert "hyperparameter_mismatch" in seam_cats
    assert "equation_mismatch" in seam_cats
    assert "data_leakage_risk" in seam_cats
    assert "seed_missing" in seam_cats

    leakage_seams = [
        s for s in manifest.seam_candidates if s.category == "data_leakage_risk"
    ]
    assert leakage_seams[0].severity == "CRITICAL"
    assert persistence.run_file_path(run_dir, "code_audit_manifest").is_file()


def test_code_audit_sympy_equivalence_dimensional_and_safety(monkeypatch):
    pytest.importorskip("sympy")

    ok = code_audit.check_symbolic_equivalence(
        "(x + y)**2",
        "x**2 + 2*x*y + y**2",
    )
    assert ok.status == "PASS"
    assert ok.simplified_diff == "0"

    factor = code_audit.check_symbolic_equivalence(
        "0.5 * lam * theta**2",
        "lam * theta**2",
    )
    assert factor.status == "MISMATCH"
    assert factor.kind == "sign_factor"
    assert "1/2" in factor.message

    sign = code_audit.check_symbolic_equivalence("-alpha * x", "alpha * x")
    assert sign.status == "MISMATCH"
    assert sign.kind == "sign_factor"
    assert "Sign flip" in sign.message

    # Must reject unsafe payloads safely (zero eval/exec).
    unsafe = code_audit.check_symbolic_equivalence(
        "__import__('os').system('echo unsafe')",
        "0",
    )
    assert unsafe.status == "ERROR"

    # Dimensional sanity checks.
    dims = {
        "d": {"L": 1},
        "v": {"L": 1, "T": -1},
        "a": {"L": 1, "T": -2},
        "t": {"T": 1},
    }
    dim_ok = code_audit.check_dimensional_sanity(
        "d",
        "v * t + 0.5 * a * t**2",
        dims,
    )
    assert dim_ok.status == "PASS"

    dim_bad = code_audit.check_dimensional_sanity("d", "v + t", dims)
    assert dim_bad.status == "MISMATCH"

    dim_exp_bad = code_audit.check_dimensional_sanity("d", "exp(t)", dims)
    assert dim_exp_bad.status == "MISMATCH"

    # Graceful SKIPPED degradation when SymPy is missing.
    monkeypatch.setattr(code_audit, "sympy", None)
    skipped = code_audit.check_symbolic_equivalence("x", "x")
    assert skipped.status == "SKIPPED"

    with pytest.raises(exceptions.CodeAuditError):
        code_audit.audit_code_seams("/nonexistent/repo/path/12345")
