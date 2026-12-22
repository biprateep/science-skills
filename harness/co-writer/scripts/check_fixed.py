#!/usr/bin/env python3
r"""Compare what two versions of a passage hold fixed; exit 1 on a difference.

co-writer may change how a passage is said and nothing else. This script lists,
as multisets, the things a rewrite must carry through unchanged and prints each
one that appears in one file and not the other:

  cite      every key inside standard LaTeX, natbib and biblatex citation
            commands (keys, so a key that moves between two
            \cite commands is not flagged; a key that appears or disappears is)
  ref       every target of \ref, \eqref, \pageref, \autoref, \cref, \Cref
  label     every \label
  graphics  every \includegraphics file
  float     every \begin{figure} / \begin{table} (starred or not)
  math      every math body, inline and display, with whitespace removed
  number    every signed number in the text, including scientific notation
  quantity  numbers with common scientific units or explicit unit macros
  heading   every heading (\section-type commands; Markdown # headings)
  link      every URL: \url, \href, Markdown link and image targets,
            autolinks and bare URLs
  role      every MyST/Sphinx role ({func}`x`, :class:`y`), whole
  code      every code block (fenced, MyST code-cell, a notebook's or
            py:percent script's code cells) and every inline code span

Formats: LaTeX, Markdown (MyST, Quarto, MDX, plain text), reStructuredText,
Jupyter notebooks and py:percent scripts, chosen by the file suffix or by
--format=tex|md|ipynb|py. A scratch file with another suffix is LaTeX if it
contains a LaTeX command and Markdown otherwise. In LaTeX, % comments are
not read; in the other formats nothing is treated as a comment.

It reads nothing else. It cannot tell whether a claim changed strength or
whether a cited paper still supports a rewritten sentence; the cold read and
cite-check do that.

    python check_fixed.py BEFORE AFTER [--allow-drop] [--format=FMT]

--allow-drop reports items present only in BEFORE as warnings rather than
failures, for a hard-limit cut the author has ruled on. Items present only in
AFTER always fail: nothing may be added.

Ported from the book project's scripts/check_fixed.py, with the kinds a paper,
a tutorial, a blog post, a grant, a book or an application needs. Standard
library only.
"""

from __future__ import annotations

import collections
from collections.abc import Iterable, Sequence
import json
import pathlib
import re
import sys

CITE_CMD = (
    r"\\(?:[Cc]ite(?:p|t|alt|alp|author|year|yearpar|num|title|date|url)?"
    r"|[Pp]arencite|[Tt]extcite|[Aa]utocite|[Ss]martcite|[Ss]upercite"
    r"|[Ff]ootcite|[Ff]ootcitetext|[Ff]ullcite|[Ff]ootfullcite"
    r"|[Nn]ocite|[Pp]arencites|[Tt]extcites|[Aa]utocites|[Ss]martcites"
    r"|[Ss]upercites|[Ff]ootcites|[Ff]ootcitetexts|[Cc]ites)"
    r"(?![A-Za-z])\*?"
)
CITE_ARGUMENT = r"\s*(?:\[[^\]]*\]\s*)*\{([^}]*)\}"
REF_CMD = r"\\(?:eq|page|auto|c|C)?ref\*?\{([^}]*)\}"
LABEL_CMD = r"\\label\{([^}]*)\}"
GRAPHICS_CMD = r"\\includegraphics\*?(?:\[[^\]]*\])?\{([^}]*)\}"
FLOAT_ENV = r"\\begin\{(figure\*?|table\*?)\}"
MATH_ENVS = (
    r"((?:equation|align|eqnarray|gather|multline|displaymath|flalign|alignat"
    r"|split)\*?)"
)
NUMBER = (
    r"(?<![\w\\{])[+−±-]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"
    r"(?:[eE][+−-]?\d+)?(?![\w}])"
)
# A finite vocabulary avoids treating ordinary prose following a number as
# a unit. Arbitrary units can be made explicit with \si{...}/\mathrm{...}.
UNIT = (
    r"(?:[yzafpnµumcdhkMGTPEZY]?(?:m|s|g|K|A|Hz|N|Pa|J|W|V|T|F|C|eV)"
    r"|[kMG]?pc|AU|au|ly|yr|Myr|Gyr|day|days|rad|deg|arcsec|arcmin"
    r"|Jy|mag|dex|erg|mol|L|litre|liter|percent|%)(?![A-Za-z])"
)
QUANTITY = (
    NUMBER + r"(?:\s|~|\\[,;! ])*"
    r"((?:\\(?:si|mathrm|textrm|text)\{[^}]+\}|" + UNIT + r"))"
)
HEADING_CMD = (
    r"\\(?:part|chapter|(?:sub)*section|(?:sub)?paragraph)\*?"
    r"(?:\[[^\]]*\])?\{([^}]*)\}"
)
TEX_URL = r"\\(?:url|href)\{([^}]*)\}"
MD_LINK = r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)"
AUTOLINK = r"<(https?://[^>\s]+)>"
BARE_URL = r"(?<![(<\w{])https?://[^\s)>\]}]+[^\s)>\]}.,;:!?'\"]"
ROLE = r"(\{[\w:.-]+\}`[^`]+`|:[\w:.-]+:`[^`]+`)"
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
KINDS = (
    "cite",
    "ref",
    "label",
    "graphics",
    "float",
    "math",
    "number",
    "quantity",
    "heading",
    "link",
    "role",
    "code",
)
FORMATS = ("tex", "md", "ipynb", "py")


