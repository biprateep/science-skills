"""Genres: routing, layered profiles, migration and per-genre harvesting."""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import types

SKILL = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"


def _load(name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _env(tmp_path: pathlib.Path) -> dict[str, str]:
    env = {
        key: val
        for key, val in os.environ.items()
        if key not in ("CO_WRITER_HOME", "CO_WRITER_PROFILE_DIR")
    }
    env["CO_WRITER_HOME"] = str(tmp_path / "store")
    return env


def _run(
    args: list[str], env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "cowriter.py"), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_genres_file_is_consistent() -> None:
    """Every genre has slots, registers, a default register and a starter."""
    genres = json.loads((SKILL / "references" / "genres.json").read_text())
    names = [name for name in genres if not name.startswith("_")]
    assert {"paper", "tutorial", "blog", "grant", "book", "application"} <= set(
        names
    )
    for name in names:
        spec = genres[name]
        assert spec["slots"] and spec["registers"], name
        assert spec["default_register"] in spec["registers"], name
        assert (
            SKILL / "references" / "templates" / "genres" / f"{name}.md"
        ).is_file()


def test_route_by_signals_and_by_the_author(tmp_path: pathlib.Path) -> None:
    """Signals pick a genre; a weak score asks; --set is remembered."""
    env = _env(tmp_path)
    repo = tmp_path / "proj"
    (repo / "docs").mkdir(parents=True)
    (repo / "paper").mkdir()
    (repo / "proposals").mkdir()
    notebook = repo / "docs" / "intro.py"
    notebook.write_text("# %% [markdown]\n# # Intro\n\n# %%\nimport numpy\n")
    paper = repo / "paper" / "main.tex"
    paper.write_text(
        "\\documentclass{aastex7}\n\\begin{abstract}x\\end{abstract}\n"
    )
    grant = repo / "proposals" / "nsf.tex"
    grant.write_text(
        "\\section{Broader Impacts}\n\\section{Intellectual Merit}\n"
    )
    letter = repo / "notes.md"
    letter.write_text(
        "Dear Search Committee,\n\n"
        "I am writing to apply for the faculty position.\n"
    )
    loose = repo / "misc.tex"
    loose.write_text("Some text.\n")

    def route(path: pathlib.Path) -> dict:
        result = _run(["route", "--file", str(path), "--json"], env)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    assert route(notebook)["genre"] == "tutorial"
    assert route(notebook)["register"] == "notebook"
    assert route(paper)["genre"] == "paper"
    assert route(paper)["confidence"] == "high"
    assert route(grant)["genre"] == "grant"
    assert route(letter)["genre"] == "application"
    weak = route(loose)
    assert weak["confidence"] in ("low", "medium")

    set_result = _run(
        ["route", "--file", str(loose), "--set", "book/popular"], env
    )
    assert set_result.returncode == 0, set_result.stderr
    remembered = route(loose)
    assert (remembered["genre"], remembered["register"]) == ("book", "popular")
    assert remembered["source"] == "registry"
    bad = _run(["route", "--file", str(loose), "--set", "book/journal"], env)
    assert bad.returncode != 0


def test_log_validates_slots_per_genre(tmp_path: pathlib.Path) -> None:
    """A log entry takes the file's genre and only that genre's slots."""
    env = _env(tmp_path)
    page = tmp_path / "docs" / "guide.md"
    page.parent.mkdir()
    page.write_text("# Guide\n\nSome prose here.\n")
    _run(["route", "--file", str(page), "--set", "tutorial/guide"], env)
    common = [
        "log",
        "--file",
        str(page),
        "--agent",
        "other",
        "--input",
        "a",
        "--output",
        "b",
    ]
    wrong = _run([*common, "--slot", "abstract"], env)
    assert wrong.returncode != 0
    assert "tutorial" in wrong.stderr
    right = _run([*common, "--slot", "step"], env)
    assert right.returncode == 0, right.stderr
    entry = pathlib.Path(right.stdout.strip()).read_text()
    assert "genre: tutorial" in entry
    assert "register: guide" in entry
    assert "core_version: 0.0.0" in entry
    inline = _run(
        [
            "log",
            "--doc",
            "blogdoc",
            "--agent",
            "other",
            "--slot",
            "hook",
            "--input",
            "a",
            "--output",
            "b",
        ],
        env,
    )
    assert inline.returncode != 0  # Inline mode needs --genre.
    inline = _run(
        [
            "log",
            "--doc",
            "blogdoc",
            "--genre",
            "blog",
            "--agent",
            "other",
            "--slot",
            "hook",
            "--input",
            "a",
            "--output",
            "b",
        ],
        env,
    )
    assert inline.returncode == 0, inline.stderr


def test_render_layers_and_overrides(tmp_path: pathlib.Path) -> None:
    """The rendered profile is core then overlay, headings nested."""
    env = _env(tmp_path)
    assert _run(["init"], env).returncode == 0
    profile = tmp_path / "store" / "profile"
    (profile / "core" / "voice-profile.md").write_text(
        "# Core\n**Version:** 0.2.0\n## Never\n- Contractions. `HARD`\n"
    )
    (profile / "genres" / "blog" / "voice-profile.md").write_text(
        "# Blog\n**Version:** 0.1.0\n"
        "## Overrides core\n- Contractions are fine.\n"
    )
    result = _run(["profile", "--genre", "blog", "--render", "--json"], env)
    assert result.returncode == 0, result.stderr
    rendered = pathlib.Path(
        json.loads(result.stdout)["rendered"]["voice_profile"]
    )
    text = rendered.read_text()
    assert text.index("Part I — core") < text.index("Part II — genre: blog")
    assert text.index("- Contractions. `HARD`") < text.index(
        "- Contractions are fine."
    )
    assert "### Never" in text and "### Overrides core" in text
    assert "core 0.2.0 + blog 0.1.0" in text


def test_new_genre_from_init(tmp_path: pathlib.Path) -> None:
    """Init --genre adds a genre the engine does not know."""
    env = _env(tmp_path)
    assert _run(["init"], env).returncode == 0
    added = _run(["init", "--genre", "talk"], env)
    assert added.returncode == 0, added.stderr
    overlay = tmp_path / "store" / "profile" / "genres" / "talk"
    assert (overlay / "genre.json").is_file()
    assert "talk" in (overlay / "voice-profile.md").read_text()
    shown = _run(["profile", "--json"], env)
    assert "talk" in json.loads(shown.stdout)["layers"]


def test_migrate_flat_profile_into_paper_overlay(
    tmp_path: pathlib.Path,
) -> None:
    """A version-1 profile becomes genres/paper/, history kept in git."""
    env = _env(tmp_path)
    voice = tmp_path / "voice"
    voice.mkdir()
    for name, text in (
        ("voice-profile.md", "# Voice\n**Version:** 0.4.0\n"),
        ("counterexamples.md", "# C\n"),
        ("lexicon.json", '{"never": [], "allow": []}'),
        ("interview.md", "# I\n"),
        ("README.md", "# readme\n"),
    ):
        (voice / name).write_text(text)
    git = ["git", "-C", str(voice), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "v1"], check=True)
    env["CO_WRITER_PROFILE_DIR"] = str(voice)

    legacy = json.loads(_run(["profile", "--json"], env).stdout)
    assert legacy["legacy_layout"] is True
    assert legacy["layers"]["paper"]["version"] == "0.4.0"

    moved = _run(["migrate-profile"], env)
    assert moved.returncode == 0, moved.stderr
    assert (voice / "genres" / "paper" / "voice-profile.md").is_file()
    assert (voice / "genres" / "paper" / "interview.md").is_file()
    assert (voice / "README.md").is_file()
    assert (voice / "core" / "voice-profile.md").is_file()
    status = subprocess.run(
        [*git, "status", "--short"], capture_output=True, text=True, check=True
    ).stdout
    assert "R  voice-profile.md -> genres/paper/voice-profile.md" in status
    after = json.loads(_run(["profile", "--json"], env).stdout)
    assert after["legacy_layout"] is False
    assert after["layers"]["paper"]["version"] == "0.4.0"


