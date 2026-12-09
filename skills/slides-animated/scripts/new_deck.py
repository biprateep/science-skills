#!/usr/bin/env python3
"""Start an animated deck from the template, ready to run offline.

    python new_deck.py OUT_DIR --title "Talk Title" [--theme dark|light]
        [--name NAME] [--affiliation TEXT] [--email ADDRESS]
        [--vendor-from NODE_MODULES] [--force]

Writes OUT_DIR/index.html, deck.js, scenes.js, the motion library
(motion/) and the pinned third-party files the deck runs on (vendor/):
reveal.js 6.0.2, MathJax 4.1.3 with its New Computer Modern font, and
Noto Sans for the light theme. Those come from the npm registry, are
checked against pinned sha512 hashes and cached in
~/.cache/slides-animated; --vendor-from copies them from a node_modules
directory instead. Name, affiliation and email default to the private
profile's slides/profile.json ($SCIENCE_SKILLS_PROFILE, default
~/.science-skills/profile; see slides-style's references/profile.md), and
to bracketed placeholders when there is none.

Standard library only. Serve the deck over HTTP (ES modules do not load
from file://): python -m http.server --directory OUT_DIR.
"""

import argparse
import base64
import hashlib
import html
import io
import json
import os
import pathlib
import shutil
import sys
import tarfile
import urllib.request

SKILL = pathlib.Path(__file__).resolve().parents[1]
ASSETS = SKILL / "assets"
PLACEHOLDERS = {
    "name": "[Name]",
    "affiliation": "[Affiliation]",
    "email": "[email]",
}
CACHE = pathlib.Path.home() / ".cache" / "slides-animated"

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
    cached = CACHE / url.rsplit("/", 1)[1]
    if cached.exists():
        data = cached.read_bytes()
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
    root = os.environ.get("SCIENCE_SKILLS_PROFILE", "").strip()
    base = (
        pathlib.Path(root).expanduser()
        if root
        else pathlib.Path.home() / ".science-skills" / "profile"
    )
    return base / "slides" / "profile.json"


def profile_defaults() -> dict[str, str]:
    """Name, affiliation and email from the private profile, if any."""
    path = profile_file()
    if not path.is_file():
        return {}
    profile = json.loads(path.read_text(encoding="utf-8"))
    return {
        "name": profile.get("name", ""),
        "affiliation": profile.get("affiliation", ""),
        "email": profile.get("email", ""),
    }


def fill(text: str, values: dict[str, str]) -> str:
    """Replaces each {{KEY}} with its value."""
    for key, value in values.items():
        text = text.replace(f"{{{{{key}}}}}", value)
    return text


def main() -> None:
    """Parses the command line and writes the new deck."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("out", type=pathlib.Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--theme", choices=("dark", "light"), default="dark")
    parser.add_argument("--name")
    parser.add_argument("--affiliation")
    parser.add_argument("--email")
    parser.add_argument("--vendor-from", type=pathlib.Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    out = args.out
    if out.exists() and any(out.iterdir()) and not args.force:
        sys.exit(f"{out} is not empty (use --force to overwrite)")
    defaults = profile_defaults()
    person = {
        key: getattr(args, key) or defaults.get(key) or placeholder
        for key, placeholder in PLACEHOLDERS.items()
    }

    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ASSETS / "motion", out / "motion", dirs_exist_ok=True)
    template = ASSETS / "template"
    as_html = {
        "THEME": args.theme,
        "TITLE": html.escape(args.title),
        "NAME": html.escape(person["name"]),
        "AFFILIATION": html.escape(person["affiliation"]),
        "EMAIL": html.escape(person["email"]),
    }
    slides = fill((template / f"slides-{args.theme}.html").read_text(), as_html)
    page = fill((template / "index.html").read_text(), as_html)
    (out / "index.html").write_text(page.replace("{{SLIDES}}", slides.rstrip()))
    (out / "deck.js").write_text(
        fill((template / "deck.js").read_text(), {"THEME": args.theme})
    )
    as_tex = {
        "TITLE": tex_escape(args.title),
        "NAME": tex_escape(person["name"]),
        "AFFILIATION": tex_escape(person["affiliation"]),
    }
    scenes = (template / f"scenes-{args.theme}.js").read_text()
    (out / "scenes.js").write_text(fill(scenes, as_tex))

    vendor = out / "vendor"
    if args.vendor_from:
        vendor_from_node_modules(vendor, args.vendor_from)
    else:
        vendor_from_registry(vendor)
    print(f"deck written to {out} ({args.theme} theme)")
    print(f"preview: python -m http.server --directory {out} 8000")


if __name__ == "__main__":
    main()
