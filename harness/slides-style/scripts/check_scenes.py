#!/usr/bin/env python3
r"""Check an animated deck's scene code against the authoring rules.

    python check_scenes.py DECK_DIR [--json]

DECK_DIR holds index.html and scenes.js (plus any modular scene files imported
from scenes.js or placed under scenes/*.js). This is the static half of the
checks, run before any rendering; the layout half (frame, title band, title
wrap, mid-animation frames, overlaps, playback) is render_deck.py's.
Standard library only.

Rules (SKILL.md, "Animated pathway authoring rules"):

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
  WARN   tex-pitfall    unescaped % in Tex/TexText, literal --- in TexText,
                        or \\AA followed directly by a letter
  WARN   em-dash        prose em-dash (—) in slide HTML or TexText
"""

import argparse
import html.parser
import json
import pathlib
import re
import sys
import typing

LOCAL_DEF = re.compile(
    r"(?:export\s+)?(async\s+)?function\s+(\w+)\s*\("
    r"|(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(async\b)?"
)
EXPORT_DEF = re.compile(
    r"export\s+(async\s+)?function\s+(\w+)\s*\("
    r"|export\s+(?:const|let|var)\s+(\w+)\s*=\s*(async\b)?"
)
EXPORT_DEFAULT = re.compile(
    r"export\s+default\s+(async\s+)?function\b"
    r"|export\s+default\s+(async\s+)?(?:\([^)]*\)|\w+)\s*=>"
)
EXPORT_DEFAULT_IDENT = re.compile(r"export\s+default\s+(\w+)\s*;?")
EXPORT_LOCAL_LIST = re.compile(r"export\s*\{([^}]+)\}\s*(?!from\b)")
IMPORT_NAMED = re.compile(
    r"import\s*\{([^}]+)\}\s*from\s*[\"'](\.[^\"']+)[\"']"
)
IMPORT_DEFAULT = re.compile(
    r"import\s+(\w+)\s+from\s*[\"'](\.[^\"']+)[\"']"
)
REEXPORT_NAMED = re.compile(
    r"export\s*\{([^}]+)\}\s*from\s*[\"'](\.[^\"']+)[\"']"
)
REEXPORT_STAR = re.compile(r"export\s*\*\s*from\s*[\"'](\.[^\"']+)[\"']")
IMPORT_LOCAL = re.compile(
    r"(?:import|export)\s+(?:[^\"']*?\s+from\s+)?"
    r"[\"'](\.[^\"']+\.js)(?:\?[^\"']*)?[\"']"
)
CALL = re.compile(r"(\bawait\s+)?\b\w+\.(play|wait|next)\s*\(")
SYNC_TEX = re.compile(r"\bnew\s+(Tex|TexText)\s*\(")
TIMER = re.compile(
    r"\b(setTimeout|setInterval|requestAnimationFrame|Date\.now"
    r"|performance\.now)\b"
)
RAW_COLOR = re.compile(r"[\"'`]#[0-9A-Fa-f]{3,8}[\"'`]|\brgba?\s*\(")
TEX_CREATE = re.compile(
    r"\b(Tex|TexText)\.create\s*\(\s*(?:String\.raw)?([\"'`])(.*?)\2",
    re.S,
)


def strip_comments(source: str, *, mask_strings: bool = False) -> str:
    """Blanks JS comments (and optionally strings), keeping line numbers."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        # String or template literal: keep intact unless mask_strings=True.
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                if c == "\\" and i + 1 < n:
                    if mask_strings:
                        out.append("\n" if source[i + 1] == "\n" else "  ")
                    else:
                        out.append(c)
                        out.append(source[i + 1])
                    i += 2
                    continue
                if c == quote:
                    out.append(c)
                    i += 1
                    break
                if mask_strings:
                    out.append("\n" if c == "\n" else " ")
                else:
                    out.append(c)
                i += 1
            continue
        # Line comment.
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            out.append("  ")
            i += 2
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue
        # Block comment.
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            out.append("  ")
            i += 2
            while i < n:
                if source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def line_of(source: str, index: int) -> int:
    """Returns the 1-based line number of a character offset."""
    return source.count("\n", 0, index) + 1


class _SlideHtmlParser(html.parser.HTMLParser):
    """Extracts data-scene attributes and em-dash lines from slide sections."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scenes: list[str] = []
        self.em_dash_lines: list[int] = []
        self._section_depth = 0
        self._skip_depth = 0

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        tag_l = tag.lower()
        if tag_l in ("script", "style"):
            self._skip_depth += 1
            return
        if tag_l == "section":
            self._section_depth += 1
            for k, v in attrs:
                if k == "data-scene" and v:
                    self.scenes.append(v)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in ("script", "style") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag_l == "section" and self._section_depth > 0:
            self._section_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._section_depth > 0 and self._skip_depth == 0:
            if "\u2014" in data:
                base_line = self.getpos()[0]
                for offset, chunk in enumerate(data.split("\n")):
                    if "\u2014" in chunk:
                        self.em_dash_lines.append(base_line + offset)