def strip_comments(tex: str) -> str:
    r"""Removes % comments, leaving escaped \% signs in place."""
    return "\n".join(
        re.sub(r"(?<!\\)%.*$", "", line) for line in tex.splitlines()
    )


def math_bodies(tex: str) -> list[str]:
    r"""Returns every math body in tex, inline and display, without whitespace.

    Args:
      tex: LaTeX source, comments already removed.

    Returns:
      The bodies of the math environments, then of \[...\], $$...$$,
      \(...\) and $...$, each with all whitespace removed.
    """
    bodies: list[str] = []
    environment = r"\\begin\{%s\}(.*?)\\end\{\1\}" % MATH_ENVS
    for match in re.finditer(environment, tex, flags=re.DOTALL):
        bodies.append(match.group(2))
    bodies += re.findall(r"\\\[(.*?)\\\]", tex, flags=re.DOTALL)
    bodies += re.findall(r"\$\$(.+?)\$\$", tex, flags=re.DOTALL)
    bodies += re.findall(r"\\\((.+?)\\\)", tex, flags=re.DOTALL)
    stripped = re.sub(r"\$\$.+?\$\$", " ", tex, flags=re.DOTALL)
    bodies += re.findall(
        r"(?<!\\)\$((?:[^$\\]|\\.)+?)(?<!\\)\$", stripped, flags=re.DOTALL
    )
    return [re.sub(r"\s+", "", body) for body in bodies]


def citation_arguments(tex: str) -> list[str]:
    """Returns keys from singular and repeated biblatex citation arguments.

    Args:
      tex: LaTeX source with comments removed.

    Returns:
      Each citation's comma-separated key argument, without optional notes.
    """
    arguments = []
    for command in re.finditer(CITE_CMD, tex):
        position = command.end()
        plural = command.group().rstrip("*").endswith("s")
        while match := re.match(CITE_ARGUMENT, tex[position:]):
            arguments.append(match.group(1))
            position += match.end()
            if not plural:
                break
    return arguments


def _keys(arguments: Iterable[str]) -> collections.Counter[str]:
    """Counts the comma-separated keys of each command argument."""
    keys: collections.Counter[str] = collections.Counter()
    for argument in arguments:
        for key in argument.split(","):
            if key.strip():
                keys[key.strip()] += 1
    return keys


def detect_format(path: str, text: str, override: str = "") -> str:
    """Returns the format of a file: the override, its suffix, or a sniff."""
    if override:
        return override
    suffix = pathlib.Path(path).suffix.lower()
    if suffix == ".tex":
        return "tex"
    if suffix in (".ipynb", ".py"):
        return suffix[1:]
    if suffix in (".md", ".markdown", ".qmd", ".rst", ".mdx", ".myst"):
        return "md"
    return "tex" if re.search(r"\\[A-Za-z]+[{\[]", text) else "md"