def test_store_v1_registry_is_migrated(tmp_path: pathlib.Path) -> None:
    """papers.json and papers/ become documents.json and documents/."""
    env = _env(tmp_path)
    store = tmp_path / "store"
    (store / "papers" / "mydoc" / "log").mkdir(parents=True)
    repo = tmp_path / "mydoc"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "a.ipynb").write_text('{"cells": []}')
    (repo / "main.tex").write_text("\\documentclass{mnras}\n")
    (store / "papers.json").write_text(
        json.dumps(
            {
                "mydoc": {
                    "root": str(repo),
                    "files": ["main.tex", "docs/a.ipynb"],
                }
            }
        )
    )
    result = _run(["status"], env)
    assert result.returncode == 0, result.stderr
    registry = json.loads((store / "documents.json").read_text())
    files = registry["mydoc"]["files"]
    assert files["main.tex"]["genre"] == "paper"
    assert files["docs/a.ipynb"]["genre"] == "tutorial"
    assert (store / "documents" / "mydoc" / "log").is_dir()
    assert not (store / "papers.json").exists()


CARD = (
    "Every public class and function, from the docstrings, "
    "with all the details."
)
PROSE = (
    "The models are never fine-tuned and you hand them labelled rows as "
    "context."
)


def test_text_units_by_format() -> None:
    """Only prose becomes a unit: code, options, front matter never do."""
    cw = _load("cowriter")
    markdown = (
        "---\ntitle: x\n---\n# Title\n\n"
        "::::{grid} 2\n:::{grid-item-card} API\n:link: autoapi/index\n"
        "Every public class and function, from the docstrings, "
        "with all the details.\n"
        ":::\n::::\n\n"
        "```python\n"
        "x = fit(model, data, with_many, arguments, here, too, ok, now)\n"
        "```\n\n"
        "| a | b | c | d | e | f | g | h | i | j | k | l |\n|---|---|\n\n"
        + PROSE
        + "\n"
    )
    units = cw.text_units(markdown, fmt="md")
    assert units == [
        CARD,
        PROSE,
    ]
    percent = (
        "# %% [markdown]\n# ## Loading\n#\n"
        "# We load the catalog and split it into a context set and a query "
        "set.\n\n"
        "# %%\n"
        "# a code comment that is long enough to look like a paragraph\n"
        "x = 1\n"
    )
    assert cw.text_units(percent, fmt="py") == [
        "We load the catalog and split it into a context set and a query set."
    ]
    unit = cw.text_units(percent, fmt="py")[0]
    assert cw._guess_slot(unit, percent, "py") == "loading"
    notebook = json.dumps(
        {
            "cells": [
                {
                    "cell_type": "markdown",
                    "source": [
                        "Now we train the perceptron on the ",
                        "two features and watch the loss fall.",
                    ],
                },
                {
                    "cell_type": "code",
                    "source": "print('a long code line with many words')",
                },
            ]
        }
    )
    assert cw.text_units(notebook, fmt="ipynb") == [
        "Now we train the perceptron on the two features and watch the "
        "loss fall."
    ]
    assert cw.file_format("a/b.ipynb") == "ipynb"
    assert cw.file_format("x.qmd") == "md"
    assert cw.file_format("main.tex") == "tex"


