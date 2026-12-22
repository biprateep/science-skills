#!/usr/bin/env python3
"""Start a web-based (animated or static-PDF) deck from the template.

    python new_deck.py OUT_DIR --title "Talk Title" [--theme dark|light]
        [--mode animated|static] [--controls | --no-controls]
        [--name NAME] [--affiliation TEXT] [--email ADDRESS]
        [--vendor-from NODE_MODULES] [--cache-bust [TOKEN]] [--force]

Writes OUT_DIR/index.html, deck.js, scenes.js, .nojekyll, the motion library
(motion/) and the pinned third-party files the deck runs on (vendor/):
reveal.js 6.0.2, MathJax 4.1.3 with its New Computer Modern font, and
Noto Sans for the light theme. Those come from the npm registry, are
checked against pinned sha512 hashes and cached in ~/.cache/slides-style
(reusing ~/.cache/slides-animated if already cached); --vendor-from copies
them from a node_modules directory instead.

Name, affiliation and email default to the private profile's
slides/profile.json ($RESEARCH_HARNESS_PROFILE, default
~/.research-harness/profile; see references/profile.md), preferring name_line
for HTML covers, and falling back to bracketed placeholders when none exists.

Pass --cache-bust on an existing or newly created deck before publishing to
GitHub Pages / Cloudflare so stale cached ES modules never pair with fresh
index.html.

Standard library only. Serve the deck over HTTP (ES modules do not load
from file://): python3 -m http.server --directory OUT_DIR 0.
"""

import argparse
import base64
import hashlib
import html
import io
import json
import os
import pathlib
import re
import shutil
import sys
import tarfile
import urllib.request

SKILL = pathlib.Path(__file__).resolve().parents[1]
ASSETS = SKILL / "assets"
PLACEHOLDERS = {
    "name": "[Name]",
    "name_line": "[Name]",
    "affiliation": "[Affiliation]",
    "email": "[email]",
}
CACHE = pathlib.Path.home() / ".cache" / "slides-style"
LEGACY_CACHE = pathlib.Path.home() / ".cache" / "slides-animated"

# name: (tarball URL, sha512 integrity, [(path in package, path in vendor/)])
PACKAGES = {
    "reveal.js": (
        "https://registry.npmjs.org/reveal.js/-/reveal.js-6.0.2.tgz",
        "sha512-JYIg5D9aoxoaLeb84O+OvAwsKWdIavVgEDScxtYEXFCT6t6TQrhNtSgogcjdCpd"
        "LsWglhJn3zyE3fUOwiH5KEg==",
        [
            ("dist/reset.css", "reveal/reset.css"),
            ("dist/reveal.css", "reveal/reveal.css"),
            ("dist/reveal.js", "reveal/reveal.js"),
            ("LICENSE", "reveal/LICENSE"),
        ],
    ),
    "mathjax": (
        "https://registry.npmjs.org/mathjax/-/mathjax-4.1.3.tgz",
        "sha512-BN/8Pkgn7G1pIDYJqd9md+JHsE/jydSYbyOZnSdSA0WziuVO8mRxdYiWFumkVV"
        "ly/8U+hm9DpIIoWuvySverzw==",
        [
            ("tex-svg.js", "mathjax/tex-svg.js"),
            ("input/tex/extensions/", "mathjax/input/tex/extensions/"),
            ("LICENSE", "mathjax/LICENSE"),
        ],
    ),
    "@mathjax/mathjax-newcm-font": (
        "https://registry.npmjs.org/@mathjax/mathjax-newcm-font/-/"
        "mathjax-newcm-font-4.1.3.tgz",
        "sha512-gzAB3dFHilHX1l5x2xUqRL+1jDQt3Fyza1DkEMVXWC4E8SvsGdlgEza47HYi2W"
        "hVcgfkvf4zgUGzuhbq3Pjlew==",
        [
            ("svg/dynamic/", "mathjax-newcm-font/svg/dynamic/"),
            ("package.json", "mathjax-newcm-font/package.json"),
        ],
    ),
    "@fontsource/noto-sans": (
        "https://registry.npmjs.org/@fontsource/noto-sans/-/noto-sans-5.3.1.tgz",
        "sha512-jCGTbYXOPiAZJXQdxQU9DXhjBxLyfd4htSC8rcy0S7KQg0jsHQ7XfCasA4Uoth"
        "4ehDe4r+dhSpFb+Jy7ZRoohA==",
        [
            (
                f"files/noto-sans-latin-{w}.woff2",
                f"fonts/noto-sans-latin-{w}.woff2",
            )
            for w in ("400-normal", "700-normal", "400-italic")
        ]
        + [("LICENSE", "fonts/LICENSE")],
    ),
}

TEX_SPECIALS = {
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\^{}",
    "\\": r"\textbackslash{}",
}

STATIC_TEMPLATE_NAME = "slides-static.html"


