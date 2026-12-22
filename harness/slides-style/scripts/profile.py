#!/usr/bin/env python3
"""Find the slides profile: the author's private one, or the public example.

    python3 profile.py          # where everything is, then the profile
    python3 profile.py --json   # the same, as JSON

The skills in this repository are general purpose; what belongs to one
author (name line, email, affiliation, closing formula, logos, headshots,
hero images, the Claude Slides template deck) lives in a private profile
outside it, in its ``slides/`` folder. Lookup order:

1. ``$RESEARCH_HARNESS_PROFILE/slides/`` (default
   ``~/.research-harness/profile/slides/``), set up by
   ``scripts/install.sh --profile <dir|git-url>``;
2. this skill's ``assets/profile.example.json``, a placeholder profile, with
   the placeholder template in ``assets/claude-slides-template/``.

The assets folder is ``$SLIDES_STYLE_ASSETS`` if set, else ``assets/`` in
the private profile, else ``~/.config/slides-style/assets/`` (where older
versions kept it), else none.
"""

import argparse
import json
import os
import pathlib
import sys
import typing

SKILL = pathlib.Path(__file__).resolve().parents[1]
EXAMPLE = SKILL / "assets" / "profile.example.json"
PUBLIC_TEMPLATE = SKILL / "assets" / "claude-slides-template"
LEGACY_ASSETS = pathlib.Path.home() / ".config" / "slides-style" / "assets"


def shared_profile() -> pathlib.Path:
    """Returns the shared private profile's root (it may not exist)."""
    root = os.environ.get("RESEARCH_HARNESS_PROFILE", "").strip()
    if root:
        return pathlib.Path(root).expanduser()
    return pathlib.Path.home() / ".research-harness" / "profile"


def resolve() -> dict[str, typing.Any]:
    """Locates the profile, its template backup and its assets folder.

    Returns:
        ``source`` ("private" or "example"), the ``profile`` file, the
        ``slides_dir`` it came from, the ``template_backup`` folder, the
        ``assets`` folder (or None) and the profile's ``values``.
    """
    private = shared_profile() / "slides"
    if (private / "profile.json").is_file():
        source, slides_dir = "private", private
        profile = private / "profile.json"
    else:
        source, slides_dir, profile = "example", SKILL / "assets", EXAMPLE
    values = json.loads(profile.read_text(encoding="utf-8"))
    template = slides_dir / "claude-slides-template"
    if not template.is_dir():
        template = PUBLIC_TEMPLATE
    override = os.environ.get("SLIDES_STYLE_ASSETS", "").strip()
    candidates = [pathlib.Path(override).expanduser()] if override else []
    if source == "private":
        candidates.append(private / "assets")
    candidates.append(LEGACY_ASSETS)
    assets = next((c for c in candidates if c.is_dir()), None)
    return {
        "source": source,
        "profile": str(profile),
        "slides_dir": str(slides_dir),
        "template_backup": str(template),
        "assets": str(assets) if assets else None,
        "values": values,
    }


def main() -> None:
    """Prints where the profile and its files are, then its values."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    found = resolve()
    if args.json:
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return
    for key in ("source", "profile", "template_backup", "assets"):
        print(f"{key + ':':17s}{found[key]}")
    if found["source"] == "example":
        print(
            "note:            no private profile; placeholders (Ada Example)"
            " stand in. Set one up with scripts/install.sh --profile",
            file=sys.stderr,
        )
    print(json.dumps(found["values"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