def test_harvest_pairs_per_file_and_packets_per_genre(
    tmp_path: pathlib.Path,
) -> None:
    """Two files of two genres yield records, and one packet each."""
    env = _env(tmp_path)
    repo = tmp_path / "proj"
    (repo / "docs").mkdir(parents=True)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    tex = repo / "main.tex"
    page = repo / "docs" / "guide.md"
    delivered_tex = (
        "We find that the estimator recovers the true redshift "
        "distribution with a small bias across all bins."
    )
    delivered_md = (
        "You load the catalog first, then you split it into a "
        "context set and a query set for the model."
    )
    tex.write_text(
        "\\documentclass{aastex7}\n\\begin{document}\n\n"
        + delivered_tex
        + "\n\n\\end{document}\n"
    )
    page.write_text("# Guide\n\n" + delivered_md + "\n")
    for path, slot, text in (
        (tex, "results", delivered_tex),
        (page, "step", delivered_md),
    ):
        _run(
            [
                "route",
                "--file",
                str(path),
                "--set",
                "paper" if path.suffix == ".tex" else "tutorial",
            ],
            env,
        )
        result = _run(
            [
                "log",
                "--file",
                str(path),
                "--agent",
                "other",
                "--slot",
                slot,
                "--input",
                "draft",
                "--output",
                text,
                "--date",
                "2026-01-01T10:00",
            ],
            env,
        )
        assert result.returncode == 0, result.stderr
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run(
        [*git, "commit", "-qm", "agent draft", "--date", "2026-01-01T11:00:00"],
        check=True,
    )
    tex.write_text(tex.read_text().replace("a small bias", "a negligible bias"))
    page.write_text(
        page.read_text().replace(
            "You load the catalog first, then you split",
            "First load the catalog, then split",
        )
    )
    env_commit = dict(env, GIT_COMMITTER_DATE="2026-01-02T11:00:00")
    subprocess.run(
        [
            *git,
            "commit",
            "-qam",
            "author edits",
            "--date",
            "2026-01-02T11:00:00",
        ],
        check=True,
        env=env_commit,
    )
    harvest = _run(["harvest"], env)
    assert harvest.returncode == 0, harvest.stderr
    records = [
        json.loads(line)
        for line in (tmp_path / "store" / "pairs.jsonl")
        .read_text()
        .splitlines()
    ]
    edited = {r["genre"]: r for r in records if r["kind"] == "edited"}
    assert set(edited) == {"paper", "tutorial"}
    assert edited["paper"]["file"] == "main.tex"
    assert edited["tutorial"]["file"] == "docs/guide.md"
    assert "negligible" in edited["paper"]["accepted"]

    packets = _run(["packet"], env)
    assert packets.returncode == 0, packets.stderr
    dirs = [pathlib.Path(line) for line in packets.stdout.split()]
    assert sorted(d.name.rsplit("-", 1)[1] for d in dirs) == [
        "paper",
        "tutorial",
    ]
    for directory in dirs:
        meta = json.loads((directory / "packet.json").read_text())
        assert (directory / "core" / "voice-profile.md").is_file()
        assert (directory / "genre" / "voice-profile.md").is_file()
        assert meta["genre"] not in [
            p.stem for p in (directory / "other-genres").iterdir()
        ]
        records = [
            json.loads(line)
            for line in (directory / "pairs.jsonl").read_text().splitlines()
        ]
        assert {r["genre"] for r in records} == {meta["genre"]}
        (directory / "proposal.md").write_text("---\nstatus: pending\n---\n")
        assert _run(["file", str(directory)], env).returncode == 0
    assert _run(["packet"], env).returncode == 3