def _resolve_import(base_file: pathlib.Path, spec: str) -> pathlib.Path | None:
    """Resolves a relative JS module specifier if it exists on disk."""
    clean = spec.split("?", 1)[0]
    candidate = (base_file.parent / clean).resolve()
    if candidate.is_file():
        return candidate
    return None


def _collect_scene_files(deck: pathlib.Path) -> list[pathlib.Path]:
    """Returns scenes.js plus all locally imported or scenes/*.js modules."""
    root = (deck / "scenes.js").resolve()
    if not root.is_file():
        return []
    visited: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    queue: list[pathlib.Path] = [root]
    scenes_dir = (deck / "scenes").resolve()
    if scenes_dir.is_dir():
        for extra in sorted(scenes_dir.rglob("*.js")):
            queue.append(extra.resolve())
    deck_root = deck.resolve()
    while queue:
        current = queue.pop(0)
        if current in seen or not current.is_file():
            continue
        try:
            rel_parts = current.relative_to(deck_root).parts
        except ValueError:
            continue
        if rel_parts and rel_parts[0] in {"motion", "vendor", "node_modules"}:
            continue
        seen.add(current)
        visited.append(current)
        text = strip_comments(current.read_text(encoding="utf-8"))
        for match in IMPORT_LOCAL.finditer(text):
            target = _resolve_import(current, match.group(1))
            if target is not None and target not in seen:
                queue.append(target)
    return visited


def _exported_map(
    file_path: pathlib.Path,
    sources: dict[pathlib.Path, str],
    masked: dict[pathlib.Path, str],
    stack: set[pathlib.Path] | None = None,
    memo: dict[
        pathlib.Path, dict[str, tuple[bool, int, pathlib.Path]]
    ]
    | None = None,
) -> dict[str, tuple[bool, int, pathlib.Path]]:
    """Resolves exported scenes including defaults, locals, and imports."""
    if stack is None:
        stack = set()
    if memo is None:
        memo = {}
    if file_path in memo:
        return memo[file_path]
    if file_path in stack or file_path not in sources:
        return {}
    stack.add(file_path)
    source = sources[file_path]
    code = masked[file_path]

    locals_map: dict[str, tuple[bool, int, pathlib.Path]] = {}
    for m in IMPORT_NAMED.finditer(source):
        target = _resolve_import(file_path, m.group(2))
        if target is None:
            continue
        sub = _exported_map(target, sources, masked, stack, memo)
        for spec in m.group(1).split(","):
            spec = spec.strip()
            if not spec:
                continue
            parts = re.split(r"\s+as\s+", spec)
            orig = parts[0].strip()
            alias = parts[1].strip() if len(parts) > 1 else orig
            if orig in sub:
                locals_map[alias] = sub[orig]

    for m in IMPORT_DEFAULT.finditer(source):
        target = _resolve_import(file_path, m.group(2))
        if target is None:
            continue
        sub = _exported_map(target, sources, masked, stack, memo)
        if "default" in sub:
            locals_map[m.group(1)] = sub["default"]

    for m in LOCAL_DEF.finditer(code):
        name = m.group(2) or m.group(3)
        locals_map[name] = (
            bool(m.group(1) or m.group(4)),
            line_of(code, m.start()),
            file_path,
        )

    exported: dict[str, tuple[bool, int, pathlib.Path]] = {}
    for m in EXPORT_DEF.finditer(code):
        name = m.group(2) or m.group(3)
        exported[name] = (
            bool(m.group(1) or m.group(4)),
            line_of(code, m.start()),
            file_path,
        )

    m_def = EXPORT_DEFAULT.search(code)
    if m_def:
        exported["default"] = (
            bool(m_def.group(1) or m_def.group(2)),
            line_of(code, m_def.start()),
            file_path,
        )
    else:
        m_id = EXPORT_DEFAULT_IDENT.search(code)
        if m_id and m_id.group(1) in locals_map:
            exported["default"] = locals_map[m_id.group(1)]

    for m in EXPORT_LOCAL_LIST.finditer(code):
        for spec in m.group(1).split(","):
            spec = spec.strip()
            if not spec:
                continue
            parts = re.split(r"\s+as\s+", spec)
            orig = parts[0].strip()
            alias = parts[1].strip() if len(parts) > 1 else orig
            if orig in locals_map:
                exported[alias] = locals_map[orig]

    for m in REEXPORT_STAR.finditer(source):
        target = _resolve_import(file_path, m.group(1))
        if target is not None:
            sub = _exported_map(target, sources, masked, stack, memo)
            for k, v in sub.items():
                if k != "default":
                    exported[k] = v

    for m in REEXPORT_NAMED.finditer(source):
        target = _resolve_import(file_path, m.group(2))
        if target is None:
            continue
        sub = _exported_map(target, sources, masked, stack, memo)
        for spec in m.group(1).split(","):
            spec = spec.strip()
            if not spec:
                continue
            parts = re.split(r"\s+as\s+", spec)
            orig = parts[0].strip()
            alias = parts[1].strip() if len(parts) > 1 else orig
            if orig in sub:
                exported[alias] = sub[orig]

    stack.remove(file_path)
    memo[file_path] = exported
    return exported


