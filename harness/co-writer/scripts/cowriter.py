#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""co-writer's store: one log format, one location, whichever agent writes.

Every rewrite co-writer delivers is recorded here, and every edit the author
later makes to that text is found here. The store lives outside every
repository, at ``$CO_WRITER_HOME`` (default ``~/.co-writer``), so the
location never depends on the agent's working directory::

    ~/.co-writer/
    ├── profile/                     the personal voice (or a symlink to a
    │   ├── core/                    private repo): what holds in every genre
    │   └── genres/<genre>/          one overlay per genre (paper, tutorial,
    │                                blog, grant, book, or one the author adds)
    ├── rendered/<genre>.md          core + overlay, the file a writer reads
    ├── documents.json               document id -> root, files -> genre
    ├── documents/<doc>/log/         YYYY-MM-DD-NN.md, one per rewrite
    ├── documents/<doc>/snapshots/   each file as found at each harvest
    ├── pairs.jsonl                  draft -> delivered -> accepted
    ├── pairs.md                     the same, readable, newest first
    ├── packets/<stamp>-<genre>/     what the next digest of a genre reads
    ├── proposals/                   what a digest proposes; the author rules
    └── state.json                   harvest cache, digest bookkeeping

Each layer directory holds ``voice-profile.md``, ``counterexamples.md`` and
``lexicon.json`` (and, where the author has them, ``extraction-report.md`` and
``interview.md``). The genres the engine knows, with their slots, registers
and routing signals, are in ``references/genres.json``; a profile adds or
extends one with ``genres/<genre>/genre.json``.

Subcommands::

    cowriter.py init     [--link DIR] [--genre G]
    cowriter.py profile  [--genre G] [--render] [--json]
    cowriter.py route    --file F [--set GENRE[/REGISTER]] [--json]
    cowriter.py log      --file F --agent A --slot S [--genre G] [--register R]
                         --input IN --output OUT [--note ..] [--unsure ..]
    cowriter.py session  --file F --agent A --asked .. --produced .. --wrong ..
    cowriter.py harvest  [--doc D] [--rebuild] [--add FILE]
    cowriter.py status   [--brief]
    cowriter.py doc      DOC [--evidence full|weak] [--note TEXT]
    cowriter.py packet   [--genre G]
    cowriter.py file     PACKET
    cowriter.py migrate  DIR [DIR ...]
    cowriter.py migrate-profile [--dry-run]

``log`` and ``session`` are the only way an entry is written; agents call
them instead of writing the file. ``route`` says which genre a file belongs
to and records the author's answer when the signals are weak. ``harvest``
reads the co-writer logs, each document's git history, the Claude Code
transcripts under ``~/.claude/projects``, the Codex rollouts under
``$CODEX_HOME`` (default ``~/.codex``) and the Antigravity conversations
under ``~/.gemini/antigravity`` (SQLite with protobuf payloads, decoded
without a schema), and joins them, file by file and in each file's own
format (LaTeX, Markdown/MyST, py:percent, Jupyter), into records of what the
author wrote, what an agent delivered, and what the author kept. ``packet``
collects the records a digest has not yet seen, one packet per genre, and
``file`` records the proposal the digest wrote from them.