def test_check_fixed_markdown_and_notebooks(tmp_path: pathlib.Path) -> None:
    """Code, links and roles are fixed items; prose rewording is not."""
    checker = _load("check_fixed")
    before = tmp_path / "a.md"
    before.write_text(
        "## Fit\n\nWe fit a {class}`~lazy.Model` to 1,000 rows "
        "([docs](https://x.org/a)). Set `n=8`.\n\n"
        "```python\nm = Model(n=8)\n```\n"
    )
    reworded = tmp_path / "b.md"
    reworded.write_text(before.read_text().replace("We fit", "Now fit"))
    assert checker.main([str(before), str(reworded)]) == 0
    for old, new, kind in (
        ("Model(n=8)", "Model(n=4)", "code"),
        ("`n=8`", "`n=4`", "code"),
        ("https://x.org/a", "https://x.org/b", "link"),
        ("{class}`~lazy.Model`", "{class}`~lazy.Other`", "role"),
        ("## Fit", "## Fitting", "heading"),
    ):
        changed = tmp_path / "c.md"
        changed.write_text(before.read_text().replace(old, new))
        assert (
            checker.collect(str(before))[kind]
            != checker.collect(str(changed))[kind]
        )
        assert checker.main([str(before), str(changed)]) == 1
    nb = tmp_path / "n.ipynb"
    nb2 = tmp_path / "m.ipynb"
    cells = [
        {"cell_type": "markdown", "source": "We train it."},
        {"cell_type": "code", "source": "fit(x, 3)"},
    ]
    nb.write_text(json.dumps({"cells": cells}))
    cells[1]["source"] = "fit(x, 4)"
    nb2.write_text(json.dumps({"cells": cells}))
    assert checker.main([str(nb), str(nb2)]) == 1
    percent = tmp_path / "p.py"
    percent2 = tmp_path / "q.py"
    percent.write_text(
        "# %% [markdown]\n# We train it at 50% rate.\n\n# %%\nfit(x, 3)\n"
    )
    percent2.write_text(
        "# %% [markdown]\n# Then we train it at 50% rate.\n\n# %%\nfit(x, 3)\n"
    )
    assert checker.main([str(percent), str(percent2)]) == 0


