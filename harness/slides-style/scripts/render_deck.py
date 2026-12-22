#!/usr/bin/env python3
"""Render every step of a web deck, export a PDF, and check the layout.

    uv run --with playwright --with pillow render_deck.py DECK_DIR OUT_DIR
        [--json] [--playback] [--no-mid] [--pdf-out PATH]

Serves DECK_DIR over HTTP on an ephemeral free port, opens it in headless
Chromium at 1920 x 1080, and for every slide and step settles the step's end
state, screenshots it (OUT_DIR/NN-K.png) and checks what the scene and HTML
show. Writes OUT_DIR/deck.pdf (or --pdf-out) with one page per step: the
handout, backup for a live talk, or primary PDF deliverable.

Checks:

  ERROR  console        an error in the page (a failed load, a thrown scene)
  ERROR  off-frame      a mobject outside the 14.2 x 8 frame at a step's end
  ERROR  mid-off-frame  a mobject flying outside the frame mid-animation
  ERROR  title-band     a mobject reaching into the title band (y > 2.5) on a
                        light-theme slide with an HTML title
  ERROR  title-wrap     an HTML slide title wrapping onto .title-dash
  WARN   tex-overlap    two formulas or texts overlapping at a step's end
  WARN   long-step      a step whose animations run over 12 s
  ERROR  playback       (--playback) a step playing under 30 frames/second

Exit status is 1 if any ERROR is reported.
"""

import argparse
from collections import abc
import contextlib
import functools
import http.server
import json
import pathlib
import socketserver
import sys
import threading
import typing

from PIL import Image
from playwright import sync_api

WIDTH, HEIGHT = 1920, 1080
TITLE_BAND = 2.5
LONG_STEP = 12.0
MIN_FPS = 30
SLACK = 0.02  # units: antialiasing and float noise at the frame edge


def installed_chromium() -> str | None:
    """Returns newest Chromium already in Playwright's cache, if any."""
    cache = pathlib.Path.home() / ".cache" / "ms-playwright"
    found = sorted(cache.glob("chromium-*/chrome-linux*/chrome"))
    return str(found[-1]) if found else None


@contextlib.contextmanager
def serve(directory: pathlib.Path) -> abc.Iterator[str]:
    """Serves a directory on a free local port; yields the base URL."""

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            del args

    handler = functools.partial(Quiet, directory=str(directory))
    with socketserver.TCPServer(("127.0.0.1", 0), handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_address[1]}/"
        finally:
            httpd.shutdown()


def overlaps(first: list[float], second: list[float]) -> bool:
    """Returns whether two [x0, y0, x1, y1] boxes overlap by more than SLACK."""
    return (
        min(first[2], second[2]) - max(first[0], second[0]) > SLACK
        and min(first[3], second[3]) - max(first[1], second[1]) > SLACK
    )


def check_state(
    where: str,
    state: dict[str, typing.Any],
    theme: str,
    *,
    mid: bool = False,
) -> list[dict[str, typing.Any]]:
    """Returns layout findings for one settled or mid-animation step."""
    findings = []
    fx0, fy0, fx1, fy1 = state["frame"]
    rule = "mid-off-frame" if mid else "off-frame"
    for item in state["boxes"]:
        x0, y0, x1, y1 = item["box"]
        name = item["latex"] or item["kind"]
        if (
            x0 < fx0 - SLACK
            or y0 < fy0 - SLACK
            or x1 > fx1 + SLACK
            or y1 > fy1 + SLACK
        ):
            findings.append(
                {
                    "level": "ERROR",
                    "rule": rule,
                    "where": where,
                    "detail": f"{name} spans {item['box']}",
                }
            )
        if (
            not mid
            and theme == "light"
            and state["hasTitle"]
            and y1 > TITLE_BAND + SLACK
        ):
            findings.append(
                {
                    "level": "ERROR",
                    "rule": "title-band",
                    "where": where,
                    "detail": (
                        f"{name} reaches y = {y1:.2f} (title band "
                        f"starts at {TITLE_BAND})"
                    ),
                }
            )
    if mid:
        return findings
    texts = [b for b in state["boxes"] if b["latex"]]
    for i, a in enumerate(texts):
        for b in texts[i + 1 :]:
            if overlaps(a["box"], b["box"]):
                findings.append(
                    {
                        "level": "WARN",
                        "rule": "tex-overlap",
                        "where": where,
                        "detail": f"{a['latex']} overlaps {b['latex']}",
                    }
                )
    return findings


def check_title_wrap(
    page: sync_api.Page, where: str
) -> list[dict[str, typing.Any]]:
    """Checks whether the current slide's HTML title wraps or hits the dash."""
    info = page.evaluate(
        """() => {
          const slide = globalThis.motionDeck.Reveal.getCurrentSlide();
          const h2 = slide?.querySelector('.slide-title');
          if (!h2) return null;
          const dash = slide.querySelector('.title-dash');
          const hr = h2.getBoundingClientRect();
          const dr = dash ? dash.getBoundingClientRect() : null;
          const st = getComputedStyle(h2);
          const lh = parseFloat(st.lineHeight) || parseFloat(st.fontSize) * 1.1;
          return {
            text: h2.textContent.trim(),
            hBottom: hr.bottom,
            dTop: dr ? dr.top : null,
            lines: Math.round(hr.height / lh),
          };
        }"""
    )
    if not info:
        return []
    hits_dash = info["dTop"] is not None and info["hBottom"] > info["dTop"] - 2
    if hits_dash or info["lines"] > 1:
        dash_note = (
            f", bottom {info['hBottom']:.0f}px vs dash top {info['dTop']:.0f}px"
            if info["dTop"] is not None
            else ""
        )
        return [
            {
                "level": "ERROR",
                "rule": "title-wrap",
                "where": where,
                "detail": (
                    f"title '{info['text'][:40]}' wraps"
                    f" ({info['lines']} lines{dash_note})"
                ),
            }
        ]
    return []