Standard library only.
"""

from __future__ import annotations

import argparse
import ast
import bisect
from collections.abc import Iterable, Iterator, Sequence
import dataclasses
import datetime
import difflib
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
from typing import Any

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
TEMPLATES_DIR = SKILL_DIR / "references" / "templates"
CLAUDE_PROJECTS = pathlib.Path.home() / ".claude" / "projects"
CODEX_HOME = pathlib.Path(
    os.environ.get("CODEX_HOME", pathlib.Path.home() / ".codex")
).expanduser()
ANTIGRAVITY_CONVERSATIONS = (
    pathlib.Path.home() / ".gemini" / "antigravity" / "conversations"
)

GENRES_FILE = SKILL_DIR / "references" / "genres.json"
LAYER_FILES = ("voice-profile.md", "counterexamples.md", "lexicon.json")
# Files the harvester and the router read as documents. A .tex anywhere in a
# document's repository counts; any other suffix only for a registered file,
# so a repository's code is never read as prose.
DOC_SUFFIXES = (
    ".tex",
    ".md",
    ".markdown",
    ".qmd",
    ".rst",
    ".mdx",
    ".txt",
    ".py",
    ".ipynb",
)
_DOC_EXT = r"(?:tex|md|markdown|qmd|rst|mdx|txt|py|ipynb)"
_DOC_PATH = re.compile(r"([\w./~+-]+\." + _DOC_EXT + r")\b")
AGENTS = ("claude-code", "codex", "antigravity", "other")
FRONTMATTER_KEYS = (
    "id",
    "date",
    "agent",
    "profile_version",
    "core_version",
    "document",
    "file",
    "genre",
    "slot",
    "register",
    "cold_read",
    "session",
    "legacy",
)

# A unit shorter than this many words is markup or a heading, not prose.
MIN_WORDS = 12
# Word-level similarity above which two units are the same paragraph.
SAME_PARAGRAPH = 0.55
# Similarity above which a unit is the same text, give or take whitespace.
IDENTICAL = 0.995
# Similarity above which an observed unit is taken to be an agent's text.
AGENT_TEXT = 0.98
# Loosest similarity at which an earlier unit counts as the author's draft.
DRAFT_MATCH = 0.3
# Similarity above which an earlier unit is an agent's, so not a draft.
DRAFT_AGENT = 0.9


# ---------------------------------------------------------------------------
# Store paths and the document registry.
# ---------------------------------------------------------------------------


# The folder that holds co-writer's layers inside a profile shared with other
# skills (one folder per skill: co-writer/, slides/, ...).
SHARED_PROFILE_FOLDER = "co-writer"


def store_home() -> pathlib.Path:
    """Returns the store root, creating it if needed."""
    home = pathlib.Path(
        os.environ.get("CO_WRITER_HOME", pathlib.Path.home() / ".co-writer")
    ).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    return home


def transcript_homes() -> list[pathlib.Path]:
    """Returns the extra folders whose agent transcripts harvest also reads.

    Each is laid out like a home directory (``.claude/projects``,
    ``.codex/sessions``, ``.gemini/antigravity/conversations``): for example
    an unpacked export of another machine. They are listed in the store's
    ``transcript-homes.json`` and added with ``cowriter.py homes --add``.
    """
    listed = _read_json(store_home() / "transcript-homes.json", [])
    return [pathlib.Path(entry["path"]) for entry in listed]


def _transcript_dirs(kind: str) -> list[pathlib.Path]:
    """Returns this machine's transcript folder of ``kind``, then the extras.

    Args:
        kind: ``claude`` (projects), ``codex`` (a Codex home) or
            ``antigravity`` (conversations).
    """
    local = {
        "claude": CLAUDE_PROJECTS,
        "codex": CODEX_HOME,
        "antigravity": ANTIGRAVITY_CONVERSATIONS,
    }[kind]
    relative = {
        "claude": pathlib.Path(".claude", "projects"),
        "codex": pathlib.Path(".codex"),
        "antigravity": pathlib.Path(".gemini", "antigravity", "conversations"),
    }[kind]
    return [local, *(home / relative for home in transcript_homes())]


def _read_json(path: pathlib.Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: pathlib.Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    tmp.replace(path)


def git_root(path: pathlib.Path) -> pathlib.Path | None:
    """Returns the root of the git repository holding ``path``, if any."""
    result = subprocess.run(
        ["git", "-C", str(path.parent), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return pathlib.Path(result.stdout.strip())


def load_registry() -> dict[str, Any]:
    """Returns ``documents.json``, migrating a version-1 store on first use.

    Version 1 kept ``papers.json`` (files as a list) and ``papers/<id>/``.
    Version 2 keeps ``documents.json``, whose ``files`` maps each relative
    path to its ``genre``, ``register`` and how the genre was decided
    (``source``: ``author``, ``registry`` or ``inferred``), and
    ``documents/<id>/``. Old files are routed once, by their signals.
    """
    home = store_home()
    path = home / "documents.json"
    if path.exists():
        return _read_json(path, {})
    old = home / "papers.json"
    registry: dict[str, Any] = {}
    if old.exists():
        for doc, info in _read_json(old, {}).items():
            root = pathlib.Path(info.get("root", "."))
            files = {}
            for relative in info.get("files") or []:
                found = route(root / relative, use_registry=False)
                files[relative] = {
                    "genre": found["genre"],
                    "register": found["register"],
                    "source": "inferred",
                }
            registry[doc] = {"root": str(root), "files": files}
        if (home / "papers").is_dir() and not (home / "documents").exists():
            (home / "papers").rename(home / "documents")
        old.rename(home / "papers.json.v1")
    _write_json(path, registry)
    return registry


def save_registry(registry: dict[str, Any]) -> None:
    """Writes ``documents.json``."""
    _write_json(store_home() / "documents.json", registry)


def register_document(
    path: pathlib.Path,
    doc: str | None = None,
    genre: str | None = None,
    register: str | None = None,
) -> tuple[str, str, dict[str, Any]]:
    """Records the document a file belongs to, and the file's genre.

    The document id is the name of the git repository holding the file (for
    example ``my-paper``), so it is the same from any working directory. A
    file seen for the first time is routed; an explicit ``genre`` (the
    author's word) replaces whatever was recorded.

    Args:
        path: The file, absolute or relative to the cwd.
        doc: An explicit document id, overriding the repository name.
        genre: The genre, when the author or the caller knows it.
        register: The register within the genre.

    Returns:
        The document id, the file's path relative to the document root, and
        the file's registry entry (``genre``, ``register``, ``source``).
    """
    path = path.expanduser().resolve()
    root = git_root(path) or path.parent
    if doc is None:
        doc = root.name
    registry = load_registry()
    entry = registry.setdefault(doc, {"root": str(root), "files": {}})
    entry["root"] = str(root)
    relative = str(path.relative_to(root)) if path.is_relative_to(root) else ""
    key = relative or "-"
    info = entry["files"].get(key)
    if info is None:
        found = route(path, use_registry=False)
        info = {
            "genre": found["genre"],
            "register": found["register"],
            "source": "inferred",
        }
    if genre:
        info["genre"], info["source"] = genre, "author"
        if not register:
            info["register"] = genre_spec(genre).get("default_register", "")
    if register:
        info["register"] = register
    entry["files"][key] = info
    save_registry(registry)
    return doc, relative, info


def document_dir(doc: str) -> pathlib.Path:
    """Returns ``documents/<doc>`` in the store, creating its subdirectories."""
    load_registry()  # Moves a version-1 papers/ directory into place.
    base = store_home() / "documents" / doc
    for sub in ("log", "snapshots"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


# ---------------------------------------------------------------------------
# Genres and routing.
# ---------------------------------------------------------------------------


def load_genres() -> dict[str, dict[str, Any]]:
    """Returns every genre: the engine's, extended by the profile's own.

    A profile's ``genres/<genre>/genre.json`` adds a genre or extends one:
    its lists are appended to the engine's, its other fields replace them.
    A genre directory without one is a genre with the generic defaults.
    """
    genres = {
        name: spec
        for name, spec in _read_json(GENRES_FILE, {}).items()
        if not name.startswith("_")
    }
    base = profile_dir() / "genres"
    if base.is_dir():
        for directory in sorted(p for p in base.iterdir() if p.is_dir()):
            spec = genres.setdefault(
                directory.name,
                {
                    "title": directory.name,
                    "registers": ["default"],
                    "default_register": "default",
                    "slots": ["mixed"],
                    "signals": {},
                },
            )
            extra = _read_json(directory / "genre.json", {})
            for field, value in extra.items():
                if isinstance(value, list) and isinstance(
                    spec.get(field), list
                ):
                    spec[field] = [
                        *spec[field],
                        *(v for v in value if v not in spec[field]),
                    ]
                else:
                    spec[field] = value
    return genres


def genre_spec(genre: str) -> dict[str, Any]:
    """Returns one genre's spec; exits if no such genre exists."""
    genres = load_genres()
    if genre not in genres:
        raise SystemExit(
            f"unknown genre {genre!r}; known: {', '.join(sorted(genres))}. "
            f"Add one with: cowriter.py init --genre {genre}"
        )
    return genres[genre]


def _read_head(path: pathlib.Path, limit: int = 200_000) -> str:
    """Returns the start of a file's text; a notebook's cells, joined."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""
    if path.suffix == ".ipynb":
        text = "\n\n".join(
            _notebook_cells(text, "markdown") + _notebook_cells(text, "code")
        )
    return text


# A notebook or py:percent script with fewer prose words than this is
# probably analysis code (the author writes every script in py:percent),
# so its route is never more than ``low``: the author is asked.
ROUTE_MIN_PROSE_WORDS = 150


def _prose_words(path: pathlib.Path, head: str) -> int | None:
    """Returns the prose words of a notebook or script, else None."""
    if path.suffix == ".ipynb":
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return 0
        prose = _markdown_prose("\n\n".join(_notebook_cells(raw, "markdown")))
    elif path.suffix == ".py":
        prose = prose_of(head, "py")
    else:
        return None
    return len(re.findall(r"[A-Za-z]+", prose))


def route(path: pathlib.Path, use_registry: bool = True) -> dict[str, Any]:
    """Decides which genre a file is, and how sure that is.

    The author's word, recorded in the registry, wins. Otherwise every
    genre's signals (``references/genres.json``) are scored against the
    file's suffix, its path inside its repository and its text; the best
    score wins. ``confidence`` is ``high`` when the winner leads by four
    points or more and scores at least five, ``medium`` when it leads at
    all, and ``low`` on a tie or with no signal at all, or for a notebook
    or script with under ``ROUTE_MIN_PROSE_WORDS`` words of prose (an
    analysis script in py:percent is not a tutorial). An agent asks the
    author on ``low`` and ``medium`` and records the answer with
    ``route --set``.

    Args:
        path: The file.
        use_registry: Whether a recorded genre for the file wins.

    Returns:
        ``genre``, ``register``, ``confidence``, ``source`` (``registry`` or
        ``signals``), ``reasons`` (the signals that fired) and ``scores``.
    """
    path = path.expanduser().resolve()
    root = git_root(path) or path.parent
    relative = (
        str(path.relative_to(root)) if path.is_relative_to(root) else path.name
    )
    if use_registry:
        for doc, info in load_registry().items():
            if pathlib.Path(info.get("root", "")) == root:
                entry = info.get("files", {}).get(relative)
                if entry and entry.get("genre"):
                    return {
                        "genre": entry["genre"],
                        "register": entry.get("register", ""),
                        "confidence": "high",
                        "source": "registry",
                        "document": doc,
                        "reasons": [
                            f"recorded for {doc}:{relative} "
                            f"({entry.get('source', 'author')})"
                        ],
                        "scores": {},
                    }
    text = _read_head(path) if path.is_file() else ""
    scores: dict[str, int] = {}
    reasons: dict[str, list[str]] = {}
    for name, spec in load_genres().items():
        signals = spec.get("signals", {})
        score, fired = 0, []
        weight = signals.get("suffixes", {}).get(path.suffix)
        if weight:
            score += weight
            fired.append(f"suffix {path.suffix} (+{weight})")
        for pattern, weight in signals.get("path", {}).items():
            if re.search(pattern, relative):
                score += weight
                fired.append(f"path ~ {pattern} (+{weight})")
        for pattern, weight in signals.get("text", {}).items():
            if text and re.search(pattern, text, re.M):
                score += weight
                fired.append(f"text ~ {pattern} (+{weight})")
        scores[name], reasons[name] = score, fired
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, top = ranked[0] if ranked else ("paper", 0)
    runner = ranked[1][1] if len(ranked) > 1 else 0
    if top == 0 or top == runner:
        confidence = "low"
    elif top - runner >= 4 and top >= 5:
        confidence = "high"
    else:
        confidence = "medium"
    words = _prose_words(path, text) if path.is_file() else None
    if words is not None and words < ROUTE_MIN_PROSE_WORDS:
        confidence = "low"
        reasons.setdefault(best, []).append(
            f"only {words} words of prose: probably analysis code"
        )
    if top == 0:
        best = (
            "paper"
            if path.suffix == ".tex"
            else "tutorial"
            if path.suffix in (".ipynb", ".py")
            else best
        )
    spec = load_genres().get(best, {})
    return {
        "genre": best,
        "register": spec.get("register_by_suffix", {}).get(
            path.suffix, spec.get("default_register", "")
        ),
        "confidence": confidence,
        "source": "signals",
        "document": "",
        "reasons": reasons.get(best, []),
        "scores": scores,
    }


# ---------------------------------------------------------------------------
# The profile: a core and one overlay per genre.
# ---------------------------------------------------------------------------


def profile_dir(create: bool = False) -> pathlib.Path:
    """Returns the active personal profile directory.

    Resolution order: ``$CO_WRITER_PROFILE_DIR`` if set and non-empty, else
    ``<store_home>/profile``. When that directory is a shared profile for
    several skills (it holds a ``co-writer/`` folder, as the author's private
    research-harness-profile repository does), the profile is that folder.

    Args:
        create: Whether to create the directory if it does not yet exist.

    Returns:
        The profile directory path.
    """
    override = os.environ.get("CO_WRITER_PROFILE_DIR", "").strip()
    target = (
        pathlib.Path(override).expanduser()
        if override
        else store_home() / "profile"
    )
    if (target / SHARED_PROFILE_FOLDER).is_dir():
        target = target / SHARED_PROFILE_FOLDER
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def is_linked(path: pathlib.Path) -> bool:
    """Whether ``path`` reaches its directory through a symlink.

    True for a symlinked profile and for the ``co-writer/`` folder of a
    symlinked shared profile.
    """
    return path.exists() and path.resolve() != path.absolute()


def is_legacy_profile() -> bool:
    """Whether the profile is the version-1 flat layout (one paper profile)."""
    pdir = profile_dir()
    return (pdir / "voice-profile.md").is_file() and not (
        pdir / "core"
    ).is_dir()


def layer_dir(genre: str | None = None) -> pathlib.Path:
    """Returns ``<profile>/core`` or ``<profile>/genres/<genre>``."""
    pdir = profile_dir()
    if is_legacy_profile():
        # Read-only compatibility: a flat profile is the paper overlay.
        return pdir if genre == "paper" else pdir / "core"
    return pdir / "core" if genre is None else pdir / "genres" / genre


def _template(name: str, genre: str | None) -> pathlib.Path:
    if name == "voice-profile.md":
        if genre is None:
            return TEMPLATES_DIR / "core.md"
        specific = TEMPLATES_DIR / "genres" / f"{genre}.md"
        return (
            specific
            if specific.exists()
            else TEMPLATES_DIR / "genres" / "generic.md"
        )
    return TEMPLATES_DIR / name


def _template_text(name: str, genre: str | None) -> str:
    text = _template(name, genre).read_text(encoding="utf-8")
    if genre and _template(name, genre).name == "generic.md":
        title = load_genres().get(genre, {}).get("title", genre)
        text = text.replace("GENRE_TITLE", title).replace("GENRE", genre)
    return text


def layer_file(name: str, genre: str | None = None) -> pathlib.Path:
    """Returns a layer's file, or the starter template when it has none.

    Args:
        name: ``voice-profile.md``, ``counterexamples.md`` or ``lexicon.json``.
        genre: The genre, or None for the core.

    Returns:
        The file in the active profile if it exists, else the template.
    """
    active = layer_dir(genre) / name
    return active if active.exists() else _template(name, genre)


def layer_text(name: str, genre: str | None = None) -> str:
    """Returns a layer file's text, the starter's when the layer has none."""
    active = layer_dir(genre) / name
    if active.exists():
        return active.read_text(encoding="utf-8")
    return _template_text(name, genre)


def layer_version(genre: str | None = None) -> str:
    """Returns the Version field at the top of a layer's voice-profile.md."""
    match = re.search(
        r"\*\*Version:\*\*\s*([0-9][^\s·]*)",
        layer_text("voice-profile.md", genre),
    )
    return match.group(1) if match else "unknown"


def profile_version(genre: str | None = None) -> str:
    """Returns the version a delivery is logged against.

    ``<genre version>`` for a genre (the core's is logged beside it as
    ``core_version``), or the core's when no genre is given.
    """
    return layer_version(genre)


def init_profile(
    link: pathlib.Path | None = None, genre: str | None = None
) -> pathlib.Path:
    """Initializes the profile from starter templates, or links a voice repo.

    Without ``genre``, creates the core and an overlay for every genre the
    engine knows, keeping any file that already exists. With ``genre``,
    creates that genre's overlay only; an unknown name becomes a new genre
    with the generic starter and a ``genre.json`` to edit.

    Args:
        link: Optional directory (for example a private git repository) to
            symlink at ``<store_home>/profile``.
        genre: One genre to initialize.

    Returns:
        The active profile directory path.
    """
    if link is not None:
        source = link.expanduser().resolve()
        if not source.is_dir():
            raise SystemExit(f"init: --link target is not a directory: {link}")
        target = store_home() / "profile"
        if target.is_symlink():
            target.unlink()
        elif target.exists():
            raise SystemExit(
                f"init: {target} already exists as a directory; move or remove "
                "it before using --link"
            )
        target.symlink_to(source)
        return target
    if is_legacy_profile():
        raise SystemExit(
            "init: this profile has the version-1 flat layout; run "
            "`cowriter.py migrate-profile` first"
        )
    target = profile_dir(create=True)
    known = {
        name for name in _read_json(GENRES_FILE, {}) if not name.startswith("_")
    }
    layers: list[str | None] = [genre] if genre else [None, *sorted(known)]
    for layer in layers:
        directory = layer_dir(layer)
        directory.mkdir(parents=True, exist_ok=True)
        if (
            layer
            and layer not in known
            and not (directory / "genre.json").exists()
        ):
            _write_json(
                directory / "genre.json",
                {
                    "title": layer,
                    "registers": ["default"],
                    "default_register": "default",
                    "slots": ["mixed"],
                    "signals": {"suffixes": {}, "path": {}, "text": {}},
                },
            )
        for name in LAYER_FILES:
            dest = directory / name
            if not dest.exists():
                dest.write_text(_template_text(name, layer), encoding="utf-8")
    return target


def render_profile(genre: str) -> tuple[pathlib.Path, pathlib.Path]:
    """Writes the file a writer reads for ``genre``: core, then the overlay.

    Returns:
        The rendered voice profile and the rendered counterexamples, under
        ``<store_home>/rendered/``. Both are regenerated on every call and
        never edited; the review edits the layers.
    """
    genre_spec(genre)
    out = store_home() / "rendered"
    out.mkdir(exist_ok=True)
    core_v, genre_v = layer_version(None), layer_version(genre)
    head = (
        f"<!-- Rendered by cowriter.py profile --genre {genre} --render from "
        f"{layer_file('voice-profile.md', None)} (core {core_v}) and "
        f"{layer_file('voice-profile.md', genre)} ({genre} {genre_v}). Do not "
        "edit; edit the layers. -->\n\n"
        f"# Rendered voice profile — {genre} "
        f"(core {core_v} + {genre} {genre_v})\n\n"
        "Read all of it. Part I is the core and holds in every genre; Part II "
        f'is the `{genre}` overlay. Where Part II\'s "Overrides core" names a '
        "core rule, Part II wins for that rule; everywhere else both apply. "
        "Specimens in Part II outrank every rule in either part.\n\n"
    )
    voice = (
        head
        + "# Part I — core\n\n"
        + _demote(layer_text("voice-profile.md", None))
        + f"\n\n# Part II — genre: {genre}\n\n"
        + _demote(layer_text("voice-profile.md", genre))
    )
    counter = (
        f"# Rendered counterexamples — {genre}\n\n# Part I — core\n\n"
        + _demote(layer_text("counterexamples.md", None))
        + f"\n\n# Part II — genre: {genre}\n\n"
        + _demote(layer_text("counterexamples.md", genre))
    )
    voice_path = out / f"{genre}.md"
    counter_path = out / f"{genre}-counterexamples.md"
    voice_path.write_text(voice, encoding="utf-8")
    counter_path.write_text(counter, encoding="utf-8")
    return voice_path, counter_path


def _demote(markdown: str) -> str:
    """Pushes every heading down one level, so a layer nests under its Part."""
    return re.sub(r"^(#{1,5}) ", r"#\1 ", markdown, flags=re.M)


def migrate_profile(dry_run: bool = False) -> list[str]:
    """Moves a version-1 flat profile into ``genres/paper/`` under a core.

    The flat profile was the paper profile, so its files move whole into the
    paper overlay; the core and the other overlays start from the starters.
    Nothing is split here: what in the paper profile holds in every genre
    moves to the core only when the author rules on it ("co-writer review").
    In a git repository the moves are ``git mv``, so history follows; nothing
    is committed.

    Returns:
        The actions taken (or, with ``dry_run``, that would be).
    """
    pdir = profile_dir()
    if not is_legacy_profile():
        return ["profile already has the version-2 layout; nothing to do"]
    real = pdir.resolve()
    in_git = (real / ".git").exists()
    actions = []
    paper = real / "genres" / "paper"
    names = [
        p.name
        for p in sorted(real.iterdir())
        if p.is_file()
        and p.suffix in (".md", ".json")
        and p.name != "README.md"
    ]
    for name in names:
        actions.append(f"move {name} -> genres/paper/{name}")
        if dry_run:
            continue
        paper.mkdir(parents=True, exist_ok=True)
        if (
            in_git
            and subprocess.run(
                ["git", "-C", str(real), "ls-files", "--error-unmatch", name],
                capture_output=True,
                check=False,
            ).returncode
            == 0
        ):
            subprocess.run(
                ["git", "-C", str(real), "mv", name, f"genres/paper/{name}"],
                check=True,
            )
        else:
            (real / name).rename(paper / name)
    actions.append("create core/ and the other genre overlays from starters")
    if not dry_run:
        init_profile()
    return actions


# ---------------------------------------------------------------------------
# Log entries.
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class Entry:
    """One file in ``documents/<doc>/log/``.

    Attributes:
        meta: Frontmatter fields, keys from FRONTMATTER_KEYS.
        sections: Body sections by title (Input, Output, Note, Unsure), in
            the order they are written.
        path: Where the entry is stored, once written or read.
    """

    meta: dict[str, str]
    sections: dict[str, str]
    path: pathlib.Path | None = None

    def render(self) -> str:
        """Returns the entry as the text of its file."""
        lines = ["---"]
        lines += [
            f"{key}: {self.meta[key]}"
            for key in FRONTMATTER_KEYS
            if self.meta.get(key)
        ]
        lines.append("---")
        for title in ("Input", "Output", "Note", "Unsure"):
            body = self.sections.get(title, "").strip("\n")
            if body.strip():
                lines += [f"## {title}", body]
        return "\n".join(lines) + "\n"


def parse_entry(path: pathlib.Path) -> Entry | None:
    """Reads a log entry, in the canonical or any legacy layout.

    Args:
        path: The markdown file.

    Returns:
        The entry, or None if the file has no frontmatter.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.match(r"---\s*\n(.*?)\n---\s*\n", text, flags=re.DOTALL)
    if not match:
        return None
    meta = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip()
    sections = {}
    pattern = r"^##\s+(\w+)\s*\n(.*?)(?=^##\s+\w+\s*$|\Z)"
    for title, body in re.findall(pattern, text[match.end() :], re.S | re.M):
        sections[title.capitalize()] = body.rstrip("\n")
    if "paper" in meta:  # Version-1 entries name the document "paper".
        meta.setdefault("document", meta.pop("paper"))
    if not meta.get("genre"):  # Version-1 entries: a paper unless recorded.
        meta["genre"] = _recorded_genre(
            meta.get("document", ""), meta.get("file", "")
        )
    return Entry(meta, sections, path)


def _recorded_genre(doc: str, relative: str) -> str:
    """Returns the genre on record for a document's file, else ``paper``.

    A file on record wins; then the document's own default genre (set with
    ``cowriter.py doc D --genre G``, for inline entries); then the single
    genre all its files share.
    """
    info = load_registry().get(doc, {})
    files = info.get("files", {})
    if relative in files:
        return files[relative].get("genre", "paper")
    if info.get("genre"):
        return info["genre"]
    genres = {meta.get("genre") for meta in files.values()} - {None}
    return genres.pop() if len(genres) == 1 else "paper"


def _next_entry_path(log_dir: pathlib.Path, day: str) -> pathlib.Path:
    taken = {
        int(m.group(1))
        for p in log_dir.glob(f"{day}-*.md")
        if (m := re.fullmatch(rf"{day}-(\d+)\.md", p.name))
    }
    number = max(taken, default=0) + 1
    return log_dir / f"{day}-{number:02d}.md"


def write_entry(doc: str, entry: Entry) -> pathlib.Path:
    """Stores an entry under the next free number of its day.

    Args:
        doc: The document id.
        entry: The entry; ``meta["date"]`` is an ISO timestamp.

    Returns:
        The path written.
    """
    log_dir = document_dir(doc) / "log"
    path = _next_entry_path(log_dir, entry.meta["date"][:10])
    entry.meta["id"] = path.stem
    entry.meta["document"] = doc
    with path.open("x", encoding="utf-8") as f:
        f.write(entry.render())
    entry.path = path
    return path


def _read_text_arg(value: str) -> str:
    """Reads ``-`` as stdin, an existing path as its file, else the string."""
    if value == "-":
        return sys.stdin.read()
    candidate = pathlib.Path(value).expanduser()
    if len(value) < 4096 and candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return value


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="minutes")


def _resolve_genre(
    args: argparse.Namespace, path: pathlib.Path | None
) -> tuple[str, str, str]:
    """Returns (document, relative file, genre) for a log or session call.

    With a file, the file is registered and its recorded or routed genre is
    used unless ``--genre`` says otherwise (``--genre`` also records it).
    Inline (``--doc`` alone), ``--genre`` is required unless the document
    has a single genre on record.
    """
    if path is not None:
        doc, relative, info = register_document(
            path, args.doc, args.genre, getattr(args, "register", None) or None
        )
        return doc, relative, info["genre"]
    if not args.doc:
        raise SystemExit("give --file FILE, or --doc for inline mode")
    if args.genre:
        genre_spec(args.genre)
        return args.doc, "", args.genre
    entry = load_registry().get(args.doc, {})
    if entry.get("genre"):
        return args.doc, "", entry["genre"]
    files = entry.get("files", {})
    genres = {info.get("genre") for info in files.values()} - {None}
    if len(genres) == 1:
        return args.doc, "", genres.pop()
    raise SystemExit(
        f"inline mode: --genre is required (document {args.doc!r} has "
        f"{sorted(genres) or 'no'} genres on record)"
    )


def _check_choice(genre: str, field: str, value: str) -> None:
    allowed = genre_spec(genre).get(field, [])
    if value and value not in allowed:
        raise SystemExit(
            f"--{field[:-1]} {value!r} is not a {genre} {field[:-1]}; "
            f"choose from: {', '.join(allowed)}"
        )


def command_log(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py log``: one entry per delivered rewrite."""
    path = pathlib.Path(args.file) if args.file else None
    doc, relative, genre = _resolve_genre(args, path)
    _check_choice(genre, "slots", args.slot)
    register = args.register or genre_spec(genre).get("default_register", "")
    _check_choice(genre, "registers", register)
    output = _read_text_arg(args.output)
    if not output.strip():
        raise SystemExit("log: --output is empty; log the delivered text")
    meta = {
        "date": args.date or _now(),
        "agent": args.agent,
        "profile_version": profile_version(genre),
        "core_version": layer_version(None),
        "file": relative,
        "genre": genre,
        "slot": args.slot,
        "register": register,
        "cold_read": args.cold_read,
        "session": args.session_id or "",
    }
    sections = {
        "Input": _read_text_arg(args.input),
        "Output": output,
        "Note": _read_text_arg(args.note) if args.note else "",
        "Unsure": _read_text_arg(args.unsure) if args.unsure else "",
    }
    written = write_entry(doc, Entry(meta, sections))
    if relative:
        # The file as it stands now, before the author edits the delivery;
        # harvest otherwise sees only committed states and its own runs.
        root = pathlib.Path(load_registry()[doc]["root"])
        snapshot(doc, root, relative)
    print(written)
    return 0


