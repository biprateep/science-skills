# %% [markdown]
# # Compare our frames with manim's
#
# Rasterizes the SVG frames written by frames.mjs in headless Chromium at
# 1920x1080 and diffs each against the PNG manim rendered for the same
# case (gen_frames.py). Reports, per case, the mean absolute difference
# and the share of pixels off by more than 64 levels, and writes a
# side-by-side strip (manim | ours | difference) for each.
#
# Usage:
#   uv run --with playwright --with numpy --with pillow \
#     compare_frames.py MANIM_DIR OURS_DIR OUT_DIR

# %%
import pathlib
import sys

import numpy as np
from PIL import Image
from playwright import sync_api

WIDTH, HEIGHT = 1920, 1080
FAR = 64


def installed_chromium() -> str | None:
    """Newest Chromium already in Playwright's cache, if any."""
    cache = pathlib.Path.home() / ".cache" / "ms-playwright"
    found = sorted(cache.glob("chromium-*/chrome-linux*/chrome"))
    return str(found[-1]) if found else None


# %%
def rasterize(svg_dir: pathlib.Path) -> dict[str, np.ndarray]:
    """Screenshots every SVG in a directory.

    Args:
      svg_dir: Directory of NAME.svg files.

    Returns:
      Map from NAME to an RGB array of shape (HEIGHT, WIDTH, 3).
    """
    images = {}
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error:
            browser = p.chromium.launch(executable_path=installed_chromium())
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        for svg in sorted(svg_dir.glob("*.svg")):
            body = svg.read_text()
            page.set_content(
                f'<body style="margin:0;background:#000">{body}</body>'
            )
            png = svg.with_suffix(".png")
            page.screenshot(path=str(png))
            with Image.open(png) as image:
                images[svg.stem] = np.asarray(image.convert("RGB"))
        browser.close()
    return images


def compare(manim: np.ndarray, ours: np.ndarray) -> tuple[float, float]:
    """Returns (mean absolute difference, share of far-off pixels)."""
    diff = np.abs(manim.astype(int) - ours.astype(int)).max(axis=2)
    return float(diff.mean()), float((diff > FAR).mean())


def main() -> None:
    manim_dir, ours_dir, out_dir = map(pathlib.Path, sys.argv[1:4])
    out_dir.mkdir(parents=True, exist_ok=True)
    ours = rasterize(ours_dir)
    print(f"{'case':16s} {'mean |d|':>9s} {'far px %':>9s}")
    for name, mine in ours.items():
        with Image.open(manim_dir / f"{name}.png") as image:
            theirs = np.asarray(image.convert("RGB"))
        mean, far = compare(theirs, mine)
        print(f"{name:16s} {mean:9.3f} {100 * far:9.3f}")
        diff = np.abs(theirs.astype(int) - mine.astype(int)).astype(np.uint8)
        strip = np.concatenate([theirs, mine, diff], axis=1)
        Image.fromarray(strip).resize((WIDTH, HEIGHT // 3)).save(
            out_dir / f"{name}.png"
        )


if __name__ == "__main__":
    main()
