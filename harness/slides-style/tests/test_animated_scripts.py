"""Unit tests for new_deck.py, check_scenes.py, and SKILL.md in slides-style."""

import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest
import yaml

SKILL_DIR = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
EVAL_INPUTS = SKILL_DIR / "evals" / "review-scenes" / "input"
NODE_MODULES = SKILL_DIR / "node_modules"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_skill_description_within_agent_skills_spec_limit() -> None:
    """SKILL.md YAML description stays within the 1024-char Agent Skills cap."""
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    _, fm_text, _ = text.split("---", 2)
    meta = yaml.safe_load(fm_text)
    desc = meta["description"]
    assert isinstance(desc, str)
    assert len(desc) <= 1024, f"description length {len(desc)} > 1024"


def test_check_scenes_matches_review_scenes_eval_inputs() -> None:
    """Existing eval inputs A, B, C produce exact expected rule sets."""
    cs = _load("check_scenes")
    a_rules = sorted({f["rule"] for f in cs.check(EVAL_INPUTS / "A")})
    b_rules = sorted({f["rule"] for f in cs.check(EVAL_INPUTS / "B")})
    c_rules = sorted({f["rule"] for f in cs.check(EVAL_INPUTS / "C")})
    assert a_rules == []
    assert b_rules == ["missing-await", "sync-tex", "timer"]
    assert c_rules == ["raw-color", "sync-scene", "unknown-scene"]


def test_check_scenes_modular_reexports_default_quotes_and_urls(
    tmp_path: pathlib.Path,
) -> None:
    """Handles repeated re-exports, default exports, single quotes, and URLs."""
    (tmp_path / "index.html").write_text(
        "<section data-scene='one'></section>\n"
        "<section data-scene='two'></section>\n"
        "<section data-scene='defScene'></section>\n"
        "<section data-scene='reImported'></section>\n"
        "<section data-scene='fakeInString'></section>\n"
        "<section data-scene='missingSingle'></section>\n"
        "<section><p>Prose with an em\u2014dash</p></section>\n",
        encoding="utf-8",
    )
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "multi.js").write_text(
        'export async function one(s) {\n'
        '  const fake = "export async function fakeInString(s) {}";\n'
        '  await TexText.create("Date.now and s.play()");\n'
        '  const url = "https://example.org/a"; s.play(new Write(url));\n'
        '  await TexText.create("8.7% biased --- 4000 \\AAbreak");\n'
        '}\n'
        'export async function two(s) { await s.wait(0.1); }\n'
        'export async function reImported(s) { await s.wait(0.1); }\n',
        encoding="utf-8",
    )
    (tmp_path / "scenes" / "def.js").write_text(
        "export default async function (s) { await s.wait(0.1); }\n",
        encoding="utf-8",
    )
    # Repeated re-exports, default alias, and import+local export with ?v=.
    (tmp_path / "scenes.js").write_text(
        'import { reImported } from "./scenes/multi.js?v=123";\n'
        'export { reImported };\n'
        'export { one } from "./scenes/multi.js";\n'
        'export { two } from "./scenes/multi.js";\n'
        'export { default as defScene } from "./scenes/def.js";\n',
        encoding="utf-8",
    )

    cs = _load("check_scenes")
    findings = cs.check(tmp_path)
    unknowns = sorted(
        f["detail"] for f in findings if f["rule"] == "unknown-scene"
    )
    assert unknowns == [
        'data-scene="fakeInString" has no export',
        'data-scene="missingSingle" has no export',
    ]
    rules = {f["rule"] for f in findings}
    assert "missing-await" in rules
    assert "timer" not in rules
    assert "tex-pitfall" in rules
    assert "em-dash" in rules
    assert any(f.get("file") == "scenes/multi.js" for f in findings)


def test_new_deck_scaffolds_static_rejects_dark_and_idempotent_cache_bust(
    tmp_path: pathlib.Path,
) -> None:
    """Tests deck scaffolding, dark-static rejection, and cache-busting."""
    if not NODE_MODULES.is_dir():
        pytest.skip("node_modules not installed in harness/slides-style")
    # Static + dark is rejected cleanly.
    bad = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "new_deck.py"),
            str(tmp_path / "bad-static-dark"),
            "--title",
            "Bad",
            "--mode",
            "static",
            "--theme",
            "dark",
            "--vendor-from",
            str(NODE_MODULES),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0

    combos = (
        ("animated", "light"),
        ("animated", "dark"),
        ("static", "light"),
    )
    for mode, theme in combos:
        out = tmp_path / f"{mode}-{theme}"
        res = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "new_deck.py"),
                str(out),
                "--title",
                "Test Talk",
                "--theme",
                theme,
                "--mode",
                mode,
                "--vendor-from",
                str(NODE_MODULES),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        assert (out / ".nojekyll").is_file()
        assert (out / "motion" / "LICENSE-manim.txt").is_file()
        chk = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "check_scenes.py"),
                str(out),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert chk.returncode == 0, chk.stdout + chk.stderr
        assert json.loads(chk.stdout) == []

    # Auto --cache-bust is idempotent and stamps transitive motion/*.js imports.
    nd = _load("new_deck")
    target = tmp_path / "animated-light"
    tok1 = nd.stamp_cache_bust(target)
    tok2 = nd.stamp_cache_bust(target)
    assert tok1 == tok2
    motion_idx = (target / "motion" / "index.js").read_text(encoding="utf-8")
    assert f'./render.js?v={tok1}"' in motion_idx
    assert f'deck.js?v={tok1}"' in (target / "index.html").read_text(
        encoding="utf-8"
    )
    # Changing a transitive motion file changes the auto hash.
    render_p = target / "motion" / "render.js"
    render_p.write_text(
        render_p.read_text(encoding="utf-8") + "\n// bump\n", encoding="utf-8"
    )
    tok3 = nd.stamp_cache_bust(target)
    assert tok3 != tok1

    # Invalid explicit token raises ValueError.
    try:
        nd.stamp_cache_bust(target, 'bad"token')
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for unsafe cache-bust token")