def command_session(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py session``: the note that closes a session."""
    path = pathlib.Path(args.file) if args.file else None
    doc, relative, genre = _resolve_genre(args, path)
    if args.register:
        _check_choice(genre, "registers", args.register)
    note = "\n".join(
        (
            f"Asked: {_read_text_arg(args.asked).strip()}",
            f"Produced: {_read_text_arg(args.produced).strip()}",
            f"Said was wrong: {_read_text_arg(args.wrong).strip()}",
        )
    )
    meta = {
        "date": args.date or _now(),
        "agent": args.agent,
        "profile_version": profile_version(genre),
        "core_version": layer_version(None),
        "file": relative,
        "genre": genre,
        "slot": "session",
        "register": args.register,
        "session": args.session_id or "",
    }
    print(write_entry(doc, Entry(meta, {"Note": note})))
    return 0


def command_migrate(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py migrate``: moves old per-repo logs in.

    Each ``DIR`` is a ``.co-writer`` directory from the old layout. Entries
    are renumbered into the store (the old name is kept as ``legacy``), their
    ``file`` field is made relative to the paper's repository, and the
    originals are deleted only after every copy has been written and read
    back.
    """
    moved = []
    for directory in args.dirs:
        base = pathlib.Path(directory).expanduser().resolve()
        for path in sorted((base / "log").glob("*.md")):
            entry = parse_entry(path)
            if entry is None:
                print(f"skip (no frontmatter): {path}")
                continue
            file_field = entry.meta.get("file", "main.tex")
            tex = (base.parent / file_field).resolve()
            doc, relative, info = register_document(tex, args.doc)
            entry.meta["file"] = relative
            entry.meta["genre"] = info["genre"]
            entry.meta["legacy"] = str(path)
            if entry.meta.get("slot") == "session":
                # The old Input and Output, if any, stay beside the new Note.
                entry.sections.update(_legacy_session_note(entry.sections))
            entry.meta.pop("id", None)
            new_path = write_entry(doc, entry)
            if parse_entry(new_path) is None:
                raise SystemExit(f"migrate: could not read back {new_path}")
            moved.append(path)
            print(f"{path} -> {new_path}")
    if args.delete:
        for path in moved:
            path.unlink()
    return 0


def _legacy_session_note(sections: dict[str, str]) -> dict[str, str]:
    """Reshapes an old session note into Asked / Produced / Said was wrong."""
    note = sections.get("Note", "")
    if re.search(r"^Asked:", note, re.M):
        return {"Note": note}
    labels = {
        "asked": r"(?:What was asked|Asked)",
        "produced": r"(?:What was produced|Produced)",
        "wrong": r"(?:What the user said(?: was wrong)?|User said was wrong)",
    }
    found = {}
    for key, label in labels.items():
        match = re.search(
            rf"{label}:\s*(.*?)(?=\n(?:What|Asked|Produced|User)[^\n]*:|\Z)",
            note,
            re.S,
        )
        found[key] = match.group(1).strip() if match else ""
    if not found["asked"] and sections.get("Input"):
        found["asked"] = sections["Input"].strip()
    if not found["produced"] and sections.get("Output"):
        found["produced"] = sections["Output"].strip()
    if not any(found.values()):
        found["wrong"] = note.strip()
    return {
        "Note": "\n".join(
            (
                f"Asked: {found['asked']}",
                f"Produced: {found['produced']}",
                f"Said was wrong: {found['wrong']}",
            )
        )
    }


# ---------------------------------------------------------------------------
# Text units: paragraphs and captions.
# ---------------------------------------------------------------------------

_WORD = re.compile(r"\S+")
_LINE_NUMBER = re.compile(r"^\s*\d+(?::|\t|→) ?", re.M)
_VIEW_FOOTER = re.compile(
    r"\s*The above content (?:does NOT show|shows) the entire file.*\Z", re.S
)


def _clean_view(text: str) -> str:
    """Drops line-number prefixes and the viewer's trailing notice."""
    return _VIEW_FOOTER.sub("", _LINE_NUMBER.sub("", text))


def _strip_comments(text: str) -> str:
    lines = []
    for line in text.splitlines():
        cut = re.search(r"(?<!\\)%", line)
        lines.append(line[: cut.start()] if cut else line)
    return "\n".join(lines)


def _caption_spans(text: str) -> list[tuple[int, int, int]]:
    r"""Returns (start, body start, end) of every \caption{...} in ``text``."""
    spans = []
    for match in re.finditer(r"\\caption(?:\[[^\]]*\])?\{", text):
        depth, i = 1, match.end()
        while i < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        # An unclosed caption runs to the end; mark it by a missing brace.
        spans.append((match.start(), match.end(), i if not depth else i + 1))
    return spans


_FLOAT_MARKUP = re.compile(
    r"\\(?:includegraphics(?:\[[^\]]*\])?\{[^}]*\}|label\{[^}]*\}"
    r"|centering|small|footnotesize|scriptsize|setlength\{[^}]*\}\{[^}]*\})"
)


def _is_prose(unit: str) -> bool:
    words = _WORD.findall(unit)
    if len(words) < MIN_WORDS:
        return False
    alphabetic = sum(1 for w in words if re.fullmatch(r"[A-Za-z,.;:()'-]+", w))
    return alphabetic >= 0.5 * len(words)


def _complete_paragraphs(text: str) -> str:
    """Cuts a fragment back to the paragraphs it holds whole.

    A partial file view or an edit chunk may start or end mid-paragraph;
    what precedes its first blank line and follows its last is dropped.
    """
    first = re.search(r"\n\s*\n", text)
    if first is None:
        return ""
    last = list(re.finditer(r"\n\s*\n", text))[-1]
    return text[first.end() : last.start()]


def file_format(relative: str) -> str:
    """Returns the format a file's prose is read in, from its suffix.

    ``tex``; ``ipynb`` (Jupyter); ``py`` (py:percent, whose markdown cells
    are the prose); ``rst``; or ``md`` (Markdown, MyST, Quarto, MDX, text).
    """
    suffix = pathlib.PurePath(relative).suffix.lower()
    return {".tex": "tex", ".ipynb": "ipynb", ".py": "py", ".rst": "rst"}.get(
        suffix, "md" if suffix else "tex"
    )


def _notebook_cells(text: str, cell_type: str) -> list[str]:
    """Returns the sources of a notebook's cells of one type, or []."""
    try:
        notebook = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return []
    cells = notebook.get("cells", []) if isinstance(notebook, dict) else []
    sources = []
    for cell in cells:
        if isinstance(cell, dict) and cell.get("cell_type") == cell_type:
            source = cell.get("source", "")
            sources.append(
                "".join(source) if isinstance(source, list) else source
            )
    return sources


_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*(\{[\w-]+\})?\s*([\w+-]*)")
# MyST/Quarto directives whose body is prose, not code.
_PROSE_DIRECTIVES = {
    "{note}",
    "{tip}",
    "{warning}",
    "{important}",
    "{caution}",
    "{hint}",
    "{admonition}",
    "{seealso}",
    "{attention}",
    "{danger}",
    "{error}",
    "{margin}",
    "{sidebar}",
    "{topic}",
    "{figure}",
    "{dropdown}",
}


def _markdown_prose(text: str) -> str:
    """Returns Markdown with everything that is not prose blanked out.

    Front matter, fenced code (including MyST ``code-cell`` and math
    blocks), HTML comments, tables, headings, rST directives and their
    indented bodies, and underline rules are replaced by blank lines, so
    they end a paragraph and never join one. Admonition-type directives
    keep their body, which is prose.
    """
    text = re.sub(r"\A---\n.*?\n---\n", "\n", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "\n", text, flags=re.S)
    out: list[str] = []
    fence: str | None = None
    keep_fence = False
    in_directive = False
    for line in text.splitlines():
        match = _FENCE.match(line)
        if fence is None and match:
            fence, keep_fence = (
                match.group(2),
                match.group(3) in _PROSE_DIRECTIVES,
            )
            out.append("")
            continue
        if fence is not None:
            if (
                line.strip().startswith(fence)
                and not line.strip()[len(fence) :].strip()
            ):
                fence = None
                out.append("")
            elif keep_fence and not re.match(r"^:\w[\w-]*:", line.strip()):
                out.append(line)
            else:
                out.append("")
            continue
        if in_directive:
            if line.strip() and not line[:1].isspace():
                in_directive = False
            else:
                out.append("")
                continue
        stripped = line.strip()
        if re.match(r"^\.\. [\w-]+::", stripped):  # rST directive.
            in_directive = True
            out.append("")
            continue
        if stripped.endswith("::") and not stripped.startswith(":"):
            in_directive = True  # rST literal block follows.
            out.append(line.rstrip()[:-1])
            continue
        if (
            stripped.startswith(("#", "|", "$$", "<", ":::"))
            or re.match(r"^:[\w-]+:(\s|$)", stripped)  # Directive options.
            or re.fullmatch(r"[=\-~^*+#`:.'\"]{3,}", stripped)
            or line.startswith("    ")
        ):
            out.append("")
            continue
        out.append(line)
    return "\n".join(out)


def _percent_prose(text: str) -> str:
    """Returns the markdown cells of a py:percent script, as Markdown.

    Code cells are dropped. A fragment with no cell marker is prose only if
    it is all comment lines (the inside of a markdown cell).
    """
    if not re.search(r"^# %%", text, re.M):
        lines = [line for line in text.splitlines() if line.strip()]
        if lines and all(line.lstrip().startswith("#") for line in lines):
            return re.sub(r"^\s*# ?", "", text, flags=re.M)
        return ""
    prose, markdown = [], False
    for line in text.splitlines():
        if line.startswith("# %%"):
            markdown = bool(re.match(r"# %%.*\[(markdown|md)\]", line))
            prose.append("")
            continue
        if markdown:
            prose.append(
                re.sub(r"^# ?", "", line) if line.startswith("#") else ""
            )
    return "\n".join(prose)


def prose_of(text: str, fmt: str) -> str:
    """Returns the prose of a file or fragment in Markdown-like form."""
    if fmt == "ipynb":
        cells = _notebook_cells(text, "markdown")
        if cells or text.lstrip().startswith("{"):
            text = "\n\n".join(cells)
        return _markdown_prose(text)
    if fmt == "py":
        return _markdown_prose(_percent_prose(text))
    return _markdown_prose(text)


def is_whole_file(event: Event, fmt: str) -> bool:
    """Whether an observation or delivery holds a whole file of ``fmt``."""
    if event.partial or event.flag == "chat":
        return False
    if fmt == "tex":
        return "\\begin{document}" in event.text
    if fmt == "ipynb":
        return '"cells"' in event.text
    return not event.source.startswith("log:") and len(event.text.split()) > 200


def text_units(text: str, partial: bool = False, fmt: str = "tex") -> list[str]:
    """Splits a document into the units an author edits.

    LaTeX: comments are dropped; every caption, inside a float or not, is
    its own unit with the float's markup stripped; headings and environment
    boundaries end a paragraph. Other formats: the prose (``prose_of``) is
    split at blank lines; code never becomes a unit. Whitespace is
    collapsed, so two versions of a paragraph compare equal when only line
    breaks differ.

    Args:
        text: The source, a whole file or a fragment.
        partial: The text is a fragment that may begin or end inside a
            paragraph; only the paragraphs it holds whole are returned.
        fmt: The format, from ``file_format``.

    Returns:
        The prose units, in order.
    """
    if fmt != "tex":
        body_text = prose_of(text, fmt)
        if partial and fmt != "ipynb":
            body_text = _complete_paragraphs(body_text)
        cleaned = (" ".join(u.split()) for u in re.split(r"\n\s*\n", body_text))
        return [unit for unit in cleaned if _is_prose(unit)]
    text = _strip_comments(text)
    units: list[str] = []
    pieces, cursor = [], 0
    for start, body, end in _caption_spans(text):
        if text[end - 1 : end] == "}":  # Unclosed: the fragment ends in it.
            units.append(text[body : end - 1])
        pieces.append(text[cursor:start])
        cursor = end
    pieces.append(text[cursor:])
    body_text = "\n\n".join(pieces)
    if partial:
        body_text = _complete_paragraphs(body_text)
    body_text = re.sub(r"\\(?:sub)*section\*?\{[^}]*\}", "\n\n", body_text)
    body_text = re.sub(r"\\(?:begin|end)\{[a-z*]+\}", "\n\n", body_text)
    units.extend(re.split(r"\n\s*\n", body_text))
    cleaned = (" ".join(_FLOAT_MARKUP.sub(" ", u).split()) for u in units)
    return [unit for unit in cleaned if _is_prose(unit)]


def _grams(text: str, size: int = 6) -> set[tuple[str, ...]]:
    words = text.split()
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def _overlaps(unit: str, target: str) -> bool:
    """Whether a unit shares a six-word run with ``target``, or holds it."""
    flat = " ".join(target.split())
    if len(flat.split()) < 6:
        return bool(flat) and flat in unit
    return bool(_grams(unit) & _grams(flat))


def similarity(first: str, second: str) -> float:
    """Returns the word-level SequenceMatcher ratio of two units, in [0, 1]."""
    matcher = difflib.SequenceMatcher(
        None, first.split(), second.split(), autojunk=False
    )
    return matcher.ratio()


def word_diff(before: str, after: str) -> str:
    """Returns ``[-removed-] {+added+}`` word diff of two units."""
    old, new = before.split(), after.split()
    parts = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            parts.append(" ".join(old[i1:i2]))
            continue
        if i2 > i1:
            parts.append(f"[-{' '.join(old[i1:i2])}-]")
        if j2 > j1:
            parts.append(f"{{+{' '.join(new[j1:j2])}+}}")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Events: what was written, delivered or seen, and when.
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class Event:
    """One timestamped piece of text about a document.

    Attributes:
        time: ISO timestamp, local time, to the second.
        kind: ``deliver`` (an agent put this text in or returned it),
            ``observe`` (the file or part of it as it stood), ``paste``
            (text the author typed into the chat), or ``message`` (any
            other author turn, kept for its words).
        text: The text; for observe events, the whole or partial file.
        source: Where it came from, e.g. ``git:1a2b3c4 subject``,
            ``codex:<session>#<line>`` or ``antigravity:<conversation>#<step>``.
        agent: The agent for deliver events, else empty.
        profile_version: For deliveries from a log entry, the version.
        slot: For deliveries from a log entry, its slot.
        before: For an edit, the text it replaced.
        partial: The text may begin or end inside a paragraph.
        flag: ``chat`` for text an agent wrote in the conversation rather
            than the file; ``ai-touched`` for a commit that carries an
            agent's fingerprints although no transcript here produced it.
        file: The file the text belongs to, relative to the document root
            (or as the agent named it), or empty when not tied to one file
            (chat replies, the author's turns, inline log entries).
    """

    time: str
    kind: str
    text: str
    source: str
    agent: str = ""
    profile_version: str = ""
    slot: str = ""
    before: str = ""
    partial: bool = False
    flag: str = ""
    file: str = ""


def _iso(seconds: float) -> str:
    return datetime.datetime.fromtimestamp(seconds).isoformat(
        timespec="seconds"
    )


def _utc_to_local(stamp: str) -> str:
    moment = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return (
        moment.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
    )


def events_from_logs(doc: str) -> Iterator[Event]:
    """Yields each logged Output as a delivery and each Input as a paste."""
    for path in sorted((document_dir(doc) / "log").glob("*.md")):
        entry = parse_entry(path)
        if entry is None or entry.meta.get("slot") == "session":
            continue
        stamp = entry.meta.get("date", path.stem[:10])
        source = f"log:{path.stem}"
        relative = entry.meta.get("file", "")
        output = entry.sections.get("Output", "")
        if output:
            yield Event(
                stamp,
                "deliver",
                output,
                source,
                entry.meta.get("agent", ""),
                entry.meta.get("profile_version", ""),
                entry.meta.get("slot", ""),
                file=relative,
            )
        if entry.sections.get("Input"):
            yield Event(
                stamp, "paste", entry.sections["Input"], source, file=relative
            )


def events_from_git(root: pathlib.Path, relative: str) -> Iterator[Event]:
    """Yields every committed version of a file, and what agents committed.

    Each version is an observation. A commit an agent made (an AI
    co-author trailer, or a subject such as "initial draft from gemini")
    also yields a delivery of the paragraphs it added or changed, so a
    document drafted by an agent elsewhere (Overleaf, another machine)
    still pairs what the agent wrote with what the author later kept.
    """
    listing = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "log",
            "--format=%H%x09%ct%x09%s",
            "--",
            relative,
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    fmt = file_format(relative)
    previous: set[str] = set()
    for line in reversed(listing.splitlines()):
        sha, seconds, subject = line.split("\t", 2)
        shown = subprocess.run(
            ["git", "-C", str(root), "show", f"{sha}:{relative}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if shown.returncode != 0:
            continue
        stamp, source = _iso(int(seconds)), f"git:{sha[:7]} {subject}"
        yield Event(
            stamp,
            "observe",
            shown.stdout,
            source,
            flag=(
                "ai-touched" if _agent_fingerprints(root, sha, relative) else ""
            ),
            file=relative,
        )
        units = text_units(shown.stdout, False, fmt)
        added = [unit for unit in units if unit not in previous]
        previous = set(units)
        if added and _agent_commit(root, sha):
            # A second before the commit: the commit's own version is what
            # the agent left, not what the author accepted of an earlier one.
            yield Event(
                _iso(int(seconds) - 1),
                "deliver",
                _as_format(added, fmt),
                source,
                "git-commit",
                file=relative,
            )


_AGENT_SUBJECT = re.compile(
    r"\b(?:from|by|with|via)\s+(?:gemini|claude|codex|chatgpt|gpt[-\w.]*|"
    r"copilot|antigravity|an?\s+(?:ai|agent|llm))\b",
    re.I,
)


def _agent_commit(root: pathlib.Path, sha: str) -> bool:
    """Whether an agent made the commit: an AI trailer, or says so."""
    message = subprocess.run(
        ["git", "-C", str(root), "show", "-s", "--format=%B", sha],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    subject = message.split("\n", 1)[0]
    return bool(_AI_TRAILERS.search(message) or _AGENT_SUBJECT.search(subject))


def _as_format(units: Sequence[str], fmt: str) -> str:
    """Joins prose units so ``text_units`` in ``fmt`` reads them back."""
    if fmt == "py":
        cells = ("# " + unit for unit in units)
        return "# %% [markdown]\n" + "\n#\n".join(cells) + "\n"
    return "\n\n".join(units)


# Lines an agent adds and an author does not: cite-check's provenance
# comments, banner comments, CUT notes; and latexdiff output files.
_FINGERPRINTS = re.compile(
    r"^\+(?:@comment\{cite-check|\s*%\s*#{10,}|\s*%\s*(?:WARNING|CUT)\b)"
    r"|^\+\+\+ b/\S*_diff\.tex$",
    re.M,
)
_AI_TRAILERS = re.compile(
    r"^(?:Co-Authored-By:.*\b(?:Claude|Codex|Copilot|Gemini|Antigravity|"
    r"Anthropic|OpenAI)\b|Claude-Session:)",
    re.I | re.M,
)


def _agent_fingerprints(
    root: pathlib.Path, sha: str, relative: str = ""
) -> bool:
    """Whether a commit carries AI trailers or agent fingerprints in the file.

    Args:
        root: Repository root path.
        sha: Git commit SHA.
        relative: Optional repo-relative path to scope the patch check so
            unrelated files (such as ``bibliography.bib``) do not taint prose.

    Returns:
        True if the commit message carries an AI co-author/session trailer or
        the file's diff matches ``_FINGERPRINTS``.
    """
    message = subprocess.run(
        ["git", "-C", str(root), "show", "-s", "--format=%B", sha],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    if _AI_TRAILERS.search(message):
        return True
    cmd = ["git", "-C", str(root), "show", "--format=", sha]
    if relative:
        cmd += ["--", relative]
    patch = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return bool(_FINGERPRINTS.search(patch))


def events_from_snapshots(doc: str) -> Iterator[Event]:
    """Yields the working-tree snapshots taken by earlier harvests."""
    for path in sorted((document_dir(doc) / "snapshots").glob("*__*")):
        stamp, safe = path.name.split("__", 1)
        yield Event(
            stamp.replace("_", ":"),
            "observe",
            path.read_text(encoding="utf-8", errors="replace"),
            f"snapshot:{path.name}",
            file=safe.replace("%", "/"),
        )


def snapshot(doc: str, root: pathlib.Path, relative: str) -> Event | None:
    """Stores the working-tree file if it changed since the last snapshot."""
    tex = root / relative
    if not tex.exists():
        return None
    text = tex.read_text(encoding="utf-8", errors="replace")
    safe = relative.replace("/", "%")
    existing = sorted((document_dir(doc) / "snapshots").glob(f"*__{safe}"))
    if existing and existing[-1].read_text(encoding="utf-8") == text:
        return None
    stamp = _iso(tex.stat().st_mtime)
    path = (
        document_dir(doc) / "snapshots" / f"{stamp.replace(':', '_')}__{safe}"
    )
    path.write_text(text, encoding="utf-8")
    return Event(stamp, "observe", text, f"snapshot:{path.name}", file=relative)


# Which files are documents ---------------------------------------------------

# The files each document root registers (relative paths), so a scanner reads
# a non-.tex file only when the author registered it and never mistakes a
# repository's code for prose. Set by harvest before it scans transcripts.
_REGISTERED: dict[str, frozenset[str]] = {}
# Bumped when what a scanner extracts changes, so cached scans are redone.
_SCAN_VERSION = 4


def _scan_key(agent: str, path: pathlib.Path, needle: str) -> str:
    files = hashlib.sha1(
        "\x00".join(sorted(_REGISTERED.get(needle, ()))).encode()
    ).hexdigest()[:8]
    return f"{agent}:v{_SCAN_VERSION}:{files}:{path}:{needle}"


def _doc_target(target: str, needle: str) -> str | None:
    """Returns ``target`` relative to ``needle`` if it is a document file."""
    if not target or not target.startswith(needle):
        return None
    relative = target[len(needle) :].lstrip("/")
    if relative.endswith(".tex") or relative in _REGISTERED.get(needle, ()):
        return relative
    return None


def _doc_mentions(command: str, needle: str) -> list[str]:
    """Returns the document files a shell command names, as it names them."""
    registered = _REGISTERED.get(needle, frozenset())
    found = []
    for token in _DOC_PATH.findall(command):
        token = token.strip("'\"")
        relative = (
            token[len(needle) :].lstrip("/")
            if token.startswith(needle)
            else token
        )
        if relative.endswith(".tex") or any(
            r == relative or r.endswith("/" + relative.lstrip("./"))
            for r in registered
        ):
            found.append(relative)
    return found


# Claude Code ----------------------------------------------------------------


def _claude_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


def _is_author_turn(text: str) -> bool:
    stripped = text.lstrip()
    return bool(stripped) and not stripped.startswith(
        (
            "<",
            "This session is being continued",
            "Another Claude session",
            "Base directory for this skill",
        )
    )


_HEREDOC = re.compile(
    r"cat\s*>+\s*(\S+\." + _DOC_EXT + r")\s*<<-?\s*'?(\w+)'?\n(.*?)\n\2",
    re.S,
)
_PYTHON_HEREDOC = re.compile(
    r"python3?\s+-\s*<<-?\s*'?(\w+)'?\n(.*?)\n\1", re.S
)


def _string_value(node: ast.AST, names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return names.get(node.id)
    return None


def _python_edits(source: str) -> Iterator[tuple[str, str]]:
    """Yields (before, after) for each replacement a Python script makes.

    Found in the ways the agents write them: ``s.replace(old, new)`` with
    literals or names, ``(old, new)`` pairs in a list or tuple, and
    ``old = ...`` / ``new = ...`` assignments. A long string literal that
    is none of these is yielded as ``("", text)``, new text with nothing
    known about what it replaced.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            value = _string_value(node.value, names)
            if isinstance(target, ast.Name) and value is not None:
                names[target.id] = value
    used: set[str] = set()
    for node in ast.walk(tree):
        before: str | None = None
        after: str | None = None
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "replace"
            and len(node.args) >= 2
        ):
            before = _string_value(node.args[0], names)
            after = _string_value(node.args[1], names)
        elif isinstance(node, ast.Tuple) and len(node.elts) == 2:
            before = _string_value(node.elts[0], names)
            after = _string_value(node.elts[1], names)
        if before is not None and after is not None:
            used.update((before, after))
            yield before, after
    olds = [v for k, v in names.items() if k.startswith("old")]
    news = [v for k, v in names.items() if not k.startswith("old")]
    for old, new in zip(olds, news, strict=False):
        if old not in used and new not in used:
            used.update((old, new))
            yield old, new
    for node in ast.walk(tree):
        value = _string_value(node, {})
        if value and value not in used and len(value.split()) >= MIN_WORDS:
            used.add(value)
            yield "", value


# A shell command that changes a file: a script that opens it for writing,
# an in-place editor, a redirect, a copy or move onto it, a patch.
_SHELL_WRITES = re.compile(
    r"open\([^)]*['\"][wa]\+?['\"]|\.write_text\(|\.write\(|\bsed\s+-i"
    r"|\bperl\s+-\w*i|\btee\b|>\s*\S+\." + _DOC_EXT + r"\b"
    r"|\b(?:mv|cp|rsync)\s+\S+\s+\S+\." + _DOC_EXT + r"\b"
    r"|\bgit\s+(?:apply|am|checkout|restore|stash\s+pop)\b|\bpatch\b"
)


def _opaque_writes(
    command: str, mentions: Sequence[str], stamp: str, source: str, agent: str
) -> list[Event]:
    """Marks the files a shell command may have changed out of sight.

    Whatever the command's own text shows (``_bash_tex_edits``), a script
    can change a document in ways no parser follows: dictionaries of
    replacements, ``re.sub``, loops. So every document a writing command
    names gets an ``opaque`` marker, and ``_resolve_opaque`` treats the next
    version of the file seen as the agent's, never as the author's.
    """
    if not mentions or not _SHELL_WRITES.search(command):
        return []
    return [
        Event(stamp, "deliver", "", source, agent, flag="opaque", file=named)
        for named in dict.fromkeys(mentions)
    ]


def _resolve_opaque(events: Sequence[Event]) -> list[Event]:
    """Turns the first sight of a file after an opaque write into a delivery.

    After an agent changed a file by a script, the file as next observed
    (a read, a snapshot, a log entry's input, a commit) holds the agent's
    changes, possibly with nothing of the author's: it is recorded as
    delivered by that agent, so only a later version can count as accepted.
    Partial views after the write are the agent's too; the marker holds
    until a whole view. The markers themselves are dropped.
    """
    out: list[Event] = []
    pending: Event | None = None
    for event in sorted(events, key=lambda e: e.time):
        if event.flag == "opaque":
            pending = event
            continue
        if pending is not None and event.kind == "observe":
            event = dataclasses.replace(
                event,
                kind="deliver",
                agent=pending.agent,
                flag="opaque",
                source=f"{event.source} (after {pending.source})",
            )
            if not event.partial:
                pending = None
        out.append(event)
    return out


def _bash_tex_edits(command: str) -> Iterator[tuple[str, str]]:
    """Yields (before, after) for prose a Bash command writes into a file."""
    for _, body in _PYTHON_HEREDOC.findall(command):
        yield from _python_edits(body)
    for _, _, body in _HEREDOC.findall(command):
        yield "", body


def events_from_claude(
    root: pathlib.Path, cache: dict[str, Any]
) -> Iterator[Event]:
    """Yields the events in every Claude Code session that touches ``root``.

    Sessions are found by content, not by project slug, because the paper is
    usually edited from a parent directory. A file whose size and mtime are
    unchanged since the last harvest is read from ``cache``.

    Args:
        root: The paper's repository root.
        cache: ``state.json``'s per-source cache, updated in place.

    Yields:
        Deliveries (Edit/Write/MultiEdit on a .tex under ``root``, and
        triple-quoted or heredoc text in Bash commands that write one),
        observations (Read results and ``old`` strings), pastes (long author
        turns) and messages (every other author turn).
    """
    needle = str(root)
    sessions = [
        path
        for projects in _transcript_dirs("claude")
        if projects.exists()
        for path in sorted(projects.glob("*/*.jsonl"))
    ]
    for path in sessions:
        key = _scan_key("claude", path, needle)
        stat = path.stat()
        signature = [stat.st_size, int(stat.st_mtime)]
        cached = cache.get(key)
        if cached and cached["signature"] == signature:
            events = [Event(**event) for event in cached["events"]]
        else:
            events = list(_scan_claude_session(path, needle))
            cache[key] = {
                "signature": signature,
                "events": [dataclasses.asdict(e) for e in events],
            }
        yield from events


def _scan_claude_session(path: pathlib.Path, needle: str) -> Iterator[Event]:
    """Yields a session's events, if the session read or wrote the paper."""
    with path.open("rb") as f:
        if needle.encode() not in f.read():
            return
    events: list[Event] = []
    shell = _ClaudeShell()
    with path.open(encoding="utf-8", errors="replace") as f:
        for number, line in enumerate(f):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("timestamp"):
                events.extend(
                    _claude_record(
                        record,
                        needle,
                        f"claude:{path.stem[:8]}#{number}",
                        shell,
                    )
                )
    # A session counts if it read or wrote the paper; its chat is then a
    # source of delivered text the author may paste or retype.
    if any(
        e.kind == "observe" or (e.kind == "deliver" and e.flag != "chat")
        for e in events
    ):
        yield from events


@dataclasses.dataclass
class _ClaudeShell:
    """What a session's transcript implies about its shell, line by line.

    Attributes:
        in_repo: The last ``cd`` went into the paper's repository.
        reads: Tool calls that read a document file and await their
            result, by tool-use id, to (whether the read shows only part of
            the file, the file).
    """

    in_repo: bool = False
    reads: dict[str, tuple[bool, str]] = dataclasses.field(default_factory=dict)


# A Bash command that prints a document: the whole file only for a bare cat.
_BASH_READ = re.compile(
    r"\b(cat|sed|head|tail|awk)\b[^|;&]*\." + _DOC_EXT + r"\b"
)
_BASH_WHOLE = re.compile(
    r"^\s*(?:cd \S+ && )?cat(?: -n)? \S+\." + _DOC_EXT + r"\s*$"
)
_WRITES_FILE = re.compile(r"<<|>\s*\S+\." + _DOC_EXT)


def _claude_record(
    record: dict[str, Any],
    needle: str,
    source: str,
    shell: _ClaudeShell,
) -> Iterator[Event]:
    """Yields the events in one transcript line.

    Args:
        record: One parsed line of a session's JSONL.
        needle: The paper's repository root, as a string.
        source: The source label for the events.
        shell: The session's inferred shell state; updated in place.

    Yields:
        Deliveries, observations, pastes and messages.
    """
    stamp = _utc_to_local(record["timestamp"])
    content = (record.get("message") or {}).get("content")
    pending_reads = shell.reads
    if record.get("type") == "assistant" and isinstance(content, list):
        for block in content:
            if block.get("type") == "text" and block.get("text"):
                yield Event(
                    stamp,
                    "deliver",
                    block["text"],
                    source,
                    "claude-code",
                    flag="chat",
                )
            if block.get("type") != "tool_use":
                continue
            arguments = block.get("input", {})
            command = arguments.get("command", "")
            for directory in re.findall(r"\bcd\s+(\S+)", command):
                shell.in_repo = directory.startswith(needle)
            in_repo = shell.in_repo or str(record.get("cwd", "")).startswith(
                needle
            )
            yield from _claude_tool_use(block, needle, stamp, source, in_repo)
            mentions = _doc_mentions(command, needle) if command else []
            if (
                block.get("name") == "Bash"
                and (in_repo or needle in command)
                and mentions
                and _BASH_READ.search(command)
                and not _WRITES_FILE.search(command)
            ):
                pending_reads[block["id"]] = (
                    not _BASH_WHOLE.match(command),
                    mentions[0] if len(mentions) == 1 else "",
                )
            relative = _doc_target(arguments.get("file_path", ""), needle)
            if block.get("name") == "Read" and relative:
                pending_reads[block["id"]] = (
                    bool(arguments.get("offset") or arguments.get("limit")),
                    relative,
                )
        return
    if record.get("type") != "user":
        return
    if isinstance(content, list):
        for block in content:
            if (
                block.get("type") == "tool_result"
                and block.get("tool_use_id") in pending_reads
            ):
                partial, relative = pending_reads.pop(block["tool_use_id"])
                yield Event(
                    stamp,
                    "observe",
                    _clean_view(_claude_text(block.get("content"))),
                    source,
                    partial=partial,
                    file=relative,
                )
    text = _claude_text(content)
    if _is_author_turn(text):
        kind = "paste" if len(text) > 400 else "message"
        yield Event(stamp, kind, text, source)


def _claude_tool_use(
    block: dict[str, Any],
    needle: str,
    stamp: str,
    source: str,
    in_repo: bool,
) -> Iterator[Event]:
    name, arguments = block.get("name"), block.get("input", {})
    relative = _doc_target(
        arguments.get("file_path") or arguments.get("notebook_path", ""), needle
    )
    if name == "NotebookEdit" and relative:
        new = arguments.get("new_source") or ""
        if new and arguments.get("cell_type", "markdown") == "markdown":
            yield Event(
                stamp,
                "deliver",
                new,
                source,
                "claude-code",
                partial=True,
                file=relative,
            )
        return
    if name in ("Edit", "Write", "MultiEdit") and relative:
        edits = arguments.get("edits") or [arguments]
        for edit in edits:
            new = edit.get("new_string") or edit.get("content") or ""
            if new:
                yield Event(
                    stamp,
                    "deliver",
                    new,
                    source,
                    "claude-code",
                    before=edit.get("old_string", ""),
                    file=relative,
                )
    if name == "Bash":
        command = arguments.get("command", "")
        mentions = _doc_mentions(command, needle)
        if mentions and (in_repo or needle in command):
            for before, after in _bash_tex_edits(command):
                yield Event(
                    stamp,
                    "deliver",
                    after,
                    source,
                    "claude-code",
                    before=before,
                    file=mentions[0] if len(mentions) == 1 else "",
                )
            yield from _opaque_writes(
                command, mentions, stamp, source, "claude-code"
            )


# Antigravity ----------------------------------------------------------------


def _varint(data: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        byte = data[i]
        i += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, i


def _protobuf_fields(data: bytes) -> list[tuple[int, int, Any]] | None:
    """Parses one protobuf message without a schema, or returns None."""
    fields, i = [], 0
    try:
        while i < len(data):
            key, i = _varint(data, i)
            number, wire = key >> 3, key & 7
            value: int | bytes
            if number == 0:
                return None
            if wire == 0:
                value, i = _varint(data, i)
            elif wire == 1:
                value, i = data[i : i + 8], i + 8
            elif wire == 5:
                value, i = data[i : i + 4], i + 4
            elif wire == 2:
                size, i = _varint(data, i)
                value, i = data[i : i + size], i + size
                if i > len(data):
                    return None
            else:
                return None
            fields.append((number, wire, value))
    except IndexError:
        return None
    return fields


def _looks_like_text(data: bytes) -> str | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if len(text) < 3:
        return None
    readable = sum(ch.isalpha() or ch.isspace() for ch in text)
    return text if readable > 0.6 * len(text) else None


def protobuf_strings(
    data: bytes, path: tuple[int, ...] = (), depth: int = 0
) -> Iterator[tuple[str, str]]:
    """Yields (dotted field path, string) for every string in a message.

    A length-delimited field that decodes as mostly readable UTF-8 is taken
    as a string; otherwise it is parsed as a nested message.

    Args:
        data: A serialized protobuf message.
        path: Field numbers leading here, for recursion.
        depth: Recursion depth, capped at 12.

    Yields:
        Pairs such as ``("19.2", "<the author's message>")``.
    """
    fields = _protobuf_fields(data) if depth < 12 else None
    if fields is None:
        return
    for number, wire, value in fields:
        if wire != 2:
            continue
        here = (*path, number)
        text = _looks_like_text(value)
        if text is not None and (
            _protobuf_fields(value) is None or "\n" in text or " " in text
        ):
            yield ".".join(map(str, here)), text
        else:
            yield from protobuf_strings(value, here, depth + 1)


def _step_time(data: bytes) -> str:
    for number, wire, value in _protobuf_fields(data) or []:
        if number != 5 or wire != 2:
            continue
        for sub_number, sub_wire, sub_value in _protobuf_fields(value) or []:
            if sub_number == 1 and sub_wire == 2:
                inner = _protobuf_fields(sub_value) or []
                if inner and inner[0][1] == 0:
                    return _iso(inner[0][2])
    return ""


_AG_SCAN_VERSION = 3
_AG_EDIT_TOOLS = (
    "replace_file_content",
    "multi_replace_file_content",
    "write_to_file",
    "edit_file",
    "write_file",
)


def events_from_antigravity(
    root: pathlib.Path, cache: dict[str, Any]
) -> Iterator[Event]:
    """Yields the events in every Antigravity conversation touching ``root``.

    Conversations are SQLite files whose ``steps.step_payload`` is protobuf.
    The fields used, found by inspection: step type 14 is an author turn
    (text at 19.2); type 15 is a model turn whose tool calls sit at 20.7
    (name at .2, JSON arguments at .3); a tool result's text is at 140.2.1,
    and a ``view_file`` result starts with ``File Path: `file://<path>```.

    Args:
        root: The paper's repository root.
        cache: ``state.json``'s per-source cache, updated in place.

    Yields:
        Deliveries (Replacement/Content/ReplacementContent/CodeContent of edits
        to a .tex under ``root``), observations (Target/TargetContent and
        view_file results), pastes and messages (author turns).
    """
    needle = str(root)
    databases = [
        path
        for conversations in _transcript_dirs("antigravity")
        if conversations.exists()
        for path in sorted(conversations.glob("*.db"))
    ]
    for path in databases:
        key = _scan_key(f"antigravity{_AG_SCAN_VERSION}", path, needle)
        stat = path.stat()
        signature = [stat.st_size, int(stat.st_mtime)]
        cached = cache.get(key)
        if cached and cached["signature"] == signature:
            events = [Event(**event) for event in cached["events"]]
        else:
            events = list(_scan_antigravity(path, needle))
            cache[key] = {
                "signature": signature,
                "events": [dataclasses.asdict(e) for e in events],
            }
        yield from events


def _scan_antigravity(path: pathlib.Path, needle: str) -> Iterator[Event]:
    uri = f"file:{path}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        rows = connection.execute(
            "SELECT idx, step_type, step_payload FROM steps ORDER BY idx"
        ).fetchall()
    conversation = path.stem[:8]
    events, touched = [], False
    for index, step_type, payload in rows:
        if payload is None:
            continue
        stamp = _step_time(payload)
        source = f"antigravity:{conversation}#{index}"
        strings = list(protobuf_strings(payload))
        if step_type == 14:
            for key, text in strings:
                if key == "19.2" and _is_author_turn(text):
                    kind = "paste" if len(text) > 400 else "message"
                    events.append(Event(stamp, kind, text, source))
            continue
        tool_name = ""
        for key, text in strings:
            if key == "20.1":
                events.append(
                    Event(
                        stamp,
                        "deliver",
                        text,
                        source,
                        "antigravity",
                        flag="chat",
                    )
                )
            elif key.endswith("20.7.2"):
                tool_name = text
            elif key.endswith("20.7.3") and tool_name in _AG_EDIT_TOOLS:
                found = list(_antigravity_edit(text, needle, stamp, source))
                touched = touched or bool(found)
                events.extend(found)
            elif key.endswith("20.7.3") and tool_name == "run_command":
                found = _antigravity_command(text, needle, stamp, source)
                touched = touched or bool(found)
                events.extend(found)
            elif key == "140.2.1" and text.startswith("File Path: `file://"):
                viewed = text.split("`", 2)[1].removeprefix("file://")
                relative = _doc_target(viewed, needle)
                if relative:
                    events.append(
                        _antigravity_view(text, stamp, source, relative)
                    )
    if touched:
        yield from events


def _antigravity_command(
    arguments: str, needle: str, stamp: str, source: str
) -> list[Event]:
    """Returns the edits a ``run_command`` call makes to a document."""
    try:
        call = json.loads(arguments)
    except json.JSONDecodeError:
        return []
    command = call.get("CommandLine") or ""
    cwd = call.get("Cwd") or ""
    if not command or not (cwd.startswith(needle) or needle in command):
        return []
    mentions = _doc_mentions(command, needle)
    named = mentions[0] if len(mentions) == 1 else ""
    events = (
        [
            Event(
                stamp,
                "deliver",
                after,
                source,
                "antigravity",
                before=before,
                file=named,
            )
            for before, after in _bash_tex_edits(command)
        ]
        if mentions
        else []
    )
    return events + _opaque_writes(
        command, mentions, stamp, source, "antigravity"
    )


def _antigravity_view(
    text: str, stamp: str, source: str, relative: str = ""
) -> Event:
    """Returns a ``view_file`` result as an observation, partial or whole."""
    total = re.search(r"^Total Lines: (\d+)", text, re.M)
    shown = re.search(r"^Showing lines (\d+) to (\d+)", text, re.M)
    whole = bool(
        total
        and shown
        and shown.group(1) == "1"
        and shown.group(2) == total.group(1)
    )
    body = text.split("\n", 5)[-1]
    return Event(
        stamp,
        "observe",
        _clean_view(body),
        source,
        partial=not whole,
        file=relative,
    )


def _antigravity_edit(
    arguments: str, needle: str, stamp: str, source: str
) -> Iterator[Event]:
    try:
        call = json.loads(arguments)
    except json.JSONDecodeError:
        return
    target = call.get("TargetFile") or call.get("Path") or ""
    relative = _doc_target(target, needle)
    if not relative:
        return
    chunks = call.get("ReplacementChunks") or [call]
    for chunk in chunks:
        new = (
            chunk.get("ReplacementContent")
            or chunk.get("CodeContent")
            or chunk.get("Replacement")
            or chunk.get("Content")
        )
        if new:
            before = chunk.get("TargetContent") or chunk.get("Target") or ""
            yield Event(
                stamp,
                "deliver",
                new,
                source,
                "antigravity",
                before=before,
                file=relative,
            )


# OpenAI Codex ---------------------------------------------------------------


def events_from_codex(
    root: pathlib.Path, cache: dict[str, Any]
) -> Iterator[Event]:
    """Yields the events in every Codex session that touches ``root``.

    Rollouts are JSONL files under ``$CODEX_HOME/sessions/YYYY/MM/DD`` and
    ``$CODEX_HOME/archived_sessions``, one ``{timestamp, type, payload}``
    per line. The lines used, found by inspection: ``session_meta`` and
    ``turn_context`` carry the working directory; a ``response_item`` is a
    message (``role`` user or assistant), a tool call (``function_call``
    with JSON ``arguments``, ``custom_tool_call`` with free-form ``input``)
    or a tool result (``function_call_output``, ``custom_tool_call_output``)
    matched to its call by ``call_id``. Files change through ``apply_patch``
    and are read through ``exec_command``, called directly or, in code
    mode, from a JavaScript ``exec`` script. Sessions Codex imported from
    Claude Code are skipped: ``events_from_claude`` reads the originals.

    Args:
        root: The paper's repository root.
        cache: ``state.json``'s per-source cache, updated in place.

    Yields:
        Deliveries (apply_patch hunks and added files for a .tex under
        ``root``, prose in commands that write one, the agent's messages),
        observations (commands that print the .tex), pastes (long author
        turns) and messages (every other author turn).
    """
    paths = [
        path
        for home in _transcript_dirs("codex")
        for path in (
            *sorted(home.glob("sessions/*/*/*/rollout-*.jsonl")),
            *sorted(home.glob("archived_sessions/**/rollout-*.jsonl")),
        )
    ]
    needle = str(root)
    imported: set[str] = set()
    for home in _transcript_dirs("codex"):
        imported |= _codex_imported(home)
    for path in paths:
        if path.stem[-36:] in imported:
            continue
        key = _scan_key("codex", path, needle)
        stat = path.stat()
        signature = [stat.st_size, int(stat.st_mtime)]
        cached = cache.get(key)
        if cached and cached["signature"] == signature:
            events = [Event(**event) for event in cached["events"]]
        else:
            events = list(_scan_codex_session(path, needle))
            cache[key] = {
                "signature": signature,
                "events": [dataclasses.asdict(e) for e in events],
            }
        yield from events


def _codex_imported(home: pathlib.Path) -> set[str]:
    """Returns the ids of the sessions Codex imported from other agents."""
    try:
        imports = _read_json(home / "external_agent_session_imports.json", {})
    except (OSError, json.JSONDecodeError):
        return set()
    records = imports.get("records") if isinstance(imports, dict) else None
    return {
        record["imported_thread_id"]
        for record in records or []
        if isinstance(record, dict) and record.get("imported_thread_id")
    }


def _scan_codex_session(path: pathlib.Path, needle: str) -> Iterator[Event]:
    """Yields a rollout's events, if the session read or wrote the paper."""
    with path.open("rb") as f:
        if needle.encode() not in f.read():
            return
    # The session id is a UUIDv7, whose leading digits are a timestamp
    # shared by sessions started in the same minute; the last eight are
    # random.
    session = path.stem[-8:]
    events: list[Event] = []
    shell = _CodexShell()
    with path.open(encoding="utf-8", errors="replace") as f:
        for number, line in enumerate(f):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                events.extend(
                    _codex_record(
                        record, needle, f"codex:{session}#{number}", shell
                    )
                )
    if any(
        e.kind == "observe" or (e.kind == "deliver" and e.flag != "chat")
        for e in events
    ):
        yield from events


@dataclasses.dataclass
class _CodexShell:
    """What a rollout implies about its session, line by line.

    Attributes:
        cwd: The working directory of the current turn.
        reads: Tool calls whose result shows a document, by call id: for
            each command the call runs, in order, (whether it prints only
            part of the file, the file), or None if it prints no document.
    """

    cwd: str = ""
    reads: dict[str, list[tuple[bool, str] | None]] = dataclasses.field(
        default_factory=dict
    )


# One apply_patch envelope, and the header that opens each file in it.
_PATCH = re.compile(r"^\*\*\* Begin Patch$.*?^\*\*\* End Patch$", re.S | re.M)
_PATCH_FILE = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")
# A command that prints a .tex: the whole file only for a bare cat or nl.
_CODEX_READ = re.compile(
    r"\b(cat|sed|head|tail|awk|nl)\b[^|;&]*\." + _DOC_EXT + r"\b"
)
_CODEX_WHOLE = re.compile(
    r"^\s*(?:cd \S+ && )?(?:cat(?: -n)?|nl(?: -ba)?) \S+\." + _DOC_EXT + r"\s*$"
)
# What Codex prints before a command's output, and before a truncated one.
_CODEX_HEADER = re.compile(r"\A(?:[^\n]*\n){0,6}?Output:\n")
_CODEX_TRUNCATED = re.compile(r"\ATotal output lines: \d+\n\n")
_CODEX_SHELLS = (
    "exec_command",
    "shell",
    "shell_command",
    "container.exec",
    "local_shell",
)


def _codex_record(
    record: dict[str, Any],
    needle: str,
    source: str,
    shell: _CodexShell,
) -> Iterator[Event]:
    """Yields the events in one rollout line.

    Args:
        record: One parsed line of a rollout.
        needle: The paper's repository root, as a string.
        source: The source label for the events.
        shell: The session's inferred state; updated in place.

    Yields:
        Deliveries, observations, pastes and messages.
    """
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return
    if record.get("type") in ("session_meta", "turn_context"):
        shell.cwd = payload.get("cwd") or shell.cwd
        return
    if record.get("type") != "response_item" or not record.get("timestamp"):
        return
    stamp = _utc_to_local(record["timestamp"])
    kind = payload.get("type")
    if kind == "message":
        yield from _codex_message(payload, stamp, source)
    elif kind in ("function_call", "custom_tool_call", "local_shell_call"):
        yield from _codex_call(payload, needle, stamp, source, shell)
    elif kind in ("function_call_output", "custom_tool_call_output"):
        flags = shell.reads.pop(payload.get("call_id", ""), [])
        outputs = _codex_outputs(payload.get("output"))
        if len(flags) != len(outputs):
            return
        for read, (text, truncated) in zip(flags, outputs, strict=True):
            if read is not None:
                yield Event(
                    stamp,
                    "observe",
                    text,
                    source,
                    partial=read[0] or truncated,
                    file=read[1],
                )


def _codex_message(
    payload: dict[str, Any], stamp: str, source: str
) -> Iterator[Event]:
    """Yields an assistant message as chat and an author turn by its size."""
    texts = [
        item.get("text", "")
        for item in payload.get("content") or []
        if isinstance(item, dict)
        and item.get("type") in ("input_text", "output_text")
    ]
    if payload.get("role") == "assistant":
        for text in filter(None, texts):
            yield Event(stamp, "deliver", text, source, "codex", flag="chat")
        return
    text = "\n".join(texts)
    if (
        payload.get("role") == "user"
        and _is_author_turn(text)
        and not text.startswith("# AGENTS.md instructions")
    ):
        kind = "paste" if len(text) > 400 else "message"
        yield Event(stamp, kind, text, source)


def _codex_call(
    payload: dict[str, Any],
    needle: str,
    stamp: str,
    source: str,
    shell: _CodexShell,
) -> Iterator[Event]:
    """Yields the edits a tool call makes and notes the reads it starts."""
    name = payload.get("name", "")
    arguments: dict[str, Any]
    if payload.get("type") == "local_shell_call":
        action = payload.get("action") or {}
        name = "local_shell"
        arguments = {
            "command": action.get("command"),
            "workdir": action.get("working_directory"),
        }
    elif payload.get("type") == "custom_tool_call":
        arguments = {"input": payload.get("input", "")}
    else:
        try:
            arguments = json.loads(payload.get("arguments") or "{}")
        except json.JSONDecodeError:
            return
        if not isinstance(arguments, dict):
            return
    patches: list[str] = []
    commands: list[tuple[str, str]] = []
    if name == "apply_patch":
        patches.append(arguments.get("input", ""))
    elif name == "exec":
        commands, patches = _codex_script(arguments.get("input", ""))
    elif name in _CODEX_SHELLS:
        commands.append(
            (_codex_command(arguments), arguments.get("workdir") or "")
        )
    for patch in patches:
        yield from _codex_patch(patch, shell.cwd, needle, stamp, source)
    flags = []
    for command, workdir in commands:
        events, partial = _codex_exec(
            command, workdir or shell.cwd, needle, stamp, source
        )
        yield from events
        flags.append(partial)
    if any(partial is not None for partial in flags):
        shell.reads[payload.get("call_id", "")] = flags


def _codex_command(arguments: dict[str, Any]) -> str:
    """Returns the shell text of a command, given as a string or argv."""
    command = arguments.get("cmd") or arguments.get("command") or ""
    if isinstance(command, list):
        script = len(command) >= 3 and command[-2] in ("-c", "-lc")
        if script or command[:1] == ["apply_patch"]:
            command = command[-1]
        else:
            command = " ".join(map(str, command))
    return command if isinstance(command, str) else ""


def _codex_exec(
    command: str, workdir: str, needle: str, stamp: str, source: str
) -> tuple[list[Event], tuple[bool, str] | None]:
    """Returns the edits a shell command makes, and whether it reads.

    Args:
        command: The command, as shell text.
        workdir: The directory it runs in.
        needle: The paper's repository root, as a string.
        stamp: The time of the call.
        source: The source label for the events.

    Returns:
        Deliveries for the patches and prose the command writes into a
        document under ``needle``; and None if the command prints no
        document, else (whether it prints only part of it, the file).
    """
    directories = [
        d for d in re.findall(r"\bcd\s+(\S+)", command) if d.startswith("/")
    ]
    directory = directories[-1] if directories else workdir
    events: list[Event] = []
    for patch in _PATCH.findall(command):
        events.extend(_codex_patch(patch, directory, needle, stamp, source))
    if not (directory.startswith(needle) or needle in command):
        return events, None
    mentions = _doc_mentions(command, needle)
    named = mentions[0] if len(mentions) == 1 else ""
    if mentions:
        events.extend(
            Event(
                stamp,
                "deliver",
                after,
                source,
                "codex",
                before=before,
                file=named,
            )
            for before, after in _bash_tex_edits(command)
        )
        events.extend(_opaque_writes(command, mentions, stamp, source, "codex"))
    if (
        not mentions
        or not _CODEX_READ.search(command)
        or _WRITES_FILE.search(command)
    ):
        return events, None
    return events, (not _CODEX_WHOLE.match(command), named)


def _codex_patch(
    patch: str, cwd: str, needle: str, stamp: str, source: str
) -> Iterator[Event]:
    """Yields each hunk of a patch to a document under ``needle``."""
    for path, before, after in _patch_hunks(patch):
        target = os.path.normpath(os.path.join(cwd, path))
        relative = _doc_target(target, needle)
        if after and relative:
            yield Event(
                stamp,
                "deliver",
                after,
                source,
                "codex",
                before=before,
                file=relative,
            )


def _patch_hunks(patch: str) -> list[tuple[str, str, str]]:
    """Returns (path, before, after) for each hunk of an apply_patch patch.

    An added file is one hunk with nothing before it. An updated file gives
    one hunk per ``@@`` section, cut back by ``_trim_hunk``. A deleted file
    gives none.

    Args:
        patch: The patch, ``*** Begin Patch`` to ``*** End Patch``.

    Returns:
        The hunks, in order, each path as written in the patch.
    """
    hunks = []
    path = ""
    lines: list[tuple[str, str]] = []
    for line in [*patch.splitlines(), "*** End Patch"]:
        if line == "*** End of File":
            continue
        if line.startswith(("*** ", "@@")):
            hunk = _trim_hunk(lines) if path else None
            if hunk is not None:
                hunks.append((path, *hunk))
            lines = []
            header = _PATCH_FILE.match(line)
            if header:
                path = "" if header.group(1) == "Delete" else header.group(2)
        elif line[:1] in ("", " ", "-", "+"):
            lines.append((line[:1] or " ", line[1:]))
    return hunks


def _trim_hunk(lines: list[tuple[str, str]]) -> tuple[str, str] | None:
    """Returns a hunk's (before, after), cut back to the lines it changes.

    A hunk carries unchanged lines around its change, and a LaTeX line is
    often a whole paragraph: kept, they would make the paragraphs next to
    an edit look delivered. They are dropped, except that removed text too
    short to be found again in the file keeps the nearest of them,
    alternately above and below, until it is ``MIN_WORDS`` long. A pure
    insertion keeps none: new text, nothing known about what it replaced.

    Args:
        lines: The hunk's lines as (marker, text), marker one of `` -+``.

    Returns:
        The text before and after, or None if the hunk changes nothing.
    """
    changed = [i for i, (marker, _) in enumerate(lines) if marker != " "]
    if not changed:
        return None
    first, last = changed[0], changed[-1] + 1
    core, above, below = lines[first:last], lines[:first], lines[last:]
    removes = any(marker == "-" for marker, _ in core)
    take_above = True
    while (
        removes
        and (above or below)
        and len(_hunk_side(core, "-").split()) < MIN_WORDS
    ):
        if above and (take_above or not below):
            core.insert(0, above.pop())
        else:
            core.append(below.pop(0))
        take_above = not take_above
    before, after = _hunk_side(core, "-"), _hunk_side(core, "+")
    return None if before == after else (before, after)


def _hunk_side(lines: list[tuple[str, str]], marker: str) -> str:
    return "\n".join(text for mark, text in lines if mark in (" ", marker))


def _codex_outputs(output: Any) -> list[tuple[str, bool]]:
    """Returns the command outputs in a tool result, in order.

    Args:
        output: A result's ``output``: a string for a direct call (in older
            rollouts, a JSON object holding it), or for a code-mode script a
            list with one text item per ``text()`` call, in which each
            ``exec_command`` result is a JSON object.

    Returns:
        Each output, its header and line numbers removed, with whether
        Codex truncated it.
    """
    if isinstance(output, list):
        found = []
        for item in output:
            try:
                value = json.loads(item.get("text", ""))
            except (AttributeError, json.JSONDecodeError):
                continue
            if isinstance(value, dict) and isinstance(value.get("output"), str):
                found.append(value["output"])
        return [_codex_body(text) for text in found]
    if not isinstance(output, str):
        return []
    try:
        value = json.loads(output)
    except json.JSONDecodeError:
        value = None
    if isinstance(value, dict) and isinstance(value.get("output"), str):
        output = value["output"]
    return [_codex_body(_CODEX_HEADER.sub("", output, count=1))]


def _codex_body(text: str) -> tuple[str, bool]:
    truncated = bool(_CODEX_TRUNCATED.match(text)) or (
        "tokens truncated" in text
    )
    return _clean_view(_CODEX_TRUNCATED.sub("", text, count=1)), truncated


# Code mode: tools are JavaScript functions, ``tools.exec_command({...})``.
_JS_TOOL = re.compile(r"\btools\.(\w+)\s*\(")
_JS_KEY = re.compile(r"""["']?(\w+)["']?\s*:\s*\Z""")
_JS_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
    "\n": "",
}


def _codex_script(source: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Returns the commands and patches in a code-mode ``exec`` script.

    A command is the ``cmd`` literal of a ``tools.exec_command`` call, with
    its ``workdir`` literal if any; a patch is an apply_patch envelope in
    any literal, whichever function it is passed to.

    Args:
        source: The script.

    Returns:
        (command, workdir) for each ``exec_command`` call, in order, and the
        patches.
    """
    calls = list(_JS_TOOL.finditer(source))
    starts = [call.start() for call in calls]
    commands: dict[int, dict[str, str]] = {
        index: {"cmd": "", "workdir": ""}
        for index, call in enumerate(calls)
        if call.group(1) == "exec_command"
    }
    patches = []
    for offset, value in _js_strings(source):
        patches.extend(_PATCH.findall(value))
        owner = bisect.bisect(starts, offset) - 1
        key = _JS_KEY.search(source, max(0, offset - 40), offset)
        if owner in commands and key and key.group(1) in ("cmd", "workdir"):
            commands[owner][key.group(1)] = value
    return [(c["cmd"], c["workdir"]) for c in commands.values()], patches


def _js_strings(source: str) -> Iterator[tuple[int, str]]:
    """Yields (offset, value) for each string literal in JavaScript source.

    Quoted and template literals alike; a template's ``${...}`` is kept as
    written. Comments and regular expressions are not recognized, so a
    quote inside one misaligns the literals after it.
    """
    i = 0
    while i < len(source):
        quote = source[i]
        if quote not in "\"'`":
            i += 1
            continue
        start, i = i, i + 1
        chars = []
        while i < len(source) and source[i] != quote:
            if source[i] == "\\" and i + 1 < len(source):
                char, i = _js_escape(source, i + 1)
            else:
                char, i = source[i], i + 1
            chars.append(char)
        value = "".join(chars).encode("utf-16", "surrogatepass")
        yield start, value.decode("utf-16", "replace")
        i += 1


def _js_escape(source: str, i: int) -> tuple[str, int]:
    """Decodes the escape whose backslash is at ``source[i - 1]``.

    Returns:
        The character and the index after the escape.
    """
    char, end, digits = source[i], i + 1, ""
    if char == "x":
        digits, end = source[i + 1 : i + 3], i + 3
    elif source.startswith("u{", i) and "}" in source[i : i + 9]:
        close = source.index("}", i)
        digits, end = source[i + 2 : close], close + 1
    elif char == "u":
        digits, end = source[i + 1 : i + 5], i + 5
    try:
        return chr(int(digits, 16)), end
    except ValueError:
        return _JS_ESCAPES.get(char, char), i + 1


# ---------------------------------------------------------------------------
# Joining events into records.
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class _Unit:
    text: str
    time: str
    source: str
    kind: str
    agent: str = ""
    profile_version: str = ""
    slot: str = ""


def _guess_slot(unit: str, context: str, fmt: str = "tex") -> str:
    """Guesses a unit's slot from where it sits in the file it was seen in.

    For LaTeX, from the environment and the section heading; for other
    formats, the nearest heading above it, lowercased (the digest maps it).
    """
    if fmt != "tex":
        source = (
            "\n\n".join(_notebook_cells(context, "markdown"))
            if fmt == "ipynb"
            else _percent_prose(context)
            if fmt == "py"
            else context
        )
        head = " ".join(unit.split()[:8])
        heading, seen = "", list[str]()
        for line in source.splitlines() + [""]:
            match = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
            if match:
                heading, seen = match.group(1), []
                continue
            seen.append(line)
            if head and head in " ".join(" ".join(seen).split()):
                return re.sub(r"[`*_]", "", heading).strip().lower()[:60]
        return ""
    flat = " ".join(_FLOAT_MARKUP.sub(" ", _strip_comments(context)).split())
    position = flat.find(unit[:60])
    if position < 0:
        return ""
    before = flat[:position]
    if re.search(r"\\caption(?:\[[^\]]*\])?\{\s*$", before):
        return "caption"
    if re.search(r"\\begin\{abstract\}(?!.*\\end\{abstract\})", before):
        return "abstract"
    headings = re.findall(r"\\section\*?\{([^}]*)\}", before)
    heading = headings[-1].lower() if headings else ""
    if "\\appendix" in before:
        return "appendix"
    for word, slot in (
        ("introduction", "intro"),
        ("method", "methods"),
        ("result", "results"),
        ("discussion", "results"),
        ("conclusion", "close"),
        ("summary", "close"),
    ):
        if word in heading:
            return slot
    return heading


def _agent_insertions(
    delivered: str, accepted: str, agent_grams: dict[tuple[str, ...], str]
) -> tuple[list[str], int, int]:
    """Splits what the author's version adds into agent text and the rest.

    An author who merges two delivered paragraphs, or pastes an agent's
    chat suggestion in, adds an agent's words; those are not an edit. An
    inserted word counts as the agent's when a six-word run through it
    appears in text an agent delivered before the accepted version was seen.

    Args:
        delivered: The delivered unit.
        accepted: The version the author kept.
        agent_grams: Six-word runs of agent text that predate ``accepted``.

    Returns:
        As a tuple (spans, removed, added): the inserted runs that are agent
        text, the number of delivered words the author removed or replaced,
        and the number of inserted words that are not agent text.
    """
    old, new = delivered.split(), accepted.split()
    covered = [False] * len(new)
    for i in range(len(new) - 5):
        if tuple(new[i : i + 6]) in agent_grams:
            covered[i : i + 6] = [True] * 6
    spans, removed, added = [], 0, 0
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed += i2 - i1
        run: list[str] = []
        for j in range(j1, j2):
            if covered[j]:
                run.append(new[j])
                continue
            added += 1
            if run:
                spans.append(" ".join(run))
                run = []
        if run:
            spans.append(" ".join(run))
    return spans, removed, added


class _Matcher:
    """Memoized similarity between units, with a cheap bag-of-words filter."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, str], float] = {}
        self._bags: dict[str, set[str]] = {}

    def _bag(self, text: str) -> set[str]:
        if text not in self._bags:
            self._bags[text] = set(text.lower().split())
        return self._bags[text]

    def __call__(self, first: str, second: str) -> float:
        if first == second:
            return 1.0
        key = (first, second) if first < second else (second, first)
        if key not in self._cache:
            bag_a, bag_b = self._bag(first), self._bag(second)
            overlap = len(bag_a & bag_b) / max(1, len(bag_a | bag_b))
            self._cache[key] = (
                similarity(first, second) if overlap >= 0.2 else 0.0
            )
        return self._cache[key]


def _normalize_times(events: Iterable[Event]) -> list[Event]:
    """Drops untimed events, pads minute stamps to seconds, sorts by time."""
    timed = [e for e in events if e.time]
    for event in timed:
        stamp = event.time
        event.time = f"{stamp}:00" if len(stamp) == 16 else stamp[:19]
    timed.sort(key=lambda e: e.time)
    return timed


def _expand_edits(events: Sequence[Event], fmt: str = "tex") -> list[Event]:
    """Replaces each edit by the whole paragraphs it changed.

    An edit call carries a fragment: a sentence, part of a caption, a run
    of lines. Applied to the file as last seen whole, it yields the
    paragraph before (an observation) and after (the delivery). The file
    as last seen is the newest observation, whole or partial, that holds
    the fragment, with every expanded edit applied since. An edit whose
    fragment is in none keeps its fragment, cut back to the paragraphs and
    captions it holds whole.

    Args:
        events: Events in time order.
        fmt: The file's format, from ``file_format``.

    Returns:
        The events, with edits expanded.
    """
    # Recent states of the file, newest last: (text, partial). An edit is
    # applied to the newest that holds its fragment, and the result becomes
    # the newest state.
    states: list[tuple[str, bool]] = []
    expanded = []
    for event in events:
        if event.kind == "observe":
            states = [*states[-40:], (event.text, event.partial)]
        if event.kind != "deliver" or event.flag == "chat" or not event.before:
            if event.kind == "deliver" and is_whole_file(event, fmt):
                states = [*states[-40:], (event.text, False)]
            expanded.append(event)
            continue
        observed = dataclasses.replace(
            event, kind="observe", text=event.before, agent="", before=""
        )
        delivered = dataclasses.replace(event, before="")
        holder = next(
            (state for state in reversed(states) if event.before in state[0]),
            None,
        )
        if holder is None:
            observed.partial = delivered.partial = True
        else:
            text, partial = holder
            after = text.replace(event.before, event.text, 1)
            observed.text = "\n\n".join(
                u
                for u in text_units(text, partial, fmt)
                if _overlaps(u, event.before)
            )
            delivered.text = "\n\n".join(
                u
                for u in text_units(after, partial, fmt)
                if _overlaps(u, event.text)
            )
            states = [*states[-40:], (after, partial)]
        expanded += [observed, delivered]
    return expanded


def _delivered_units(
    events: Iterable[Event], first_seen: dict[str, Event], fmt: str = "tex"
) -> dict[str, _Unit]:
    """Returns each distinct delivered unit, first delivery wins.

    A unit in an agent's chat reply that was already in the paper is a
    quotation and is skipped.

    When the same text is both logged and in a transcript, the transcript's
    time and source are kept (a log entry's time is to the minute and
    written after the fact) and the log's profile version and slot.
    """
    deliveries: dict[str, _Unit] = {}
    for event in events:
        if event.kind != "deliver":
            continue
        for text in text_units(event.text, event.partial, fmt):
            seen = first_seen.get(text)
            if event.flag == "chat" and seen and seen.time < event.time:
                continue  # The agent quoting the paper, not writing it.
            known = deliveries.get(text)
            if known is None:
                deliveries[text] = _Unit(
                    text,
                    event.time,
                    event.source,
                    "deliver",
                    event.agent,
                    event.profile_version,
                    event.slot,
                )
                continue
            if known.source.startswith("log:") and not (
                event.source.startswith("log:")
            ):
                known.time, known.source = event.time, event.source
                known.agent = known.agent or event.agent
            if event.profile_version:
                known.profile_version = event.profile_version
                known.slot = known.slot or event.slot
    return deliveries


class _Joiner:
    """Finds, for each delivered unit, the author's draft and accepted text.

    Attributes:
        deliveries: Distinct delivered units by text.
        observed: (event, units) for every observation and paste, in time
            order. A paste is both what the author kept of the last
            delivery and the draft of the next.
        turns: The author's chat turns, in time order.
    """

    def __init__(self, events: Sequence[Event], fmt: str = "tex") -> None:
        self.match = _Matcher()
        self.fmt = fmt
        self.observed = [
            (e, text_units(e.text, e.partial, fmt))
            for e in events
            if e.kind in ("observe", "paste")
        ]
        self.first_seen: dict[str, Event] = {}
        for event, units in self.observed:
            for unit in units:
                self.first_seen.setdefault(unit, event)
        self.deliveries = _delivered_units(events, self.first_seen, fmt)
        self.turns = [e for e in events if e.kind in ("message", "paste")]
        self.agent_grams: dict[tuple[str, ...], str] = {}
        for delivery in self.deliveries.values():
            for gram in _grams(delivery.text):
                if delivery.time < self.agent_grams.get(gram, "9999"):
                    self.agent_grams[gram] = delivery.time
        self._ranked: dict[str, list[_Unit]] = {}

    def best_delivery(self, text: str, before: str) -> _Unit | None:
        """Returns the delivery made before ``before`` most like ``text``."""
        if text not in self._ranked:
            self._ranked[text] = sorted(
                self.deliveries.values(),
                key=lambda d: self.match(text, d.text),
                reverse=True,
            )
        for delivery in self._ranked[text]:
            if delivery.time < before:
                return delivery
        return None

    def is_agent_text(self, text: str, seen: str, threshold: float) -> bool:
        """Whether a delivery made before ``seen`` explains ``text``."""
        return any(
            self.match(text, d.text) >= threshold
            for d in self.deliveries.values()
            if d.time < seen
        )

    def accepted(self, unit: _Unit) -> tuple[str, Event] | None:
        """Returns the last version seen before an agent next rewrote it.

        An edit call's TargetContent shares its step's timestamp with the
        delivery that replaces it and is the state before it, so an
        observation at the horizon itself counts.
        """
        horizon = min(
            (
                d.time
                for d in self.deliveries.values()
                if d.time > unit.time
                and d.text != unit.text
                and self.match(d.text, unit.text) >= SAME_PARAGRAPH
            ),
            default="9999",
        )
        found = None
        for event, units in self.observed:
            if not unit.time < event.time <= horizon:
                continue
            best = max(
                units, key=lambda u: self.match(u, unit.text), default=""
            )
            if not best or self.match(best, unit.text) < SAME_PARAGRAPH:
                continue
            # Mutual best match: sibling captions that differ only in model
            # names and numbers must not stand in for one another.
            rival = self.best_delivery(best, event.time)
            if rival is None or self.match(best, rival.text) <= self.match(
                best, unit.text
            ):
                found = (best, event)
        return found

    def draft(self, unit: _Unit) -> tuple[str, Event] | None:
        """Returns the author's latest text before the delivery rewrote it."""
        found = None
        for event, units in self.observed:
            if event.time >= unit.time:
                break
            candidates = [
                u
                for u in units
                if u != unit.text and self.match(u, unit.text) >= DRAFT_MATCH
            ]
            best = max(
                candidates, key=lambda u: self.match(u, unit.text), default=""
            )
            if best and not self.is_agent_text(best, event.time, DRAFT_AGENT):
                found = (best, event)
        return found

    def _slot(self, *texts: str) -> str:
        """Guesses the slot from the newest whole file holding any text."""
        for event, _ in reversed(self.observed):
            if not is_whole_file(event, self.fmt):
                continue
            for text in texts:
                slot = _guess_slot(text, event.text, self.fmt)
                if slot:
                    return slot
        return ""

    def _provenance(self, accepted: str) -> str:
        """Returns ``uncertain`` if an agent may have written ``accepted``.

        That is, if the text first appeared in a commit carrying an agent's
        fingerprints; else ``clear``.
        """
        first = self.first_seen.get(accepted)
        return "uncertain" if first and first.flag == "ai-touched" else "clear"

    def record(
        self, doc: str, unit: _Unit, genre: str = "", relative: str = ""
    ) -> dict[str, Any] | None:
        """Returns the record for one delivered unit, or None if there is none.

        None when the unit was never seen again, when an agent's own text
        explains the change, or when all it gained is merged agent text.
        """
        found = self.accepted(unit)
        if found is None:
            return None
        accepted, seen = found
        score = self.match(accepted, unit.text)
        edited = score < IDENTICAL
        if edited and self.is_agent_text(accepted, seen.time, AGENT_TEXT):
            return None
        grams = {
            gram: time
            for gram, time in self.agent_grams.items()
            if time < seen.time
        }
        spans, removed, added = _agent_insertions(unit.text, accepted, grams)
        if edited and not removed + added:
            return None
        draft = self.draft(unit)
        feedback = [
            turn.text.strip()[:600]
            for turn in self.turns
            if unit.time < turn.time <= seen.time
        ][:4]
        digest = hashlib.sha1(
            "\x00".join((doc, unit.text, accepted)).encode()
        ).hexdigest()
        return {
            "id": digest[:12],
            "document": doc,
            "file": relative,
            "genre": genre,
            "kind": "edited" if edited else "kept",
            "slot": unit.slot or self._slot(accepted, unit.text),
            "agent": unit.agent,
            "profile_version": unit.profile_version,
            "delivered": unit.text,
            "delivered_at": unit.time,
            "delivered_from": unit.source,
            "accepted": accepted,
            "accepted_at": seen.time,
            "accepted_from": seen.source,
            "distance": round(1.0 - score, 4),
            "agent_spans": spans,
            "provenance": self._provenance(accepted),
            "draft": draft[0] if draft else "",
            "draft_from": draft[1].source if draft else "",
            "feedback": feedback,
        }


def build_records(
    doc: str,
    events: Sequence[Event],
    fmt: str = "tex",
    genre: str = "",
    relative: str = "",
) -> list[dict[str, Any]]:
    """Joins one file's events into draft -> delivered -> accepted records.

    For every delivered unit: the **accepted** version is the last observed
    version of the same paragraph before an agent next delivers a version of
    it, provided no agent delivered that exact text; the **draft** is the
    latest author text before the delivery that the delivered unit
    rewrites; the **feedback** is what the author said in between.

    Args:
        doc: The document id, copied into every record.
        events: All events for the file, any order.
        fmt: The file's format, from ``file_format``.
        genre: The file's genre, copied into every record.
        relative: The file, relative to the document root.

    Returns:
        One record per delivered unit that was seen again afterwards, with
        ``kind`` ``edited`` (the author changed it) or ``kept`` (it stands
        verbatim).
    """
    joiner = _Joiner(
        _expand_edits(_resolve_opaque(_normalize_times(events)), fmt), fmt
    )
    records = (
        joiner.record(doc, u, genre, relative)
        for u in joiner.deliveries.values()
    )
    return [record for record in records if record is not None]


# ---------------------------------------------------------------------------
# harvest / status / packet.
# ---------------------------------------------------------------------------


def _load_records() -> dict[str, dict[str, Any]]:
    path = store_home() / "pairs.jsonl"
    records = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    record = json.loads(line)
                    if "paper" in record:  # Version-1 records.
                        record.setdefault("document", record.pop("paper"))
                    record.setdefault("genre", "paper")
                    record.setdefault("file", "")
                    records[record["id"]] = record
    return records


def _save_records(records: dict[str, dict[str, Any]]) -> None:
    ordered = sorted(records.values(), key=lambda r: r["delivered_at"])
    path = store_home() / "pairs.jsonl"
    with path.with_suffix(".tmp").open("w", encoding="utf-8") as f:
        for record in ordered:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    path.with_suffix(".tmp").replace(path)
    _write_readable(ordered)


def _write_readable(ordered: Sequence[dict[str, Any]]) -> None:
    lines = [
        "# co-writer pairs",
        "",
        "Generated by `cowriter.py harvest`; do not edit. "
        "`[-removed-] {+added+}` is delivered -> accepted.",
        "",
    ]
    for record in reversed(ordered):
        if record["kind"] != "edited":
            continue
        lines += [
            f"## {record['id']} · {record['genre']} · {record['document']}"
            f"{':' + record['file'] if record.get('file') else ''} · "
            f"{record['slot'] or '?'} · {record['agent'] or '?'} · "
            f"distance {record['distance']}",
            f"delivered {record['delivered_at']} ({record['delivered_from']})"
            f" · accepted {record['accepted_at']} "
            f"({record['accepted_from']})",
            "",
        ]
        if record["draft"]:
            lines += ["**Draft (author):** " + record["draft"], ""]
        diff = word_diff(record["delivered"], record["accepted"])
        for span in record.get("agent_spans", []):
            diff = diff.replace(f"{{+{span}+}}", f"{{+[agent] {span}+}}")
        lines += ["**Diff:** " + diff, ""]
        for said in record["feedback"]:
            lines.append("> " + " ".join(said.split())[:300])
        lines.append("")
    (store_home() / "pairs.md").write_text("\n".join(lines), encoding="utf-8")


def _belongs(event_file: str, relative: str) -> bool:
    """Whether an event tied to ``event_file`` is about ``relative``."""
    if not event_file:
        return True
    named = event_file.lstrip("./")
    return (
        named == relative
        or relative.endswith("/" + named)
        or named.endswith("/" + relative)
    )


def harvest_document(
    doc: str, info: dict[str, Any], cache: dict[str, Any]
) -> list[dict[str, Any]]:
    """Collects every event for one document and returns its records.

    Events are gathered once for the document and then joined file by
    file, each in its own format and tagged with its own genre. A ``.tex``
    an agent touched in the repository but nobody registered is registered
    here (routed by its signals), as the version-1 harvester read every
    ``.tex`` in the repository.
    """
    root = pathlib.Path(info["root"])
    files: dict[str, Any] = info.setdefault("files", {})
    registered = frozenset(k for k in files if k != "-")
    for needle in [str(root), *info.get("aliases", [])]:
        _REGISTERED[needle] = registered
    transcripts: list[Event] = []
    # A repository edited on another machine is named in that machine's
    # transcripts by the path it had there: its aliases.
    for where in [root, *map(pathlib.Path, info.get("aliases", []))]:
        transcripts += [
            *events_from_claude(where, cache),
            *events_from_codex(where, cache),
            *events_from_antigravity(where, cache),
        ]
    for event in transcripts:
        named = event.file.lstrip("./")
        if (
            named.endswith(".tex")
            and (root / named).is_file()
            and not any(_belongs(named, known) for known in files)
        ):
            found = route(root / named, use_registry=False)
            files[named] = {
                "genre": found["genre"],
                "register": found["register"],
                "source": "inferred",
            }
    events: list[Event] = [*events_from_logs(doc), *transcripts]
    for relative in files:
        if relative == "-":
            continue
        if (root / ".git").exists():
            events.extend(events_from_git(root, relative))
        snapshot(doc, root, relative)
    events.extend(events_from_snapshots(doc))
    records = []
    for relative, meta in files.items():
        if relative == "-":
            continue
        mine = [e for e in events if _belongs(e.file, relative)]
        records.extend(
            build_records(
                doc,
                mine,
                file_format(relative),
                meta.get("genre", "paper"),
                relative,
            )
        )
    for record in records:
        record["evidence"] = info.get("evidence", "full")
    return records


def command_harvest(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py harvest``."""
    home = store_home()
    for path in args.add or []:
        doc, relative, info = register_document(pathlib.Path(path))
        print(f"registered {relative} in {doc} as {info['genre']}")
    registry = load_registry()
    state = _read_json(home / "state.json", {})
    cache = {} if args.rebuild else state.setdefault("cache", {})
    # Scans from older scanners can never be hit again.
    cache = {k: v for k, v in cache.items() if f":v{_SCAN_VERSION}:" in k}
    previous = _load_records()
    # Records paired by an older harvester are dropped, not kept beside the
    # new ones: a harvester fix (such as script edits counted as the
    # author's) must reach records already in the store.
    harvester = f"{_SCAN_VERSION}.{_AG_SCAN_VERSION}"
    stale = state.get("harvester") != harvester
    docs = [args.doc] if args.doc else sorted(registry)
    records = dict(previous)
    if args.rebuild or stale:
        records = {
            i: r for i, r in records.items() if r.get("document") not in docs
        }
    before = set(records)
    # A digested record keeps that status when a new harvester pairs the same
    # delivery under a new id; the key includes the genre, so evidence a
    # digest set aside as out of its genre is seen again by the right one.
    digested = set(state.get("digested", []))
    keys = set(state.get("digested_keys", []))
    keys.update(
        _delivery_key(r) for r in previous.values() if r["id"] in digested
    )
    state["digested_keys"] = sorted(keys)
    found: dict[str, dict[str, Any]] = {}
    for doc in docs:
        if not registry[doc].get("root"):
            continue  # Inline-only: no file to read the author's edits from.
        for record in harvest_document(doc, registry[doc], cache):
            found[record["id"]] = record
    save_registry(registry)
    for record_id, record in found.items():
        record["first_seen"] = previous.get(record_id, {}).get(
            "first_seen", _now()
        )
        records[record_id] = record
    state["cache"] = cache
    if not args.doc:
        state["harvester"] = harvester
    state["last_harvest"] = _now()
    _write_json(home / "state.json", state)
    _save_records(records)
    new = [records[i] for i in set(records) - before]
    edited = sum(r["kind"] == "edited" for r in new)
    print(
        f"records: {len(records)} ({len(new)} new, {edited} new edits) "
        f"-> {home / 'pairs.jsonl'}"
    )
    return 0


def _delivery_key(record: dict[str, Any]) -> str:
    """Returns a record's identity apart from its pairing: genre, doc, text."""
    return hashlib.sha1(
        "\x00".join(
            (
                record.get("genre") or "paper",
                record.get("document", ""),
                record["delivered"],
            )
        ).encode()
    ).hexdigest()[:16]


def _undigested(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    state = _read_json(store_home() / "state.json", {})
    seen = set(state.get("digested", []))
    keys = set(state.get("digested_keys", []))
    return [
        r
        for r in records
        if r["kind"] == "edited"
        and r["id"] not in seen
        and _delivery_key(r) not in keys
    ]


def _pending_proposals() -> list[pathlib.Path]:
    directory = store_home() / "proposals"
    if not directory.exists():
        return []
    return [
        path
        for path in sorted(directory.glob("*.md"))
        if "status: ruled" not in path.read_text(encoding="utf-8")
    ]


def command_init(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py init``: starter layers, or link a voice repo."""
    link = pathlib.Path(args.link) if args.link else None
    target = init_profile(link=link, genre=args.genre)
    if link is not None:
        print(f"linked {target} -> {target.resolve()}")
        if is_legacy_profile():
            print(
                "note: the linked profile has the version-1 flat layout; "
                "run `cowriter.py migrate-profile`"
            )
    else:
        layers = (
            [args.genre] if args.genre else ["core", *sorted(load_genres())]
        )
        print(f"initialized {target}: {', '.join(layers)}")
    return 0


def command_profile(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py profile``: layers, versions, rendering."""
    pdir = profile_dir()
    genres = load_genres()
    legacy = is_legacy_profile()
    layers: dict[str, dict[str, Any]] = {}
    for layer in [None, *sorted(genres)]:
        directory = layer_dir(layer)
        voice = layer_file("voice-profile.md", layer)
        layers[layer or "core"] = {
            "dir": str(directory),
            "initialized": (directory / "voice-profile.md").exists(),
            "version": layer_version(layer),
            "voice_profile": str(voice),
            "counterexamples": str(layer_file("counterexamples.md", layer)),
            "lexicon": str(layer_file("lexicon.json", layer)),
        }
    info: dict[str, Any] = {
        "profile_dir": str(pdir),
        "resolved_dir": str(pdir.resolve()) if pdir.exists() else "",
        "linked": is_linked(pdir),
        "legacy_layout": legacy,
        "layers": layers,
    }
    if args.genre:
        genre_spec(args.genre)
        info["genre"] = args.genre
        if args.render:
            voice, counter = render_profile(args.genre)
            info["rendered"] = {
                "voice_profile": str(voice),
                "counterexamples": str(counter),
            }
    if args.json:
        print(json.dumps(info, indent=2))
        return 0
    print(f"profile dir: {pdir}")
    if info["linked"]:
        print(f"linked to:   {info['resolved_dir']}")
    if legacy:
        print(
            "layout:      version-1 (flat; read as the paper overlay) -- "
            "run `cowriter.py migrate-profile`"
        )
    shown = ["core", args.genre] if args.genre else list(layers)
    for name in shown:
        entry = layers[name]
        state = "starter" if entry["version"] == "0.0.0" else "personalized"
        if not entry["initialized"]:
            state += ", template"
        print(
            f"  {name:<12} v{entry['version']:<8} ({state})  "
            f"{entry['voice_profile']}"
        )
    if "rendered" in info:
        print(f"rendered:    {info['rendered']['voice_profile']}")
        print(f"             {info['rendered']['counterexamples']}")
    return 0


def command_route(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py route``: which genre a file is."""
    path = pathlib.Path(args.file)
    if args.set:
        genre, _, register = args.set.partition("/")
        genre_spec(genre)
        if register:
            _check_choice(genre, "registers", register)
        doc, relative, info = register_document(path, args.doc, genre, register)
        result = {
            "genre": info["genre"],
            "register": info["register"],
            "confidence": "high",
            "source": "registry",
            "document": doc,
            "reasons": [f"set by the author for {doc}:{relative}"],
            "scores": {},
        }
    else:
        result = route(path)
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    print(
        f"genre: {result['genre']}  register: {result['register']}  "
        f"confidence: {result['confidence']}  ({result['source']})"
    )
    for reason in result["reasons"]:
        print(f"  - {reason}")
    if result["confidence"] != "high":
        ranked = sorted(result["scores"].items(), key=lambda kv: -kv[1])
        print("  scores: " + ", ".join(f"{g} {s}" for g, s in ranked))
        print(
            "  ask the author, then: cowriter.py route --file "
            f"{args.file} --set GENRE[/REGISTER]"
        )
    return 0


def command_doc(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py doc``: a document's files and evidence weight.

    ``--evidence weak`` marks a document whose text is mostly an agent's
    (the author edited it, but did not write most of it): its records reach
    the digest marked weak, may support a candidate but never justify one
    alone, and never supply a specimen.
    """
    registry = load_registry()
    if args.doc not in registry and args.genre:
        # A document known only from inline log entries, with no file.
        registry[args.doc] = {"root": "", "files": {}}
    if args.doc not in registry:
        raise SystemExit(
            f"doc: no document {args.doc!r}; "
            f"known: {', '.join(sorted(registry))}"
        )
    info = registry[args.doc]
    if args.genre:
        genre_spec(args.genre)
        info["genre"] = args.genre
    if args.evidence:
        info["evidence"] = args.evidence
    if args.note is not None:
        info["evidence_note"] = args.note
    for alias in args.alias or []:
        if alias not in info.setdefault("aliases", []):
            info["aliases"].append(alias)
    if args.genre or args.evidence or args.note is not None or args.alias:
        save_registry(registry)
    print(f"{args.doc}: {info['root'] or '(no repository; inline entries)'}")
    if info.get("genre"):
        print(f"  default genre: {info['genre']}")
    print(
        f"  evidence: {info.get('evidence', 'full')}"
        + (f" ({info['evidence_note']})" if info.get("evidence_note") else "")
    )
    for alias in info.get("aliases", []):
        print(f"  alias: {alias}")
    for relative, meta in sorted(info.get("files", {}).items()):
        print(
            f"  {relative}: {meta.get('genre')}/{meta.get('register')}"
            f" ({meta.get('source')})"
        )
    return 0


def command_homes(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py homes``: other machines' transcripts.

    ``--add DIR`` records a folder laid out like a home directory (for
    example an unpacked export of a laptop), so harvest reads its Claude
    Code, Codex and Antigravity transcripts too.
    """
    path = store_home() / "transcript-homes.json"
    listed = _read_json(path, [])
    if args.add:
        folder = pathlib.Path(args.add).expanduser().resolve()
        if not folder.is_dir():
            raise SystemExit(f"homes: no folder {folder}")
        if all(entry["path"] != str(folder) for entry in listed):
            listed.append({"path": str(folder), "host": args.host})
            _write_json(path, listed)
    for entry in listed:
        host = f" ({entry['host']})" if entry.get("host") else ""
        print(f"{entry['path']}{host}")
    return 0


def command_migrate_profile(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py migrate-profile``."""
    for action in migrate_profile(dry_run=args.dry_run):
        print(("[dry-run] " if args.dry_run else "") + action)
    return 0


def command_status(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py status``."""
    records = _load_records()
    pending = _pending_proposals()
    new = _undigested(records.values())
    if args.brief:
        if pending:
            print(
                f"co-writer: {len(pending)} digest proposal(s) await the "
                f"author's ruling: {pending[0]}"
            )
        return 0
    state = _read_json(store_home() / "state.json", {})
    print(f"store: {store_home()}")
    pdir = profile_dir()
    note = f" -> {pdir.resolve()}" if is_linked(pdir) else ""
    layout = " (version-1 flat layout)" if is_legacy_profile() else ""
    print(f"profile: {pdir}{note}{layout}; core v{layer_version(None)}")
    print(f"last harvest: {state.get('last_harvest', 'never')}")
    print(f"last packet: {state.get('last_packet', 'never')}")
    print(f"last proposal: {state.get('last_proposal', 'never')}")
    by_genre: dict[str, list[dict[str, Any]]] = {}
    for record in records.values():
        by_genre.setdefault(record.get("genre") or "paper", []).append(record)
    undigested = {g: 0 for g in by_genre}
    for record in new:
        undigested[record.get("genre") or "paper"] += 1
    for genre, group in sorted(by_genre.items()):
        kinds: dict[str, int] = {}
        for record in group:
            kinds[record["kind"]] = kinds.get(record["kind"], 0) + 1
        print(
            f"{genre} (v{layer_version(genre)}): {kinds}; edited and not "
            f"yet digested: {undigested[genre]}"
        )
        by_version: dict[str, list[float]] = {}
        for record in group:
            version = record.get("profile_version") or "unlogged"
            by_version.setdefault(version, []).append(record["distance"])
        for version, distances in sorted(by_version.items()):
            mean = sum(distances) / len(distances)
            print(
                f"  {genre} {version:>9}: n={len(distances):3d}  "
                f"mean edit distance {mean:.3f}"
            )
    for path in pending:
        print(f"awaiting ruling: {path}")
    return 0


def command_packet(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py packet``: the digest's reading, per genre.

    One packet per genre with at least one undigested edited record (or
    only ``--genre``). A packet is a directory holding everything its
    digest reads, so the agent that runs it needs access to nothing else:
    the genre's undigested records; the log entries of that genre with a
    Note or Unsure since its last proposal; ``core/`` and ``genre/``,
    copies of both layers' voice profile, counterexamples and lexicon;
    ``other-genres/``, the other overlays' voice profiles, read only, so
    a pattern already ruled in another genre can be proposed for the core;
    and the digest brief. Records are marked digested only when ``file``
    records the proposal. Exit status 0 means at least one packet was
    written (one path per line), 3 means there was nothing to digest.
    """
    home = store_home()
    state = _read_json(home / "state.json", {})
    new = _undigested(_load_records().values())
    by_genre: dict[str, list[dict[str, Any]]] = {}
    for record in new:
        by_genre.setdefault(record.get("genre") or "paper", []).append(record)
    if args.genre:
        by_genre = {args.genre: by_genre.get(args.genre, [])}
    by_genre = {g: rs for g, rs in by_genre.items() if rs}
    if not by_genre:
        last = state.get("last_proposal")
        print(f"nothing to digest: no new edits since {last or 'the start'}")
        return 3
    stamp = _now().replace(":", "")
    last_by_genre = state.setdefault("last_proposal_by_genre", {})
    for genre, group in sorted(by_genre.items()):
        directory = home / "packets" / f"{stamp}-{genre}"
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "pairs.jsonl").open("w", encoding="utf-8") as f:
            for record in sorted(group, key=lambda r: r["delivered_at"]):
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        since = last_by_genre.get(genre) or state.get("last_proposal") or ""
        (directory / "notes.md").write_text(
            "\n\n".join(_notes_since(since, genre)), encoding="utf-8"
        )
        for layer, sub in ((None, "core"), (genre, "genre")):
            (directory / sub).mkdir(exist_ok=True)
            for name in LAYER_FILES:
                (directory / sub / name).write_text(
                    layer_text(name, layer), encoding="utf-8"
                )
        others = directory / "other-genres"
        others.mkdir(exist_ok=True)
        for other in sorted(load_genres()):
            if (
                other != genre
                and (layer_dir(other) / "voice-profile.md").exists()
            ):
                (others / f"{other}.md").write_text(
                    layer_text("voice-profile.md", other), encoding="utf-8"
                )
        weak = {
            doc: info.get("evidence_note", "")
            for doc, info in load_registry().items()
            if info.get("evidence") == "weak"
        }
        _write_json(
            directory / "packet.json",
            {
                "weak_documents": weak,
                "genre": genre,
                "genre_spec": load_genres().get(genre, {}),
                "core_version": layer_version(None),
                "genre_version": layer_version(genre),
                "records": len(group),
            },
        )
        brief = SKILL_DIR / "references" / "digest.md"
        (directory / "digest.md").write_text(
            brief.read_text(encoding="utf-8"), encoding="utf-8"
        )
        print(directory)
    state["last_packet"] = _now()
    _write_json(home / "state.json", state)
    return 0


def _notes_since(since: str, genre: str | None = None) -> list[str]:
    """Returns log entries dated from ``since`` with the author's words."""
    notes = []
    for doc in load_registry():
        for path in sorted((document_dir(doc) / "log").glob("*.md")):
            entry = parse_entry(path)
            if entry is None or entry.meta.get("date", "") < since:
                continue
            if genre and entry.meta.get("genre", "paper") != genre:
                continue
            if entry.sections.get("Note") or entry.sections.get("Unsure"):
                notes.append(entry.render())
    return notes


def command_file(args: argparse.Namespace) -> int:
    """Implements ``cowriter.py file``: records a finished digest proposal.

    Moves ``PACKET/proposal.md`` to ``proposals/<packet name>.md`` and marks
    the packet's records digested, so the next packet of that genre starts
    after them.
    """
    home = store_home()
    packet = pathlib.Path(args.packet).expanduser().resolve()
    proposal = packet / "proposal.md"
    if not proposal.exists():
        raise SystemExit(f"file: no proposal.md in {packet}")
    text = proposal.read_text(encoding="utf-8")
    if "status: pending" not in text:
        raise SystemExit("file: proposal.md lacks 'status: pending' header")
    genre = _read_json(packet / "packet.json", {}).get("genre", "")
    target = home / "proposals" / f"{packet.name}.md"
    target.parent.mkdir(exist_ok=True)
    proposal.replace(target)
    with (packet / "pairs.jsonl").open(encoding="utf-8") as f:
        filed = [json.loads(line) for line in f if line.strip()]
    ids = {record["id"] for record in filed}
    state = _read_json(home / "state.json", {})
    state["digested"] = sorted(set(state.get("digested", [])) | ids)
    state["digested_keys"] = sorted(
        set(state.get("digested_keys", []))
        | {_delivery_key(record) for record in filed}
    )
    state["last_proposal"] = _now()
    if genre:
        state.setdefault("last_proposal_by_genre", {})[genre] = _now()
    _write_json(home / "state.json", state)
    print(target)
    return 0


# ---------------------------------------------------------------------------
# Command line.
# ---------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser(
        "init", help="initialize starter layers or link a private voice dir"
    )
    init.add_argument(
        "--link",
        metavar="DIR",
        help="symlink ~/.co-writer/profile to an existing voice repo directory",
    )
    init.add_argument(
        "--genre", help="initialize (or add) only this genre's overlay"
    )
    init.set_defaults(handler=command_init)

    prof = commands.add_parser(
        "profile", help="show the profile's layers; render one genre"
    )
    prof.add_argument("--genre", help="the genre to show or render")
    prof.add_argument(
        "--render",
        action="store_true",
        help="write core + overlay to ~/.co-writer/rendered/<genre>.md",
    )
    prof.add_argument("--json", action="store_true", help="emit JSON output")
    prof.set_defaults(handler=command_profile)

    rte = commands.add_parser("route", help="which genre a file belongs to")
    rte.add_argument("--file", required=True)
    rte.add_argument("--doc", "--paper", dest="doc")
    rte.add_argument(
        "--set", metavar="GENRE[/REGISTER]", help="record the author's answer"
    )
    rte.add_argument("--json", action="store_true")
    rte.set_defaults(handler=command_route)

    log = commands.add_parser("log", help="record one delivered rewrite")
    log.add_argument("--file", help="the file the text belongs to")
    log.add_argument(
        "--doc", "--paper", dest="doc", help="document id; inline, or override"
    )
    log.add_argument("--genre", help="the genre (default: recorded or routed)")
    log.add_argument("--agent", required=True, choices=AGENTS)
    log.add_argument("--slot", required=True, help="one of the genre's slots")
    log.add_argument(
        "--register", default="", help="one of the genre's registers"
    )
    log.add_argument("--cold-read", default="n/a", choices=("yes", "no", "n/a"))
    log.add_argument(
        "--input", required=True, help="path, '-' for stdin, or text"
    )
    log.add_argument("--output", required=True, help="path or text")
    log.add_argument("--note", help="the author's words on it, verbatim")
    log.add_argument("--unsure", help="passages the writer is least sure of")
    log.add_argument("--session-id", help="the agent's session id")
    log.add_argument("--date", help="ISO timestamp (default: now)")
    log.set_defaults(handler=command_log)

    session = commands.add_parser("session", help="close a session")
    session.add_argument("--file")
    session.add_argument("--doc", "--paper", dest="doc")
    session.add_argument("--genre")
    session.add_argument("--agent", required=True, choices=AGENTS)
    session.add_argument("--register", default="")
    session.add_argument("--asked", required=True)
    session.add_argument("--produced", required=True)
    session.add_argument("--wrong", required=True, help="verbatim, or none")
    session.add_argument("--session-id")
    session.add_argument("--date")
    session.set_defaults(handler=command_session)

    harvest = commands.add_parser("harvest", help="rebuild the pairs")
    harvest.add_argument("--doc", "--paper", dest="doc")
    harvest.add_argument("--rebuild", action="store_true")
    harvest.add_argument(
        "--add",
        action="append",
        metavar="FILE",
        help="register a file for harvesting before anything is logged",
    )
    harvest.set_defaults(handler=command_harvest)

    status = commands.add_parser("status", help="counts and pending rulings")
    status.add_argument("--brief", action="store_true")
    status.set_defaults(handler=command_status)

    packet = commands.add_parser("packet", help="write digest packets")
    packet.add_argument("--genre", help="only this genre's packet")
    packet.set_defaults(handler=command_packet)

    filing = commands.add_parser("file", help="record a digest proposal")
    filing.add_argument("packet", help="the packet directory")
    filing.set_defaults(handler=command_file)

    migrate = commands.add_parser("migrate", help="import old .co-writer dirs")
    migrate.add_argument("dirs", nargs="+")
    migrate.add_argument("--doc", "--paper", dest="doc")
    migrate.add_argument(
        "--delete", action="store_true", help="remove the originals"
    )
    migrate.set_defaults(handler=command_migrate)

    docp = commands.add_parser(
        "doc", help="show a document; mark its evidence weak or full"
    )
    docp.add_argument("doc")
    docp.add_argument("--evidence", choices=("full", "weak"))
    docp.add_argument(
        "--genre", help="the document's default genre (inline entries)"
    )
    docp.add_argument("--note", help="why, in the author's words")
    docp.add_argument(
        "--alias",
        action="append",
        metavar="PATH",
        help="the path this repository had on another machine",
    )
    docp.set_defaults(handler=command_doc)

    homes = commands.add_parser(
        "homes", help="list or add other machines' transcript folders"
    )
    homes.add_argument("--add", metavar="DIR", help="a home-like folder")
    homes.add_argument("--host", default="", help="the machine it came from")
    homes.set_defaults(handler=command_homes)

    mprof = commands.add_parser(
        "migrate-profile",
        help="move a version-1 flat profile into core/ + genres/paper/",
    )
    mprof.add_argument("--dry-run", action="store_true")
    mprof.set_defaults(handler=command_migrate_profile)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Runs the command line."""
    args = _parser().parse_args(argv)
    load_registry()  # Migrates a version-1 store before any command runs.
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