def split_code(text: str, fmt: str) -> tuple[str, list[str]]:
    """Separates code from prose.

    Returns:
      The prose (Markdown) with code blocks blanked, and the bodies of the
      code blocks: fenced blocks for Markdown; code cells for notebooks and
      py:percent scripts (whose markdown cells are the prose). Each body
      has trailing whitespace stripped from every line.
    """
    blocks: list[str] = []
    prose: list[str] = []
    if fmt == "ipynb":
        try:
            cells = json.loads(text).get("cells", [])
        except (json.JSONDecodeError, AttributeError):
            cells = []
        for cell in cells:
            source = cell.get("source", "")
            source = "".join(source) if isinstance(source, list) else source
            if cell.get("cell_type") == "code":
                blocks.append(source)
            else:
                prose.append(source)
        text = "\n\n".join(prose)
    elif fmt == "py":
        current: list[str] = []
        markdown = False
        for line in text.splitlines() + ["# %%"]:
            if line.startswith("# %%"):
                if not markdown and "".join(current).strip():
                    blocks.append("\n".join(current))
                current = []
                markdown = bool(re.match(r"# %%.*\[(markdown|md)\]", line))
                continue
            if markdown:
                prose.append(re.sub(r"^# ?", "", line))
            else:
                current.append(line)
        text = "\n".join(prose)
    out: list[str] = []
    body: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        match = FENCE.match(line)
        if fence is None and match:
            fence, body = match.group(1), []
            out.append("")
        elif (
            fence is not None
            and line.strip().startswith(fence)
            and not (line.strip()[len(fence) :].strip())
        ):
            blocks.append("\n".join(body))
            fence = None
            out.append("")
        elif fence is not None:
            body.append(line)
            out.append("")
        else:
            out.append(line)
    normalized = [
        "\n".join(line.rstrip() for line in block.strip("\n").splitlines())
        for block in blocks
    ]
    return "\n".join(out), [block for block in normalized if block.strip()]


def collect(path: str, fmt: str = "") -> dict[str, collections.Counter[str]]:
    """Returns the fixed items of one file, as a multiset per kind.

    Args:
      path: The file.
      fmt: The format, one of FORMATS; empty to detect it.

    Returns:
      For each of KINDS, how often each item occurs in the file.
    """
    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    fmt = detect_format(path, text, fmt)
    code: list[str] = []
    if fmt == "tex":
        tex = strip_comments(text)
    else:
        tex, code = split_code(text, fmt)
        spans = re.findall(r"(?<!`)`([^`\n]+)`(?!`)", re.sub(ROLE, " ", tex))
        code += [f"`{span}`" for span in spans]
    out: dict[str, collections.Counter[str]] = {}
    out["cite"] = _keys(citation_arguments(tex))
    out["ref"] = _keys(re.findall(REF_CMD, tex))
    out["label"] = collections.Counter(re.findall(LABEL_CMD, tex))
    out["graphics"] = collections.Counter(re.findall(GRAPHICS_CMD, tex))
    out["float"] = collections.Counter(re.findall(FLOAT_ENV, tex))
    out["math"] = collections.Counter(math_bodies(tex))
    out["number"] = collections.Counter(re.findall(NUMBER, tex))
    out["quantity"] = collections.Counter(
        re.sub(r"\s+|~|\\[,;! ]", "", match.group())
        for match in re.finditer(QUANTITY, tex)
    )
    if fmt == "tex":
        out["heading"] = collections.Counter(
            " ".join(h.split()) for h in re.findall(HEADING_CMD, tex)
        )
        out["link"] = collections.Counter(re.findall(TEX_URL, tex))
        out["role"] = collections.Counter()
    else:
        out["heading"] = collections.Counter(
            " ".join(h.split())
            for h in re.findall(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", tex, re.M)
        )
        out["link"] = collections.Counter(
            re.findall(MD_LINK, tex)
            + re.findall(AUTOLINK, tex)
            + re.findall(BARE_URL, tex)
        )
        out["role"] = collections.Counter(re.findall(ROLE, tex))
    out["code"] = collections.Counter(code)
    return out


def main(argv: Sequence[str]) -> int:
    """Compares the two files named in argv and prints what differs.

    Args:
      argv: The command-line arguments after the program name.

    Returns:
      The exit status: 1 if an item differs (dropped items only count
      without --allow-drop), 2 on bad usage, 0 otherwise.
    """
    allow_drop = "--allow-drop" in argv
    fmt = ""
    for argument in argv:
        if argument.startswith("--format="):
            fmt = argument.split("=", 1)[1]
    files = [argument for argument in argv if not argument.startswith("--")]
    if len(files) != 2 or (fmt and fmt not in FORMATS):
        print(__doc__)
        return 2
    before, after = (collect(path, fmt) for path in files)
    failures = warnings = 0
    for kind in KINDS:
        for item, count in sorted((before[kind] - after[kind]).items()):
            tag = "WARN" if allow_drop else "FAIL"
            print(f"{tag}  {kind:8s} only in BEFORE (x{count}): {item[:110]}")
            if allow_drop:
                warnings += 1
            else:
                failures += 1
        for item, count in sorted((after[kind] - before[kind]).items()):
            print(f"FAIL  {kind:8s} only in AFTER  (x{count}): {item[:110]}")
            failures += 1
    if failures == 0 and warnings == 0:
        print("fixed items identical")
    elif failures == 0:
        print(f"{warnings} item(s) dropped, none added (--allow-drop)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