def test_check_mannered_layers_core_and_genre(tmp_path: pathlib.Path) -> None:
    """A genre lexicon adds bans and can allow what the core bans."""
    mannered = _load("check_mannered")
    profile = tmp_path / "profile"
    (profile / "core").mkdir(parents=True)
    (profile / "genres" / "blog").mkdir(parents=True)
    (profile / "core" / "lexicon.json").write_text(
        json.dumps({"never": [[r"\bdon't\b", "do not"]], "allow": []})
    )
    (profile / "genres" / "blog" / "lexicon.json").write_text(
        json.dumps(
            {"never": [[r"\bsynergy\b", "(delete)"]], "allow": [r"\bdon't\b"]}
        )
    )
    sample = tmp_path / "post.md"
    sample.write_text("We don't need synergy.\n\n```\ndon't synergy\n```\n")
    core_only = {h[2] for h in mannered.hits(sample, profile_dir=profile)[0]}
    assert core_only == {"don't"}
    blog = {
        h[2]
        for h in mannered.hits(sample, profile_dir=profile, genre="blog")[0]
    }
    assert blog == {"synergy"}


def test_agent_commits_are_deliveries(tmp_path: pathlib.Path) -> None:
    """A commit an agent made pairs with the author's next commit."""
    cw = _load("cowriter")
    repo = tmp_path / "grant"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    tex = repo / "main.tex"
    agent = (
        "This project will build the intelligent infrastructure needed for "
        "the next generation of discovery in astronomy."
    )
    tex.write_text(agent + "\n")
    subprocess.run([*git, "add", "."], check=True)
    env = dict(os.environ, GIT_COMMITTER_DATE="2026-01-01T10:00:00")
    subprocess.run(
        [*git, "commit", "-qm", "initial draft from gemini"],
        check=True,
        env=env,
    )
    tex.write_text(agent.replace("intelligent infrastructure", "tools") + "\n")
    env = dict(os.environ, GIT_COMMITTER_DATE="2026-01-02T10:00:00")
    subprocess.run(
        [*git, "commit", "-qam", "manual edits"], check=True, env=env
    )
    events = list(cw.events_from_git(repo, "main.tex"))
    assert [e.kind for e in events].count("deliver") == 1
    records = cw.build_records("grant", events, "tex", "grant", "main.tex")
    edited = [r for r in records if r["kind"] == "edited"]
    assert len(edited) == 1
    assert edited[0]["delivered_from"].startswith("git:")
    assert "manual edits" in edited[0]["accepted_from"]
    assert "build the tools needed" in edited[0]["accepted"]


