"""Isolated-HOME tests for harness-update workspace registration in install.sh."""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1]
CONFIG_SOURCE = SCRIPTS_DIR / "install_config.py"
SPEC = importlib.util.spec_from_file_location("install_config", CONFIG_SOURCE)
assert SPEC is not None and SPEC.loader is not None
INSTALL_CONFIG = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALL_CONFIG)

ISO_UTC_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ISOLATED_ENV_VARS = (
    "CLAUDE_CONFIG_DIR",
    "GEMINI_CONFIG_DIR",
    "CODEX_HOME",
    "AGENTS_SKILLS_DIR",
    "CO_WRITER_HOME",
    "CO_WRITER_PROFILE_DIR",
    "RESEARCH_HARNESS_PROFILE",
    "RESEARCH_HARNESS_MAINTENANCE_HOME",
)


@dataclasses.dataclass
class MaintenanceFixture:
    """An isolated temp HOME, fake clone with harness-update + plot-style."""

    root: pathlib.Path
    home: pathlib.Path
    clone: pathlib.Path
    env: dict[str, str]
    mcp_log: pathlib.Path

    @property
    def default_maintenance_home(self) -> pathlib.Path:
        """Default maintenance directory inside the isolated HOME."""
        return self.home / ".research-harness" / "maintenance"

    @property
    def default_workspaces_file(self) -> pathlib.Path:
        """Default workspaces.json inside the isolated HOME."""
        return self.default_maintenance_home / "workspaces.json"

    def run(
        self,
        *args: str,
        uninstall: bool = False,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Runs scripts/install.sh or scripts/uninstall.sh in isolated HOME."""
        script = "uninstall.sh" if uninstall else "install.sh"
        run_env = dict(self.env)
        if extra_env:
            run_env.update(extra_env)
        return subprocess.run(
            ["bash", str(self.clone / "scripts" / script), *args],
            env=run_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )

    def mcp_calls(self) -> list[list[str]]:
        """Returns recorded stub MCP setup invocations."""
        if not self.mcp_log.exists():
            return []
        return [
            line.split("\t")
            for line in self.mcp_log.read_text(encoding="utf-8").splitlines()
        ]

    def snapshot(self, directory: pathlib.Path) -> dict[str, tuple[str, bytes]]:
        """Captures a tree snapshot to assert dry-run writes nothing."""
        if not directory.exists():
            return {}
        state: dict[str, tuple[str, bytes]] = {}
        for path in sorted(directory.rglob("*")):
            rel = str(path.relative_to(directory))
            if path.is_symlink():
                state[rel] = ("link", str(path.readlink()).encode("utf-8"))
            elif path.is_dir():
                state[rel] = ("dir", b"")
            else:
                state[rel] = ("file", path.read_bytes())
        return state


@pytest.fixture
def maint_fixture(tmp_path: pathlib.Path) -> MaintenanceFixture:
    """Creates an isolated HOME and repo clone containing harness-update."""
    home = tmp_path / "home"
    for subdir in (".claude", ".gemini/config", ".codex", ".agents/skills"):
        (home / subdir).mkdir(parents=True)

    clone = tmp_path / "research-harness-clone"
    scripts = clone / "scripts"
    scripts.mkdir(parents=True)
    for filename in ("install.sh", "uninstall.sh", "install_config.py"):
        shutil.copy2(SCRIPTS_DIR / filename, scripts / filename)

    for skill_name in ("plot-style", "harness-update"):
        skill_dir = clone / "harness" / skill_name
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"# {skill_name}\n", encoding="utf-8"
        )

    mcp_dir = clone / "harness" / "harness-update" / "mcp"
    mcp_dir.mkdir()
    (mcp_dir / "setup_mcp.sh").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'for arg in "$@"; do\n'
        '  [ "$arg" != --dry-run ] || exit 0\n'
        "done\n"
        'printf "harness-update" >> "$MAINT_TEST_MCP_LOG"\n'
        'for arg in "$@"; do\n'
        '  printf "\\t%s" "$arg" >> "$MAINT_TEST_MCP_LOG"\n'
        "done\n"
        'printf "\\n" >> "$MAINT_TEST_MCP_LOG"\n',
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(sys.executable)
    mcp_log = tmp_path / "mcp-calls.log"

    env = {
        key: val
        for key, val in os.environ.items()
        if key not in ISOLATED_ENV_VARS
    }
    env.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "MAINT_TEST_MCP_LOG": str(mcp_log),
        }
    )
    return MaintenanceFixture(tmp_path, home, clone, env, mcp_log)


def test_install_auto_registers_repo_and_discovers_harness_update_mcp(
    maint_fixture: MaintenanceFixture,
) -> None:
    """Default install registers research-harness clone and dispatches MCP."""
    res = maint_fixture.run("--skip-keys")
    assert res.returncode == 0, res.stdout + res.stderr

    ws_file = maint_fixture.default_workspaces_file
    assert ws_file.is_file()
    data = json.loads(ws_file.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0.0"
    assert len(data["workspaces"]) == 1
    entry = data["workspaces"][0]
    assert entry["path"] == str(maint_fixture.clone.resolve())
    assert entry["name"] == maint_fixture.clone.resolve().name
    assert entry["role"] == "research-harness-repo"
    assert entry["source"] == "installer"
    assert ISO_UTC_PATTERN.match(entry["added_at"])
    assert entry["enabled"] is True

    assert maint_fixture.mcp_calls() == [["harness-update", "--skip-keys"]]
    assert (maint_fixture.home / ".claude/skills/harness-update").is_symlink()


def test_install_preserves_existing_opt_in_external_workspaces(
    maint_fixture: MaintenanceFixture,
) -> None:
    """Pre-existing opt-in project workspaces and extra fields stay intact."""
    external_a = maint_fixture.root / "my-astro-paper"
    external_b = maint_fixture.root / "disabled-project"
    external_a.mkdir()
    external_b.mkdir()

    existing_payload = {
        "schema_version": "1.0.0",
        "custom_top_level": {"keep": True},
        "workspaces": [
            {
                "path": str(external_a.resolve()),
                "name": "astro-paper",
                "role": "project",
                "source": "cli",
                "added_at": "2026-11-01T12:00:00Z",
                "enabled": True,
                "owner_note": "opt-in",
            },
            {
                "path": str(external_b.resolve()),
                "name": "disabled-project",
                "role": "project",
                "source": "manual",
                "added_at": "2026-11-02T08:30:00Z",
                "enabled": False,
            },
        ],
    }
    ws_file = maint_fixture.default_workspaces_file
    ws_file.parent.mkdir(parents=True)
    ws_file.write_text(
        json.dumps(existing_payload, indent=2) + "\n", encoding="utf-8"
    )

    res = maint_fixture.run("--skill", "harness-update", "--skip-mcp")
    assert res.returncode == 0, res.stdout + res.stderr

    updated = json.loads(ws_file.read_text(encoding="utf-8"))
    assert updated["schema_version"] == "1.0.0"
    assert updated["custom_top_level"] == {"keep": True}
    assert len(updated["workspaces"]) == 3
    assert updated["workspaces"][0] == existing_payload["workspaces"][0]
    assert updated["workspaces"][1] == existing_payload["workspaces"][1]
    added = updated["workspaces"][2]
    assert added["path"] == str(maint_fixture.clone.resolve())
    assert added["role"] == "research-harness-repo"
    assert added["source"] == "installer"
    assert added["enabled"] is True


def test_repeated_install_is_idempotent_without_rewriting_file(
    maint_fixture: MaintenanceFixture,
) -> None:
    """Re-running install.sh produces no duplicate entry and keeps added_at."""
    first = maint_fixture.run("--skill", "harness-update", "--skip-mcp")
    assert first.returncode == 0, first.stdout + first.stderr

    ws_file = maint_fixture.default_workspaces_file
    first_bytes = ws_file.read_bytes()
    first_mtime = ws_file.stat().st_mtime_ns

    second = maint_fixture.run("--skill", "harness-update", "--skip-mcp")
    assert second.returncode == 0, second.stdout + second.stderr
    assert "already registered" in second.stdout
    assert ws_file.read_bytes() == first_bytes
    assert ws_file.stat().st_mtime_ns == first_mtime


def test_dry_run_creates_and_modifies_nothing(
    maint_fixture: MaintenanceFixture,
) -> None:
    """Dry-run leaves fresh and populated isolated HOME trees untouched."""
    before_fresh = maint_fixture.snapshot(maint_fixture.home)
    dry_fresh = maint_fixture.run("--dry-run")
    assert dry_fresh.returncode == 0, dry_fresh.stdout + dry_fresh.stderr
    assert "would register" in dry_fresh.stdout
    assert not maint_fixture.default_maintenance_home.exists()
    assert maint_fixture.snapshot(maint_fixture.home) == before_fresh
    assert not maint_fixture.mcp_calls()

    # Now pre-seed an external workspace and verify dry-run does not edit it.
    ws_file = maint_fixture.default_workspaces_file
    ws_file.parent.mkdir(parents=True)
    seed = {
        "schema_version": "1.0.0",
        "workspaces": [
            {
                "path": str((maint_fixture.root / "ext").resolve()),
                "name": "ext",
                "role": "project",
                "source": "cli",
                "added_at": "2026-11-15T00:00:00Z",
                "enabled": True,
            }
        ],
    }
    ws_file.write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
    before_seeded = maint_fixture.snapshot(maint_fixture.home)

    dry_seeded = maint_fixture.run("--skill", "harness-update", "--dry-run")
    assert dry_seeded.returncode == 0, dry_seeded.stdout + dry_seeded.stderr
    assert maint_fixture.snapshot(maint_fixture.home) == before_seeded


def test_non_harness_update_selection_does_not_touch_maintenance_state(
    maint_fixture: MaintenanceFixture,
) -> None:
    """Installing --skill plot-style never creates or modifies workspaces."""
    res = maint_fixture.run("--skill", "plot-style")
    assert res.returncode == 0, res.stdout + res.stderr
    assert not maint_fixture.default_maintenance_home.exists()
    assert not maint_fixture.mcp_calls()
    assert (maint_fixture.home / ".claude/skills/plot-style").is_symlink()
    assert not (maint_fixture.home / ".claude/skills/harness-update").exists()


def test_custom_maintenance_home_override_and_help_docs(
    maint_fixture: MaintenanceFixture,
) -> None:
    """RESEARCH_HARNESS_MAINTENANCE_HOME overrides default path (incl. ~)."""
    help_res = maint_fixture.run("--help")
    assert help_res.returncode == 0
    assert "RESEARCH_HARNESS_MAINTENANCE_HOME" in help_res.stdout

    custom_abs = maint_fixture.root / "custom-maint"
    res_abs = maint_fixture.run(
        "--skill",
        "harness-update",
        "--skip-mcp",
        extra_env={"RESEARCH_HARNESS_MAINTENANCE_HOME": str(custom_abs)},
    )
    assert res_abs.returncode == 0, res_abs.stdout + res_abs.stderr
    assert (custom_abs / "workspaces.json").is_file()
    assert not maint_fixture.default_maintenance_home.exists()

    # Verify tilde expansion resolves inside isolated HOME.
    res_tilde = maint_fixture.run(
        "--skill",
        "harness-update",
        "--skip-mcp",
        extra_env={"RESEARCH_HARNESS_MAINTENANCE_HOME": "~/tilde-maint"},
    )
    assert res_tilde.returncode == 0, res_tilde.stdout + res_tilde.stderr
    tilde_file = maint_fixture.home / "tilde-maint" / "workspaces.json"
    assert tilde_file.is_file()
    data = json.loads(tilde_file.read_text(encoding="utf-8"))
    assert data["workspaces"][0]["path"] == str(maint_fixture.clone.resolve())


def test_uninstall_preserves_private_maintenance_state(
    maint_fixture: MaintenanceFixture,
) -> None:
    """Neither install.sh --uninstall nor uninstall.sh deletes maintenance."""
    install_res = maint_fixture.run("--skip-mcp")
    assert install_res.returncode == 0, install_res.stdout + install_res.stderr

    ws_file = maint_fixture.default_workspaces_file
    extra_log = maint_fixture.default_maintenance_home / "signals.jsonl"
    extra_log.write_text('{"signal_id": "sig-1"}\n', encoding="utf-8")
    expected_ws = ws_file.read_bytes()

    un_selected = maint_fixture.run(
        "--skill", "harness-update", "--skip-mcp", uninstall=True
    )
    assert un_selected.returncode == 0, un_selected.stdout + un_selected.stderr
    assert "never deleted on uninstall" in un_selected.stdout
    assert ws_file.read_bytes() == expected_ws
    assert extra_log.read_text(encoding="utf-8") == '{"signal_id": "sig-1"}\n'

    un_all = maint_fixture.run("--uninstall", "--skip-mcp")
    assert un_all.returncode == 0, un_all.stdout + un_all.stderr
    assert ws_file.read_bytes() == expected_ws
    assert extra_log.is_file()


def test_register_workspace_dedupes_symlink_and_preserves_user_edits(
    tmp_path: pathlib.Path,
) -> None:
    """Canonical path dedup preserves custom name, enabled=False, and extras."""
    real_repo = tmp_path / "real-repo"
    real_repo.mkdir()
    link_repo = tmp_path / "symlink-repo"
    link_repo.symlink_to(real_repo)
    maint_home = tmp_path / "maint"
    ws_file = maint_home / "workspaces.json"
    maint_home.mkdir()
    ws_file.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "workspaces": [
                    {
                        "path": str(link_repo),
                        "name": "my-custom-label",
                        "role": "research-harness-repo",
                        "source": "manual",
                        "added_at": "2026-10-01T00:00:00Z",
                        "enabled": False,
                        "extra": 42,
                    },
                    {
                        "path": str(real_repo),
                        "name": "duplicate",
                        "role": "research-harness-repo",
                        "source": "installer",
                        "added_at": "2026-10-02T00:00:00Z",
                        "enabled": True,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    args = argparse.Namespace(
        path=str(real_repo),
        maintenance_home=str(maint_home),
        name=None,
        role="research-harness-repo",
        source="installer",
        dry_run=False,
    )
    INSTALL_CONFIG.register_workspace(args)

    data = json.loads(ws_file.read_text(encoding="utf-8"))
    assert len(data["workspaces"]) == 1
    assert data["workspaces"][0] == {
        "path": str(real_repo.resolve()),
        "name": "my-custom-label",
        "role": "research-harness-repo",
        "source": "manual",
        "added_at": "2026-10-01T00:00:00Z",
        "enabled": False,
        "extra": 42,
    }


@pytest.mark.parametrize(
    "bad_contents",
    [
        "{broken",
        "[]",
        '{"workspaces": {}}',
        '{"workspaces": [{}]}',
        '{"workspaces": [{"path": ""}]}',
        '{"schema_version": 123, "workspaces": []}',
    ],
)
def test_malformed_workspaces_json_fails_closed(
    tmp_path: pathlib.Path,
    bad_contents: str,
) -> None:
    """Malformed workspaces.json raises ValueError without overwriting bytes."""
    repo = tmp_path / "repo"
    repo.mkdir()
    maint_home = tmp_path / "maint"
    maint_home.mkdir()
    ws_file = maint_home / "workspaces.json"
    ws_file.write_text(bad_contents, encoding="utf-8")

    args = argparse.Namespace(
        path=str(repo),
        maintenance_home=str(maint_home),
        name=None,
        role="research-harness-repo",
        source="installer",
        dry_run=False,
    )
    with pytest.raises(ValueError):
        INSTALL_CONFIG.register_workspace(args)
    assert ws_file.read_text(encoding="utf-8") == bad_contents


def test_empty_workspaces_json_is_initialized_and_missing_dir_rejected(
    tmp_path: pathlib.Path,
) -> None:
    """Empty file initializes cleanly; non-existent repo path fails closed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    maint_home = tmp_path / "maint"
    maint_home.mkdir()
    ws_file = maint_home / "workspaces.json"
    ws_file.write_text("   \n", encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            str(CONFIG_SOURCE),
            "workspace",
            "--path",
            str(repo),
            "--maintenance-home",
            str(maint_home),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(ws_file.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0.0"
    assert data["workspaces"][0]["path"] == str(repo.resolve())

    bad = subprocess.run(
        [
            sys.executable,
            str(CONFIG_SOURCE),
            "workspace",
            "--path",
            str(tmp_path / "does-not-exist"),
            "--maintenance-home",
            str(maint_home),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0
    assert "not a directory" in bad.stderr
