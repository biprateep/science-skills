#!/usr/bin/env python3
"""Check an animated deck's scene code against the authoring rules.

    python check_scenes.py DECK_DIR [--json]

DECK_DIR holds index.html and scenes.js as new_deck.py writes them. This
is the static half of the checks, run before any rendering; the layout
half (frame, title band, overlaps, playback) is render_deck.py's.
Standard library only.

Rules (SKILL.md, "Authoring rules"):

  ERROR  unknown-scene  a <section data-scene="x"> with no exported x
  ERROR  sync-scene     a scene that is not an async function
  ERROR  missing-await  a play(), wait() or next() call without await
  ERROR  sync-tex       new Tex(...) / new TexText(...): use await
                        Tex.create(...), which waits for MathJax's fonts
  ERROR  timer          setTimeout, setInterval, requestAnimationFrame,
                        Date.now or performance.now in a scene: time
                        belongs to play() and wait()
  WARN   raw-color      a hex or rgb() colour: use COLORS names, which the
                        theme re-inks
"""

import argparse
import json
import pathlib
import re
import sys
import typing

SCENE_ATTR = re.compile(r"data-scene\s*=\s*\"([^\"]+)\"")
EXPORT = re.compile(
    r"export\s+(async\s+)?function\s+(\w+)\s*\("
    r"|export\s+const\s+(\w+)\s*=\s*(async\b)?"
)
CALL = re.compile(r"(\bawait\s+)?\b\w+\.(play|wait|next)\s*\(")
SYNC_TEX = re.compile(r"\bnew\s+(Tex|TexText)\s*\(")
TIMER = re.compile(
    r"\b(setTimeout|setInterval|requestAnimationFrame|Date\.now"
    r"|performance\.now)\b"
)
RAW_COLOR = re.compile(r"[\"'`]#[0-9A-Fa-f]{3,8}[\"'`]|\brgba?\s*\(")
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


def strip_comments(source: str) -> str:
    """Blanks comments, keeping line numbers."""
    return COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)


def line_of(source: str, index: int) -> int:
    """1-based line number of a character offset."""
    return source.count("\n", 0, index) + 1


def check(deck: pathlib.Path) -> list[dict[str, typing.Any]]:
    """Returns the findings for one deck directory.

    Args:
      deck: Directory with index.html and scenes.js.

    Returns:
      Findings as {level, rule, line, detail}, in file order.
    """
    findings = []

    def add(level: str, rule: str, line: int, detail: str) -> None:
        findings.append(
            {"level": level, "rule": rule, "line": line, "detail": detail}
        )

    html = (deck / "index.html").read_text()
    source = strip_comments((deck / "scenes.js").read_text())
    exported = {}
    for m in EXPORT.finditer(source):
        name = m.group(2) or m.group(3)
        exported[name] = (
            bool(m.group(1) or m.group(4)),
            line_of(source, m.start()),
        )
    for name in SCENE_ATTR.findall(html):
        if name not in exported:
            add(
                "ERROR",
                "unknown-scene",
                0,
                f'data-scene="{name}" has no export',
            )
        elif not exported[name][0]:
            add(
                "ERROR",
                "sync-scene",
                exported[name][1],
                f"{name} is not an async function",
            )
    for m in CALL.finditer(source):
        if not m.group(1):
            add(
                "ERROR",
                "missing-await",
                line_of(source, m.start()),
                f"{m.group(2)}() without await",
            )
    for pattern, level, rule in (
        (SYNC_TEX, "ERROR", "sync-tex"),
        (TIMER, "ERROR", "timer"),
        (RAW_COLOR, "WARN", "raw-color"),
    ):
        for m in pattern.finditer(source):
            add(level, rule, line_of(source, m.start()), m.group(0).strip())
    return sorted(findings, key=lambda f: f["line"])


def main() -> None:
    """Parses the command line, checks the deck and prints the findings."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("deck", type=pathlib.Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    findings = check(args.deck)
    if args.json:
        print(json.dumps(findings, indent=2))
    else:
        for f in findings:
            where = f"scenes.js:{f['line']}" if f["line"] else "index.html"
            print(f"{f['level']:5s} {f['rule']:13s} {where}: {f['detail']}")
        if not findings:
            print("no findings")
    sys.exit(1 if any(f["level"] == "ERROR" for f in findings) else 0)


if __name__ == "__main__":
    main()
