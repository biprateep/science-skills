"""Tests for the Zensical documentation site and repository hygiene."""

import pathlib
import re
import shutil
import subprocess
import tomllib
from typing import Any

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
ZENSICAL_CONFIG = REPO_ROOT / "zensical.toml"
DOCS_DIR = REPO_ROOT / "docs"
INDEX_MD = DOCS_DIR / "index.md"
DOCS_README = DOCS_DIR / "README.md"
DOCS_REQUIREMENTS = DOCS_DIR / "requirements.txt"
HARNESS_DIR = REPO_ROOT / "harness"

OBSOLETE_DOC_PATHS = (
    REPO_ROOT / "mkdocs.yml",
    DOCS_DIR / "build.py",
    DOCS_DIR / "template.html",
    DOCS_DIR / "index.html",
    DOCS_DIR / ".nojekyll",
    DOCS_DIR / "assets",
    DOCS_DIR / "content",
)

HARNESS_LINK_PATTERN = re.compile(
    r"\]\([^)]*harness/([a-z0-9][a-z0-9_-]*)/SKILL\.md\)"
)
REQUIREMENT_ZENSICAL_PATTERN = re.compile(
    r"^zensical\s*(?:==|>=|<=|~=|!=|>|<)",
    re.IGNORECASE,
)
STALE_MKDOCS_PATTERN = re.compile(
    r"\b(?:mkdocs\.yml|mkdocs-material)\b",
    re.IGNORECASE,
)
FORBIDDEN_LEAK_PATTERNS = (
    ("Linux home path", re.compile(r"/home/[A-Za-z0-9._-]+/")),
    ("macOS home path", re.compile(r"/Users/[A-Za-z0-9._-]+/")),
    ("Windows home path", re.compile(r"C:\\Users\\")),
    ("GitHub classic PAT", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("GitHub fine-grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    (
        "OpenAI/Anthropic key",
        re.compile(r"\bsk-(?:ant|proj)-[A-Za-z0-9_-]{16,}"),
    ),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
FABRICATED_BENCHMARK_PATTERN = re.compile(
    r"\b(?:TBD|FIXME|PLACEHOLDER|DUMMY|MOCK|XXX)\b",
    re.IGNORECASE,
)


def _load_zensical_config() -> dict[str, Any]:
    """Loads zensical.toml with the Python standard library TOML parser.

    Returns:
        Parsed top-level TOML table from zensical.toml.
    """
    with ZENSICAL_CONFIG.open("rb") as handle:
        data = tomllib.load(handle)
    assert isinstance(data, dict), "zensical.toml must contain a TOML table"
    return data


def _extract_nav_paths(nav: Any) -> set[str]:
    """Recursively extracts Markdown page paths declared in zensical.toml nav.

    Args:
        nav: Value of ``project.nav`` (or a nested section inside it).

    Returns:
        Set of relative page paths referenced in ``nav``.
    """
    paths: set[str] = set()
    if isinstance(nav, str):
        paths.add(nav)
    elif isinstance(nav, list):
        for item in nav:
            paths.update(_extract_nav_paths(item))
    elif isinstance(nav, dict):
        for value in nav.values():
            paths.update(_extract_nav_paths(value))
    return paths


def _discover_harness_slugs() -> set[str]:
    """Discovers every harness directory under harness/ containing SKILL.md.

    Returns:
        Set of harness directory names containing a SKILL.md file.
    """
    return {
        entry.name
        for entry in HARNESS_DIR.iterdir()
        if entry.is_dir() and (entry / "SKILL.md").is_file()
    }


def test_zensical_project_config_valid() -> None:
    """Verifies [project] settings in zensical.toml parse cleanly."""
    assert ZENSICAL_CONFIG.is_file(), "zensical.toml must exist at repo root"
    config = _load_zensical_config()
    project = config.get("project")
    assert isinstance(project, dict), "zensical.toml must define [project]"

    assert isinstance(project.get("site_name"), str) and project["site_name"]
    site_url = project.get("site_url")
    repo_url = project.get("repo_url")
    assert isinstance(site_url, str) and site_url.startswith("https://")
    assert isinstance(repo_url, str) and repo_url.startswith(
        "https://github.com/"
    )
    assert project.get("docs_dir") == "docs"
    assert project.get("site_dir") == "site"

    exclude_docs = project.get("exclude_docs")
    assert isinstance(exclude_docs, str)
    for excluded in ("README.md", "requirements.txt", "tests/"):
        assert excluded in exclude_docs, (
            f"exclude_docs must exclude {excluded!r}"
        )

    nav_paths = _extract_nav_paths(project.get("nav"))
    assert "index.md" in nav_paths, "project.nav must include index.md"


def test_zensical_theme_and_extensions_valid() -> None:
    """Verifies [project.theme] and [project.markdown_extensions] settings."""
    project = _load_zensical_config()["project"]

    theme = project.get("theme")
    assert isinstance(theme, dict), "zensical.toml must define [project.theme]"
    assert isinstance(theme.get("variant"), str) and theme["variant"]
    assert theme.get("font") is False, (
        "project.theme.font must be false to avoid external font CDNs"
    )
    palettes = theme.get("palette")
    assert isinstance(palettes, list) and len(palettes) >= 2
    schemes = {entry.get("scheme") for entry in palettes}
    assert {"default", "slate"}.issubset(schemes), (
        "project.theme.palette must define light (default) and dark (slate)"
    )

    extensions = project.get("markdown_extensions")
    assert isinstance(extensions, dict)
    assert "admonition" in extensions
    pymdownx = extensions.get("pymdownx")
    assert isinstance(pymdownx, dict)
    assert "tabbed" in pymdownx
    superfences = pymdownx.get("superfences")
    assert isinstance(superfences, dict)
    custom_fences = superfences.get("custom_fences")
    assert isinstance(custom_fences, list)
    assert any(fence.get("name") == "mermaid" for fence in custom_fences), (
        "pymdownx.superfences must configure a mermaid custom fence"
    )


def test_requirements_pins_zensical() -> None:
    """Verifies docs/requirements.txt pins zensical and drops mkdocs."""
    assert DOCS_REQUIREMENTS.is_file(), "docs/requirements.txt must exist"
    lines = [
        line.strip()
        for line in DOCS_REQUIREMENTS.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert any(REQUIREMENT_ZENSICAL_PATTERN.match(line) for line in lines), (
        "docs/requirements.txt must pin zensical with version bounds"
    )
    assert not any("mkdocs" in line.lower() for line in lines), (
        "docs/requirements.txt must not retain mkdocs or mkdocs-material"
    )


def test_all_harnesses_documented_in_index_md() -> None:
    """Verifies 1:1 harness coverage between harness/*/SKILL.md and index.md."""
    assert INDEX_MD.is_file(), "docs/index.md must exist"
    discovered = _discover_harness_slugs()
    assert discovered, "Expected at least one harness directory with SKILL.md"

    text = INDEX_MD.read_text(encoding="utf-8")
    linked_slugs = set(HARNESS_LINK_PATTERN.findall(text))
    assert linked_slugs == discovered, (
        f"Harness link mismatch in docs/index.md: "
        f"missing={sorted(discovered - linked_slugs)}, "
        f"extra={sorted(linked_slugs - discovered)}"
    )
    for slug in sorted(discovered):
        assert slug in text, f"Harness slug {slug!r} missing from docs/index.md"


def test_index_md_sections_hygiene_and_benchmarks() -> None:
    """Verifies required sections, zero leaks, and no stale MkDocs links."""
    text = INDEX_MD.read_text(encoding="utf-8")
    lowered = text.lower()

    required_section_groups = (
        ("overview / backends", ("overview", "supported backends", "supported harnesses")),
        ("how it works", ("how it works",)),
        ("harnesses", ("## harnesses", "## skills")),
        ("installation & usage", ("installation",)),
        ("benchmarks & evaluation", ("benchmarks", "evaluation")),
        ("maintaining", ("maintain",)),
    )
    for label, keywords in required_section_groups:
        assert any(keyword in lowered for keyword in keywords), (
            f"Expected {label} section in docs/index.md"
        )

    for label, pattern in FORBIDDEN_LEAK_PATTERNS:
        match = pattern.search(text)
        assert match is None, (
            f"Forbidden {label} found in docs/index.md: {match.group(0)!r}"
        )

    stale_match = STALE_MKDOCS_PATTERN.search(text)
    assert stale_match is None, (
        f"Stale MkDocs reference in docs/index.md: {stale_match.group(0)!r}"
    )

    visible_text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    assert not FABRICATED_BENCHMARK_PATTERN.search(visible_text), (
        "Placeholder or fabricated benchmark marker found in docs/index.md"
    )


def test_docs_readme_references_zensical_and_index() -> None:
    """Verifies docs/README.md documents zensical.toml and docs/index.md."""
    assert DOCS_README.is_file(), "docs/README.md must exist"
    text = DOCS_README.read_text(encoding="utf-8")
    assert "zensical.toml" in text, (
        "docs/README.md must reference zensical.toml"
    )
    assert "docs/index.md" in text, (
        "docs/README.md must reference docs/index.md"
    )
    stale_match = STALE_MKDOCS_PATTERN.search(text)
    assert stale_match is None, (
        f"Stale MkDocs reference in docs/README.md: {stale_match.group(0)!r}"
    )


def test_obsolete_doc_files_removed() -> None:
    """Verifies mkdocs.yml and superseded custom-generator files are gone."""
    remaining = [
        str(path.relative_to(REPO_ROOT))
        for path in OBSOLETE_DOC_PATHS
        if path.exists()
    ]
    assert not remaining, f"Obsolete documentation paths remain: {remaining}"


def test_zensical_clean_build(tmp_path: pathlib.Path) -> None:
    """Runs zensical build --clean in a temporary copy when zensical exists."""
    zensical_bin = shutil.which("zensical")
    if zensical_bin is None:
        pytest.skip("zensical is not installed in this environment")

    work_dir = tmp_path / "workspace"
    work_dir.mkdir()
    shutil.copy2(ZENSICAL_CONFIG, work_dir / "zensical.toml")
    shutil.copytree(DOCS_DIR, work_dir / "docs")

    result = subprocess.run(
        [zensical_bin, "build", "--clean"],
        cwd=work_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"zensical build --clean failed (exit {result.returncode}):\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert (work_dir / "site" / "index.html").is_file(), (
        "zensical build did not generate site/index.html"
    )