def measure_playback(page: sync_api.Page) -> float | None:
    """Replays the current step live; returns distinct frames per second."""
    return page.evaluate(
        """async () => {
          const deck = globalThis.motionDeck;
          const slide = deck.Reveal.getCurrentSlide();
          const svg = slide.querySelector('svg.motion-stage');
          if (!svg) return null;
          let frames = 0, last = '', running = true;
          const t0 = performance.now();
          const tick = () => {
            const now = svg.innerHTML;
            if (now !== last) { frames += 1; last = now; }
            if (running) requestAnimationFrame(tick);
          };
          requestAnimationFrame(tick);
          const scene = await deck.replay();
          running = false;
          const seconds = (performance.now() - t0) / 1000;
          // A step with no animation has nothing to measure.
          return scene && scene.time > 0.2 ? frames / seconds : null;
        }"""
    )


def render(
    deck: pathlib.Path,
    out: pathlib.Path,
    playback: bool,
    *,
    check_mid: bool = True,
    quiet: bool = False,
) -> tuple[list[dict[str, typing.Any]], list[pathlib.Path]]:
    """Renders every step; returns (findings, PNG paths in order)."""
    findings, pngs, errors = [], [], []
    with serve(deck) as url, sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error:
            browser = p.chromium.launch(executable_path=installed_chromium())
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        page.on(
            "console",
            lambda m: errors.append(m.text) if m.type == "error" else None,
        )
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.wait_for_function(
            "globalThis.motionDeck !== undefined", timeout=60000
        )
        # Hide presenter chrome from PDF/PNG handout captures.
        page.add_style_tag(
            content=(
                ".motion-menu-btn, .motion-menu-drawer, "
                ".reveal .controls, .reveal .progress "
                "{ display: none !important; }"
            )
        )
        theme = page.evaluate("globalThis.motionDeck.theme")
        steps = page.evaluate("globalThis.motionDeck.steps()")
        for h, n in enumerate(steps):
            for k in range(n):
                page.evaluate(
                    f"globalThis.motionDeck.Reveal.slide({h}, 0, {k - 1})"
                )
                state = page.evaluate("globalThis.motionDeck.settle()")
                where = f"slide {h + 1} step {k}"
                if k == 0:
                    findings += check_title_wrap(page, f"slide {h + 1}")
                if state:
                    findings += check_state(where, state, theme)
                    if check_mid:
                        mids = page.evaluate(
                            "globalThis.motionDeck.sampleMid([0.25, 0.5, 0.75])"
                        )
                        for sample in mids or []:
                            frac = sample["fraction"]
                            findings += check_state(
                                f"{where} @{frac:.2f}",
                                sample["state"],
                                theme,
                                mid=True,
                            )
                        state = page.evaluate("globalThis.motionDeck.settle()")
                    if playback:
                        fps = measure_playback(page)
                        if fps is not None and not quiet:
                            print(
                                f"{where}: {fps:.0f} frames a second",
                                file=sys.stderr,
                            )
                        if fps is not None and fps < MIN_FPS:
                            findings.append(
                                {
                                    "level": "ERROR",
                                    "rule": "playback",
                                    "where": where,
                                    "detail": f"{fps:.0f} frames a second",
                                }
                            )
                        state = page.evaluate("globalThis.motionDeck.settle()")
                page.wait_for_timeout(50)
                png = out / f"{h + 1:02d}-{k}.png"
                page.screenshot(path=str(png))
                pngs.append(png)
            if steps[h] > 0:
                times = page.evaluate(
                    "globalThis.motionDeck.settle().then(s => s && s.time)"
                )
                if times and times / max(n, 1) > LONG_STEP:
                    findings.append(
                        {
                            "level": "WARN",
                            "rule": "long-step",
                            "where": f"slide {h + 1}",
                            "detail": f"{times:.1f} s over {n} steps",
                        }
                    )
        browser.close()
    findings += [
        {"level": "ERROR", "rule": "console", "where": "page", "detail": e}
        for e in errors
    ]
    return findings, pngs


def main() -> None:
    """Parses the command line, renders the deck and prints the findings."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("deck", type=pathlib.Path)
    parser.add_argument("out", type=pathlib.Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--playback", action="store_true")
    parser.add_argument(
        "--no-mid",
        action="store_true",
        help="Skip mid-animation off-frame sampling",
    )
    parser.add_argument(
        "--pdf-out",
        type=pathlib.Path,
        default=None,
        help="Destination PDF path (default: OUT_DIR/deck.pdf)",
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    findings, pngs = render(
        args.deck,
        args.out,
        args.playback,
        check_mid=not args.no_mid,
        quiet=args.json,
    )
    pages = []
    for png in pngs:
        with Image.open(png) as image:
            pages.append(image.convert("RGB"))
    pdf_path = args.pdf_out or (args.out / "deck.pdf")
    if pages:
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pages[0].save(pdf_path, save_all=True, append_images=pages[1:])
    if args.json:
        payload = {
            "pages": len(pngs),
            "pdf": str(pdf_path),
            "findings": findings,
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"{len(pngs)} steps rendered to {args.out} ({pdf_path.name})")
        for f in findings:
            print(
                f"{f['level']:5s} {f['rule']:14s} {f['where']}: {f['detail']}"
            )
    sys.exit(1 if any(f["level"] == "ERROR" for f in findings) else 0)


if __name__ == "__main__":
    main()