def check(deck: pathlib.Path) -> list[dict[str, typing.Any]]:
    """Returns the findings for one deck directory.

    Args:
      deck: Directory with index.html and scenes.js (plus optional scenes/*.js).

    Returns:
      Findings as {level, rule, line, detail[, file]}, in file order.
    """
    findings: list[dict[str, typing.Any]] = []
    deck_root = deck.resolve()

    def add(
        level: str,
        rule: str,
        line: int,
        detail: str,
        file_rel: str | None = None,
    ) -> None:
        item: dict[str, typing.Any] = {
            "level": level,
            "rule": rule,
            "line": line,
            "detail": detail,
        }
        if file_rel is not None:
            item["file"] = file_rel
        findings.append(item)

    html_text = (deck / "index.html").read_text(encoding="utf-8")
    parser = _SlideHtmlParser()
    parser.feed(html_text)
    parser.close()

    scene_files = _collect_scene_files(deck)
    raw_texts = {f: f.read_text(encoding="utf-8") for f in scene_files}
    sources = {f: strip_comments(t) for f, t in raw_texts.items()}
    masked = {
        f: strip_comments(t, mask_strings=True) for f, t in raw_texts.items()
    }
    root_js = (deck / "scenes.js").resolve()
    exported = (
        _exported_map(root_js, sources, masked) if root_js in sources else {}
    )
    multi_file = len(scene_files) > 1

    for name in parser.scenes:
        if name not in exported:
            add(
                "ERROR",
                "unknown-scene",
                0,
                f'data-scene="{name}" has no export',
            )
        elif not exported[name][0]:
            _, line_no, def_file = exported[name]
            rel = str(def_file.relative_to(deck_root)) if multi_file else None
            add(
                "ERROR",
                "sync-scene",
                line_no,
                f"{name} is not an async function",
                rel,
            )

    for ln in parser.em_dash_lines:
        add(
            "WARN",
            "em-dash",
            ln,
            "em-dash in slide HTML (remove or split into labels)",
            "index.html",
        )

    for js_file in scene_files:
        source = sources[js_file]
        code = masked[js_file]
        rel = str(js_file.relative_to(deck_root)) if multi_file else None
        for m in CALL.finditer(code):
            if not m.group(1):
                add(
                    "ERROR",
                    "missing-await",
                    line_of(code, m.start()),
                    f"{m.group(2)}() without await",
                    rel,
                )
        for pattern, level, rule in (
            (SYNC_TEX, "ERROR", "sync-tex"),
            (TIMER, "ERROR", "timer"),
        ):
            for m in pattern.finditer(code):
                ln = line_of(code, m.start())
                add(level, rule, ln, m.group(0).strip(), rel)
        for m in RAW_COLOR.finditer(source):
            ln = line_of(source, m.start())
            add("WARN", "raw-color", ln, m.group(0).strip(), rel)
        for m in TEX_CREATE.finditer(source):
            kind, _, body = m.group(1), m.group(2), m.group(3)
            ln = line_of(source, m.start())
            if re.search(r"(?<!\\)%", body):
                add(
                    "WARN",
                    "tex-pitfall",
                    ln,
                    f"unescaped % in {kind}.create truncates rest of TeX",
                    rel,
                )
            if kind == "TexText" and "---" in body:
                add(
                    "WARN",
                    "tex-pitfall",
                    ln,
                    "literal --- in TexText renders three hyphens",
                    rel,
                )
            if re.search(r"\\AA[A-Za-z]", body):
                add(
                    "WARN",
                    "tex-pitfall",
                    ln,
                    r"\AA followed by letter eats space; use \AA{}",
                    rel,
                )
            if kind == "TexText" and "\u2014" in body:
                add(
                    "WARN",
                    "em-dash",
                    ln,
                    "em-dash in TexText (avoid em-dashes in slide copy)",
                    rel,
                )

    return sorted(findings, key=lambda f: (f.get("file", ""), f["line"]))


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
            default_name = "scenes.js" if f["line"] else "index.html"
            fname = f.get("file") or default_name
            where = f"{fname}:{f['line']}" if f["line"] else fname
            print(f"{f['level']:5s} {f['rule']:13s} {where}: {f['detail']}")
        if not findings:
            print("no findings")
    sys.exit(1 if any(f["level"] == "ERROR" for f in findings) else 0)


if __name__ == "__main__":
    main()