def test_weak_evidence_documents(tmp_path: pathlib.Path) -> None:
    """A document marked weak passes the mark to its records and packets."""
    env = _env(tmp_path)
    repo = tmp_path / "pkg"
    (repo / "docs").mkdir(parents=True)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    page = repo / "docs" / "index.md"
    text = (
        "You hand the models labelled rows as context and they answer "
        "queries in one forward pass."
    )
    page.write_text("# Index\n\n" + text + "\n")
    _run(["route", "--file", str(page), "--set", "tutorial/guide"], env)
    logged = _run(
        [
            "log",
            "--file",
            str(page),
            "--agent",
            "other",
            "--slot",
            "concept",
            "--input",
            "x",
            "--output",
            text,
            "--date",
            "2026-01-01T10:00",
        ],
        env,
    )
    assert logged.returncode == 0, logged.stderr
    page.write_text(page.read_text().replace("labelled rows", "rows"))
    marked = _run(
        ["doc", "pkg", "--evidence", "weak", "--note", "agent-written"], env
    )
    assert marked.returncode == 0, marked.stderr
    assert "weak (agent-written)" in marked.stdout
    assert _run(["harvest"], env).returncode == 0
    store = tmp_path / "store"
    records = [
        json.loads(line)
        for line in (store / "pairs.jsonl").read_text().splitlines()
    ]
    assert records and all(r["evidence"] == "weak" for r in records)
    packet = _run(["packet"], env)
    assert packet.returncode == 0, packet.stderr
    meta = json.loads(
        (pathlib.Path(packet.stdout.split()[0]) / "packet.json").read_text()
    )
    assert meta["weak_documents"] == {"pkg": "agent-written"}
    inline = _run(["doc", "notes", "--genre", "blog"], env)
    assert inline.returncode == 0, inline.stderr
    entry = _run(
        [
            "log",
            "--doc",
            "notes",
            "--agent",
            "other",
            "--slot",
            "hook",
            "--input",
            "a",
            "--output",
            "b",
        ],
        env,
    )
    assert entry.returncode == 0, entry.stderr
    assert "genre: blog" in pathlib.Path(entry.stdout.strip()).read_text()


def test_other_machine_transcripts_and_aliases(tmp_path: pathlib.Path) -> None:
    """A repo edited on another machine pairs with that machine's logs."""
    env = _env(tmp_path)
    env["HOME"] = str(tmp_path / "home")  # No local transcripts.
    elsewhere = "/home/someone/Documents/statement"
    delivered = (
        "My research program builds statistical methods that let large "
        "surveys measure what they were built to measure, with honest "
        "uncertainties attached to every number."
    )
    accepted = (
        "My research builds statistical methods that let large surveys "
        "measure what they were designed to measure, with honest "
        "uncertainties on every number."
    )
    export = tmp_path / "export"
    session = export / ".claude" / "projects" / "-home-someone" / "s1.jsonl"
    session.parent.mkdir(parents=True)
    session.write_text(
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-11-20T15:00:00Z",
                "cwd": elsewhere,
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "t1",
                            "name": "Write",
                            "input": {
                                "file_path": f"{elsewhere}/research.md",
                                "content": f"# Research\n\n{delivered}\n",
                            },
                        }
                    ],
                },
            }
        )
        + "\n"
    )
    repo = tmp_path / "clone"
    repo.mkdir()
    (repo / "research.md").write_text(f"# Research\n\n{accepted}\n")
    assert (
        _run(
            [
                "route",
                "--file",
                str(repo / "research.md"),
                "--set",
                "application/research-statement",
            ],
            env,
        ).returncode
        == 0
    )
    homes = _run(["homes", "--add", str(export), "--host", "laptop"], env)
    assert homes.returncode == 0 and "(laptop)" in homes.stdout
    harvest = _run(["harvest"], env)
    assert harvest.returncode == 0, harvest.stderr
    pairs = tmp_path / "store" / "pairs.jsonl"
    assert not pairs.exists() or not pairs.read_text().strip()
    doc = _run(["doc", "clone", "--alias", elsewhere], env)
    assert doc.returncode == 0 and f"alias: {elsewhere}" in doc.stdout
    harvest = _run(["harvest", "--rebuild"], env)
    assert harvest.returncode == 0, harvest.stderr
    records = [
        json.loads(line) for line in pairs.read_text().splitlines() if line
    ]
    edited = [r for r in records if r["kind"] == "edited"]
    assert len(edited) == 1
    assert edited[0]["genre"] == "application"
    assert "designed to measure" in edited[0]["accepted"]