def tex_escape(text: str) -> str:
    r"""Escapes text for \text{...}, then for a JavaScript string."""
    escaped = "".join(TEX_SPECIALS.get(c, c) for c in text)
    return json.dumps(escaped)[1:-1]


def fetch(name: str) -> bytes:
    """Returns a package tarball, downloaded once and checked by hash.

    Args:
      name: A key of PACKAGES.

    Returns:
      The .tgz bytes.

    Raises:
      ValueError: The download does not match its pinned hash.
    """
    url, integrity, _ = PACKAGES[name]
    filename = url.rsplit("/", 1)[1]
    cached = CACHE / filename
    legacy = LEGACY_CACHE / filename
    if cached.exists():
        data = cached.read_bytes()
    elif legacy.exists():
        data = legacy.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
    digest = base64.b64encode(hashlib.sha512(data).digest()).decode()
    if f"sha512-{digest}" != integrity:
        raise ValueError(f"{url}: sha512 does not match the pinned hash")
    if not cached.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(data)
    return data


def vendor_from_registry(vendor: pathlib.Path) -> None:
    """Extracts the files each deck needs from the pinned tarballs."""
    for name, (_, _, files) in PACKAGES.items():
        with tarfile.open(fileobj=io.BytesIO(fetch(name)), mode="r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                inner = member.name.split("/", 1)[1]
                for source, target in files:
                    if inner == source or (
                        source.endswith("/") and inner.startswith(source)
                    ):
                        dest = vendor / (target + inner[len(source) :])
                        if ".." in dest.relative_to(vendor).parts:
                            raise ValueError(f"unsafe path {member.name}")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        data = tar.extractfile(member)
                        if data is None:
                            raise ValueError(f"{member.name} is not a file")
                        dest.write_bytes(data.read())


def vendor_from_node_modules(vendor: pathlib.Path, root: pathlib.Path) -> None:
    """Copies the same files from an npm install of the same versions."""
    for name, (_, _, files) in PACKAGES.items():
        for source, target in files:
            src = root / name / source
            dest = vendor / target
            dest.parent.mkdir(parents=True, exist_ok=True)
            if source.endswith("/"):
                shutil.copytree(src, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dest)


def profile_file() -> pathlib.Path:
    """Returns where the private slides profile would be."""
    root = os.environ.get("RESEARCH_HARNESS_PROFILE", "").strip()
    base = (
        pathlib.Path(root).expanduser()
        if root
        else pathlib.Path.home() / ".research-harness" / "profile"
    )
    return base / "slides" / "profile.json"


def profile_defaults() -> dict[str, str]:
    """Name, name_line, affiliation and email from the private profile."""
    path = profile_file()
    if not path.is_file():
        return {}
    profile = json.loads(path.read_text(encoding="utf-8"))
    name = profile.get("name", "")
    return {
        "name": name,
        "name_line": profile.get("name_line", name),
        "affiliation": profile.get("affiliation", ""),
        "email": profile.get("email", ""),
    }


def fill(text: str, values: dict[str, str]) -> str:
    """Replaces each {{KEY}} with its value."""
    for key, value in values.items():
        text = text.replace(f"{{{{{key}}}}}", value)
    return text


CACHE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
VERSION_PARAM_RE = re.compile(r"\?v=[A-Za-z0-9._-]+")
JS_LOCAL_IMPORT_RE = re.compile(
    r'((?:from|import)\s+["\']\.\.?/[^"\']+?\.js)(?:\?v=[A-Za-z0-9._-]+)?(["\'])'
)


def compute_deck_token(deck_dir: pathlib.Path) -> str:
    """Computes an 8-char idempotent hash across local HTML/CSS/JS files."""
    h = hashlib.sha256()
    for path in sorted(deck_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(deck_dir)
        if rel.parts and rel.parts[0] in {"vendor", "node_modules"}:
            continue
        if path.suffix in {".html", ".js", ".css"}:
            canonical = VERSION_PARAM_RE.sub(
                "", path.read_text(encoding="utf-8")
            )
            h.update(str(rel).encode("utf-8"))
            h.update(canonical.encode("utf-8"))
    return h.hexdigest()[:8]


def stamp_cache_bust(deck_dir: pathlib.Path, token: str | None = None) -> str:
    """Stamps ?v=<token> across the entire local HTML/CSS/JS module graph.

    Args:
      deck_dir: Root directory of an animated or static web deck.
      token: Explicit URL-safe token, or None to hash canonical local files.

    Returns:
      The version token written across index.html and all local JS modules.

    Raises:
      ValueError: If an explicit token contains unsafe characters.
    """
    ver = token if token is not None else compute_deck_token(deck_dir)
    if not CACHE_TOKEN_RE.match(ver):
        raise ValueError(
            f"invalid cache-bust token {ver!r}: use 1-32 [A-Za-z0-9._-] chars"
        )
    index_path = deck_dir / "index.html"
    if index_path.is_file():
        text = index_path.read_text(encoding="utf-8")
        text = re.sub(
            r'((?:href|src)="(?:motion/motion\.css|deck\.js))(?:\?v=[^"]*)?"',
            lambda m: f'{m.group(1)}?v={ver}"',
            text,
        )
        index_path.write_text(text, encoding="utf-8")
    for js_path in sorted(deck_dir.rglob("*.js")):
        rel = js_path.relative_to(deck_dir)
        if rel.parts and rel.parts[0] in {"vendor", "node_modules"}:
            continue
        text = js_path.read_text(encoding="utf-8")
        updated = JS_LOCAL_IMPORT_RE.sub(
            lambda m: f"{m.group(1)}?v={ver}{m.group(2)}", text
        )
        if updated != text:
            js_path.write_text(updated, encoding="utf-8")
    return ver


def main() -> None:
    """Parses the command line and writes (or cache-busts) a deck."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("out", type=pathlib.Path)
    parser.add_argument("--title")
    parser.add_argument("--theme", choices=("dark", "light"), default="light")
    parser.add_argument(
        "--mode", choices=("animated", "static"), default="animated"
    )
    parser.add_argument(
        "--controls",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Show subtle Reveal edge arrows, progress bar, and slide menu",
    )
    parser.add_argument("--name")
    parser.add_argument("--affiliation")
    parser.add_argument("--email")
    parser.add_argument("--vendor-from", type=pathlib.Path)
    parser.add_argument(
        "--cache-bust",
        nargs="?",
        const="auto",
        default=None,
        help="Stamp ?v=<token> onto local CSS/JS imports for CDN hosting",
    )
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    out = args.out
    # Allow running --cache-bust standalone on an existing deck without --title.
    if (
        args.cache_bust is not None
        and not args.title
        and (out / "index.html").is_file()
    ):
        token = None if args.cache_bust == "auto" else args.cache_bust
        ver = stamp_cache_bust(out, token)
        print(f"cache-bust stamped in {out} (?v={ver})")
        return

    if not args.title:
        parser.error("--title is required when creating a new deck")
    if args.mode == "static" and args.theme != "light":
        parser.error(
            "--mode static supports only --theme light (house PDF look)"
        )
    if out.exists() and any(out.iterdir()) and not args.force:
        sys.exit(f"{out} is not empty (use --force to overwrite)")
    defaults = profile_defaults()
    person = {
        key: getattr(args, key, None) or defaults.get(key) or placeholder
        for key, placeholder in PLACEHOLDERS.items()
    }
    if args.name:
        person["name_line"] = args.name

    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ASSETS / "motion", out / "motion", dirs_exist_ok=True)
    template = ASSETS / "animated-template"
    is_animated = args.controls and args.mode == "animated"
    show_nav = "true" if is_animated else "false"
    as_html = {
        "THEME": args.theme,
        "TITLE": html.escape(args.title),
        "NAME": html.escape(person["name_line"]),
        "AFFILIATION": html.escape(person["affiliation"]),
        "EMAIL": html.escape(person["email"]),
    }
    if args.mode == "static":
        static_src = (template / STATIC_TEMPLATE_NAME).read_text(
            encoding="utf-8"
        )
        slides = fill(static_src, as_html)
        scenes_text = "// Static house-style deck (no animated scenes).\n"
    else:
        slide_src = (template / f"slides-{args.theme}.html").read_text(
            encoding="utf-8"
        )
        slides = fill(slide_src, as_html)
        as_tex = {
            "TITLE": tex_escape(args.title),
            "NAME": tex_escape(person["name"]),
            "AFFILIATION": tex_escape(person["affiliation"]),
        }
        scene_src = (template / f"scenes-{args.theme}.js").read_text(
            encoding="utf-8"
        )
        scenes_text = fill(scene_src, as_tex)
    page = fill((template / "index.html").read_text(encoding="utf-8"), as_html)
    (out / "index.html").write_text(
        page.replace("{{SLIDES}}", slides.rstrip()), encoding="utf-8"
    )
    (out / "deck.js").write_text(
        fill(
            (template / "deck.js").read_text(encoding="utf-8"),
            {
                "THEME": args.theme,
                "CONTROLS": show_nav,
                "PROGRESS": show_nav,
                "MENU": show_nav,
            },
        ),
        encoding="utf-8",
    )
    (out / "scenes.js").write_text(scenes_text, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")

    vendor = out / "vendor"
    if args.vendor_from:
        vendor_from_node_modules(vendor, args.vendor_from)
    else:
        vendor_from_registry(vendor)
    if args.cache_bust is not None:
        token = None if args.cache_bust == "auto" else args.cache_bust
        stamp_cache_bust(out, token)
    print(f"deck written to {out} ({args.mode}, {args.theme} theme)")
    print(f"preview: python3 -m http.server --directory {out} 0")


if __name__ == "__main__":
    main()