def test_route_caps_prose_poor_scripts(tmp_path: pathlib.Path) -> None:
    """A py:percent analysis script is not routed above low."""
    env = _env(tmp_path)
    repo = tmp_path / "proj"
    (repo / "docs").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    script = repo / "explore.py"
    script.write_text(
        "# %% [markdown]\n# # Explore\n\n# %%\nimport numpy as np\n"
        "x = np.arange(10)\n"
    )
    found = json.loads(
        _run(["route", "--file", str(script), "--json"], env).stdout
    )
    assert found["confidence"] == "low"
    assert any("probably analysis code" in r for r in found["reasons"])
    prose = " ".join(["The estimator weights each galaxy by its density."] * 30)
    guide = repo / "docs" / "guide.py"
    guide.write_text(
        f"# %% [markdown]\n# # Guide\n#\n# {prose}\n\n# %%\nx = 1\n"
    )
    found = json.loads(
        _run(["route", "--file", str(guide), "--json"], env).stdout
    )
    assert found["genre"] == "tutorial" and found["confidence"] == "high"


def test_script_edits_are_never_the_authors() -> None:
    """A file seen after an agent's script edit is the agent's delivery."""
    cw = _load("cowriter")
    command = (
        "python3 - <<'EOF'\np='main.tex'; t=open(p).read()\n"
        "ab={'The Astrophysical Journal':'ApJ'}\n"
        "for k,v in ab.items(): t=t.replace(k,v)\n"
        "open(p,'w').write(t)\nEOF"
    )
    cw._REGISTERED["/repo"] = frozenset({"main.tex"})
    mentions = cw._doc_mentions(command, "/repo")
    assert mentions == ["main.tex"]
    opaque = cw._opaque_writes(
        command, mentions, "2026-10-01T15:00:00", "s#1", "claude-code"
    )
    assert [e.flag for e in opaque] == ["opaque"]
    agent = (
        "We will build a search engine for astronomical archives that "
        "answers questions in plain language for every survey we know of."
    )
    author = (
        "We will build a search engine for astronomical archives that "
        "answers plain-language questions for every survey we know of."
    )
    events = [
        *opaque,
        cw.Event(
            "2026-10-01T15:27:00",
            "observe",
            agent,
            "log:input",
            file="main.tex",
        ),
        cw.Event(
            "2026-10-02T09:00:00",
            "observe",
            author,
            "git:abc author",
            file="main.tex",
        ),
    ]
    resolved = cw._resolve_opaque(events)
    assert [e.kind for e in resolved] == ["deliver", "observe"]
    assert resolved[0].agent == "claude-code"
    records = cw.build_records("grant", events, "tex", "grant", "main.tex")
    assert len(records) == 1 and records[0]["kind"] == "edited"
    assert records[0]["delivered"].startswith("We will build")
    assert "plain-language questions" in records[0]["accepted"]
    assert not cw._opaque_writes(
        "grep -n Summary main.tex", ["main.tex"], "t", "s", "a"
    )


def test_new_harvester_replaces_old_pairings(tmp_path: pathlib.Path) -> None:
    """Records from an older harvester do not survive a harvest."""
    env = _env(tmp_path)
    store = tmp_path / "store"
    store.mkdir()
    root = tmp_path / "doc"
    root.mkdir()
    (store / "documents.json").write_text(
        json.dumps({"doc": {"root": str(root), "files": {}}})
    )
    old = {
        "id": "abc123abc123",
        "document": "doc",
        "genre": "paper",
        "kind": "edited",
        "delivered": "x",
        "accepted": "y",
        "delivered_at": "2026-10-01T10:00:00",
        "distance": 0.5,
    }
    (store / "pairs.jsonl").write_text(json.dumps(old) + "\n")
    (store / "state.json").write_text(json.dumps({"harvester": "0.0"}))
    assert _run(["harvest"], env).returncode == 0
    assert "abc123abc123" not in (store / "pairs.jsonl").read_text()
    state = json.loads((store / "state.json").read_text())
    assert state["harvester"] != "0.0"
