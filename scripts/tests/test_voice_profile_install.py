"""Tests for co-writer voice profile setup in scripts/install.sh."""

from __future__ import annotations

import os
import pathlib
import pty
import select
import subprocess
import sys
import time

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "scripts" / "install.sh"
ISOLATED_VARIABLES = (
    "CO_WRITER_HOME",
    "CO_WRITER_PROFILE_DIR",
    "RESEARCH_HARNESS_PROFILE",
    "RESEARCH_HARNESS_MAINTENANCE_HOME",
)


def _isolated_env(tmp_path: pathlib.Path) -> dict[str, str]:
    """Builds an isolated harness and co-writer environment under tmp_path."""
    for name in ("claude", "gemini", "codex", "agents"):
        (tmp_path / name).mkdir(exist_ok=True)
    env = {
        key: val
        for key, val in os.environ.items()
        if key not in ISOLATED_VARIABLES
    }
    env.update(
        {
            "RESEARCH_HARNESS_PROFILE": str(tmp_path / "research-harness-profile"),
            "RESEARCH_HARNESS_MAINTENANCE_HOME": str(tmp_path / "maintenance"),
            "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"),
            "GEMINI_CONFIG_DIR": str(tmp_path / "gemini"),
            "CODEX_HOME": str(tmp_path / "codex"),
            "AGENTS_SKILLS_DIR": str(tmp_path / "agents"),
            "CO_WRITER_HOME": str(tmp_path / "co-writer-store"),
        }
    )
    return env


def _run_install(
    args: list[str], env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Runs scripts/install.sh non-interactively with stdin closed."""
    return subprocess.run(
        ["bash", str(INSTALL_SH), "--skill", "co-writer", "--skip-mcp", *args],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_fresh_install_initializes_starter_profile(
    tmp_path: pathlib.Path,
) -> None:
    """Non-interactive install creates a starter profile and prints path."""
    env = _isolated_env(tmp_path)
    dry = _run_install(["--dry-run"], env)
    assert dry.returncode == 0, dry.stdout + dry.stderr
    store = pathlib.Path(env["CO_WRITER_HOME"])
    assert not (store / "profile").exists()

    res = _run_install([], env)
    assert res.returncode == 0, res.stdout + res.stderr
    voice = store / "profile" / "core" / "voice-profile.md"
    assert voice.is_file()
    assert "**Version:** 0.0.0" in voice.read_text(encoding="utf-8")
    assert (store / "profile" / "genres" / "tutorial" / "voice-profile.md").is_file()
    assert str(store / "profile") in res.stdout

    # Uninstall must keep the user's personal voice profile intact.
    un = _run_install(["--uninstall"], env)
    assert un.returncode == 0, un.stdout + un.stderr
    assert voice.is_file()


def test_install_links_local_voice_profile(tmp_path: pathlib.Path) -> None:
    """Passing a local directory links ~/.co-writer/profile to that repo."""
    env = _isolated_env(tmp_path)
    private_dir = tmp_path / "my-voice"
    private_dir.mkdir()
    (private_dir / "voice-profile.md").write_text(
        "# Voice\n**Version:** 0.4.0\n", encoding="utf-8"
    )
    res = _run_install(["--voice-profile", str(private_dir)], env)
    assert res.returncode == 0, res.stdout + res.stderr
    profile_link = pathlib.Path(env["CO_WRITER_HOME"]) / "profile"
    assert profile_link.is_symlink()
    assert profile_link.resolve() == private_dir.resolve()
    assert "0.4.0" in res.stdout


def test_install_clones_git_voice_profile_and_branch(
    tmp_path: pathlib.Path,
) -> None:
    """Passing a git URL and --voice-branch clones directly into profile."""
    env = _isolated_env(tmp_path)
    origin = tmp_path / "voice-origin"
    origin.mkdir()
    git = ["git", "-C", str(origin)]
    subprocess.run([*git, "init", "-b", "main"], check=True)
    subprocess.run([*git, "config", "user.name", "Author"], check=True)
    subprocess.run(
        [*git, "config", "user.email", "author@example.com"], check=True
    )
    (origin / "voice-profile.md").write_text(
        "# Voice\n**Version:** 1.0.0\n", encoding="utf-8"
    )
    subprocess.run([*git, "add", "voice-profile.md"], check=True)
    subprocess.run([*git, "commit", "-m", "main voice"], check=True)

    subprocess.run([*git, "checkout", "-b", "custom"], check=True)
    (origin / "voice-profile.md").write_text(
        "# Voice\n**Version:** 2.0.0\n", encoding="utf-8"
    )
    subprocess.run([*git, "add", "voice-profile.md"], check=True)
    subprocess.run([*git, "commit", "-m", "custom branch voice"], check=True)

    res = _run_install(
        [
            "--voice-profile",
            f"file://{origin}",
            "--voice-branch",
            "custom",
        ],
        env,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    cloned = pathlib.Path(env["CO_WRITER_HOME"]) / "profile"
    assert (cloned / ".git").is_dir()
    assert "2.0.0" in (cloned / "voice-profile.md").read_text(encoding="utf-8")
    assert "2.0.0" in res.stdout

    # Verify cowriter.py sees the cloned profile directly.
    check = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "harness/co-writer/scripts/cowriter.py"),
            "profile",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    # A version-1 (flat) voice repo is read as the paper overlay.
    assert "v2.0.0" in check.stdout
    assert "(personalized)" in check.stdout
    assert "migrate-profile" in check.stdout


def _init_git_voice_repo(
    repo: pathlib.Path, version: str = "1.0.0", branch: str = "main"
) -> None:
    """Initializes a local git repository containing a voice profile."""
    repo.mkdir(parents=True, exist_ok=True)
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "init", "-b", branch], check=True)
    subprocess.run([*git, "config", "user.name", "Author"], check=True)
    subprocess.run(
        [*git, "config", "user.email", "author@example.com"], check=True
    )
    (repo / "voice-profile.md").write_text(
        f"# Voice\n**Version:** {version}\n", encoding="utf-8"
    )
    subprocess.run([*git, "add", "voice-profile.md"], check=True)
    subprocess.run([*git, "commit", "-m", f"voice {version}"], check=True)


def test_reinstall_auto_syncs_cloned_git_voice_profile(
    tmp_path: pathlib.Path,
) -> None:
    """Rerunning install.sh fast-forwards a cloned voice repo to upstream."""
    env = _isolated_env(tmp_path)
    origin = tmp_path / "voice-origin"
    _init_git_voice_repo(origin, version="1.0.0", branch="main")

    first = _run_install(["--voice-profile", f"file://{origin}"], env)
    assert first.returncode == 0, first.stdout + first.stderr
    cloned = pathlib.Path(env["CO_WRITER_HOME"]) / "profile"
    assert "1.0.0" in (cloned / "voice-profile.md").read_text(encoding="utf-8")

    # Advance upstream to v1.1.0.
    (origin / "voice-profile.md").write_text(
        "# Voice\n**Version:** 1.1.0\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(origin), "commit", "-am", "voice 1.1.0"], check=True
    )

    # Dry-run reports sync without modifying the clone.
    dry = _run_install(["--dry-run"], env)
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert "would sync" in dry.stdout
    assert "1.0.0" in (cloned / "voice-profile.md").read_text(encoding="utf-8")

    # Plain reinstall fast-forwards automatically and prints the new version.
    second = _run_install([], env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "synced:" in second.stdout
    assert "1.1.0" in second.stdout
    assert "1.1.0" in (cloned / "voice-profile.md").read_text(encoding="utf-8")

    # Re-running with the same --voice-profile URL also syncs instead of
    # failing on an existing directory, and honors --voice-branch switches.
    subprocess.run(
        ["git", "-C", str(origin), "checkout", "-b", "alt"], check=True
    )
    (origin / "voice-profile.md").write_text(
        "# Voice\n**Version:** 2.0.0\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(origin), "commit", "-am", "voice 2.0.0"], check=True
    )
    third = _run_install(
        ["--voice-profile", f"file://{origin}", "--voice-branch", "alt"], env
    )
    assert third.returncode == 0, third.stdout + third.stderr
    assert "2.0.0" in third.stdout
    assert "2.0.0" in (cloned / "voice-profile.md").read_text(encoding="utf-8")


def test_reinstall_auto_syncs_symlinked_git_repo_and_respects_dirty_tree(
    tmp_path: pathlib.Path,
) -> None:
    """Reinstall syncs symlinked git voice repos unless locally modified."""
    env = _isolated_env(tmp_path)
    origin = tmp_path / "voice-origin"
    _init_git_voice_repo(origin, version="1.0.0", branch="main")
    local_clone = tmp_path / "local-voice"
    subprocess.run(
        ["git", "clone", f"file://{origin}", str(local_clone)], check=True
    )

    first = _run_install(["--voice-profile", str(local_clone)], env)
    assert first.returncode == 0, first.stdout + first.stderr

    # Advance upstream to 1.2.0 and verify plain reinstall syncs via symlink.
    (origin / "voice-profile.md").write_text(
        "# Voice\n**Version:** 1.2.0\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(origin), "commit", "-am", "voice 1.2.0"], check=True
    )
    second = _run_install([], env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "1.2.0" in (local_clone / "voice-profile.md").read_text(
        encoding="utf-8"
    )

    # Dirty local edit must not be clobbered on reinstall.
    (local_clone / "voice-profile.md").write_text(
        "# Voice\n**Version:** 1.2.0-local\n", encoding="utf-8"
    )
    (origin / "voice-profile.md").write_text(
        "# Voice\n**Version:** 1.3.0\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(origin), "commit", "-am", "voice 1.3.0"], check=True
    )
    third = _run_install([], env)
    assert third.returncode == 0, third.stdout + third.stderr
    assert "uncommitted local changes" in third.stderr
    assert "1.2.0-local" in (local_clone / "voice-profile.md").read_text(
        encoding="utf-8"
    )


def _init_shared_profile_repo(repo: pathlib.Path) -> None:
    """Initializes a git repository laid out as a shared, per-skill profile."""
    _init_git_voice_repo(repo)
    git = ["git", "-C", str(repo)]
    (repo / "co-writer" / "core").mkdir(parents=True)
    (repo / "co-writer" / "core" / "voice-profile.md").write_text(
        "# Core\n**Version:** 0.5.0\n", encoding="utf-8"
    )
    (repo / "slides").mkdir()
    (repo / "slides" / "profile.json").write_text(
        '{"name": "Ada Example"}\n', encoding="utf-8"
    )
    subprocess.run([*git, "rm", "-q", "voice-profile.md"], check=True)
    subprocess.run([*git, "add", "co-writer", "slides"], check=True)
    subprocess.run([*git, "commit", "-m", "per-skill folders"], check=True)


def test_install_clones_shared_profile_for_every_skill(
    tmp_path: pathlib.Path,
) -> None:
    """--profile clones to the shared location; co-writer reads its folder."""
    env = _isolated_env(tmp_path)
    origin = tmp_path / "profile-origin"
    _init_shared_profile_repo(origin)

    res = _run_install(["--profile", f"file://{origin}"], env)
    assert res.returncode == 0, res.stdout + res.stderr
    shared = pathlib.Path(env["RESEARCH_HARNESS_PROFILE"])
    assert (shared / ".git").is_dir()
    assert (shared / "slides" / "profile.json").is_file()
    store_profile = pathlib.Path(env["CO_WRITER_HOME"]) / "profile"
    assert store_profile.is_symlink()
    assert store_profile.resolve() == shared.resolve()
    assert "0.5.0" in res.stdout

    # A rerun finds the shared profile and syncs it in place.
    again = _run_install([], env)
    assert again.returncode == 0, again.stdout + again.stderr
    assert f"We already have your profile here: {shared}" in again.stdout
    assert f"synced with: file://{origin} (last updated:" in again.stdout


def test_reinstall_moves_old_clone_to_shared_location(
    tmp_path: pathlib.Path,
) -> None:
    """A clone an older install made in co-writer's store becomes shared."""
    env = _isolated_env(tmp_path)
    origin = tmp_path / "profile-origin"
    _init_shared_profile_repo(origin)
    store_profile = pathlib.Path(env["CO_WRITER_HOME"]) / "profile"
    store_profile.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "clone", "-q", f"file://{origin}", str(store_profile)],
        check=True,
    )

    dry = _run_install(["--dry-run"], env)
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert "would make" in dry.stdout
    assert not store_profile.is_symlink()

    res = _run_install([], env)
    assert res.returncode == 0, res.stdout + res.stderr
    shared = pathlib.Path(env["RESEARCH_HARNESS_PROFILE"])
    assert (shared / ".git").is_dir()
    assert store_profile.is_symlink()
    assert store_profile.resolve() == shared.resolve()
    assert "0.5.0" in res.stdout


def test_slides_only_install_links_profile_without_co_writer(
    tmp_path: pathlib.Path,
) -> None:
    """The slides skills alone still get the shared profile."""
    env = _isolated_env(tmp_path)
    local = tmp_path / "local-profile"
    _init_shared_profile_repo(local)
    res = subprocess.run(
        [
            "bash",
            str(INSTALL_SH),
            "--skill",
            "slides-style",
            "--skip-mcp",
            "--profile",
            str(local),
        ],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    shared = pathlib.Path(env["RESEARCH_HARNESS_PROFILE"])
    assert shared.is_symlink()
    assert shared.resolve() == local.resolve()
    assert not (pathlib.Path(env["CO_WRITER_HOME"]) / "profile").exists()


def test_deep_review_only_install_links_profile_without_touching_others(
    tmp_path: pathlib.Path,
) -> None:
    """Installing deep-review alone links $RESEARCH_HARNESS_PROFILE cleanly."""
    env = _isolated_env(tmp_path)
    local = tmp_path / "local-deep-review-profile"
    (local / "deep-review" / "personas" / "custom").mkdir(parents=True)
    (local / "deep-review" / "profile.yaml").write_text(
        "schema_version: 1\ndefaults:\n  operating_mode: standard\n",
        encoding="utf-8",
    )

    res = subprocess.run(
        [
            "bash",
            str(INSTALL_SH),
            "--skill",
            "deep-review",
            "--skip-mcp",
            "--profile",
            str(local),
        ],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    shared = pathlib.Path(env["RESEARCH_HARNESS_PROFILE"])
    assert shared.is_symlink()
    assert shared.resolve() == local.resolve()
    assert (shared / "deep-review" / "profile.yaml").is_file()
    assert not (pathlib.Path(env["CO_WRITER_HOME"]) / "profile").exists()
    claude_skills = pathlib.Path(env["CLAUDE_CONFIG_DIR"]) / "skills"
    assert (claude_skills / "deep-review").is_symlink()
    assert not (claude_skills / "co-writer").exists()
    assert not (claude_skills / "cite-check").exists()


def _run_install_tty(
    args: list[str],
    env: dict[str, str],
    responses: list[tuple[str, str]],
) -> tuple[int, str]:
    """Runs scripts/install.sh in a real PTY and replies to expected prompts."""
    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        ["bash", str(INSTALL_SH), "--skill", "co-writer", "--skip-mcp", *args],
        env=env,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        start_new_session=True,
        close_fds=True,
    )
    os.close(slave_fd)
    chunks: list[bytes] = []
    pending = list(responses)
    deadline = time.monotonic() + 30.0
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master_fd], [], [], 0.2)
            if ready:
                try:
                    data = os.read(master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data)
                text = b"".join(chunks).decode("utf-8", errors="replace")
                while pending and pending[0][0] in text:
                    _, reply = pending.pop(0)
                    os.write(master_fd, reply.encode("utf-8"))
            elif proc.poll() is not None:
                break
        rc = proc.wait(timeout=10)
    finally:
        os.close(master_fd)
    return rc, b"".join(chunks).decode("utf-8", errors="replace")


def test_reinstall_reports_origin_relinks_cowriter_and_matches_ssh_https(
    tmp_path: pathlib.Path,
) -> None:
    """Reruns show origin, repair co-writer links, and match SSH/HTTPS URLs."""
    env = _isolated_env(tmp_path)
    origin = tmp_path / "profile-origin"
    _init_shared_profile_repo(origin)

    first = _run_install(["--profile", f"file://{origin}"], env)
    assert first.returncode == 0, first.stdout + first.stderr
    shared = pathlib.Path(env["RESEARCH_HARNESS_PROFILE"])
    store_profile = pathlib.Path(env["CO_WRITER_HOME"]) / "profile"
    assert store_profile.is_symlink()

    # Remove the co-writer symlink; plain reinstall must report the origin
    # and last-updated timestamp, and recreate the symlink.
    store_profile.unlink()
    rerun = _run_install([], env)
    assert rerun.returncode == 0, rerun.stdout + rerun.stderr
    assert store_profile.is_symlink()
    assert store_profile.resolve() == shared.resolve()
    assert f"We already have your profile here: {shared}" in rerun.stdout
    assert f"synced with: file://{origin} (last updated:" in rerun.stdout
    assert "non-interactive — kept current profile" in rerun.stdout
    assert (
        f"Private profile: {shared} (origin: file://{origin})" in rerun.stdout
    )

    # Passing the existing shared directory itself as --profile succeeds.
    same_dir = _run_install(["--profile", str(shared)], env)
    assert same_dir.returncode == 0, same_dir.stdout + same_dir.stderr

    # SSH and HTTPS forms of the same remote must be treated as identical.
    subprocess.run(
        [
            "git",
            "-C",
            str(shared),
            "remote",
            "set-url",
            "origin",
            "git@github.com:example/private-profile.git",
        ],
        check=True,
    )
    dry_https = _run_install(
        [
            "--dry-run",
            "--profile",
            "https://github.com/example/private-profile",
        ],
        env,
    )
    assert dry_https.returncode == 0, dry_https.stdout + dry_https.stderr
    assert "would sync" in dry_https.stdout
    assert "would clone" not in dry_https.stdout


def test_switching_profile_backs_up_old_and_preserves_on_clone_failure(
    tmp_path: pathlib.Path,
) -> None:
    """Switching profiles backs up the old dir; failed clones touch nothing."""
    env = _isolated_env(tmp_path)
    origin_a = tmp_path / "profile-a"
    origin_b = tmp_path / "profile-b"
    _init_shared_profile_repo(origin_a)
    _init_shared_profile_repo(origin_b)
    (origin_b / "co-writer" / "core" / "voice-profile.md").write_text(
        "# Core\n**Version:** 0.9.0\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(origin_b), "commit", "-am", "bump to 0.9.0"],
        check=True,
    )

    first = _run_install(["--profile", f"file://{origin_a}"], env)
    assert first.returncode == 0, first.stdout + first.stderr
    shared = pathlib.Path(env["RESEARCH_HARNESS_PROFILE"])

    # Switching to a broken URL must fail cleanly without touching existing.
    bad = _run_install(
        ["--profile", f"file://{tmp_path / 'does-not-exist'}"], env
    )
    assert bad.returncode != 0
    assert "previous profile left untouched" in bad.stderr
    assert "Co-Writer voice profile:" not in bad.stdout
    assert "0.5.0" in (
        shared / "co-writer" / "core" / "voice-profile.md"
    ).read_text(encoding="utf-8")

    # Switching to a valid new repo backs up the old dir and activates the new.
    switched = _run_install(["--profile", f"file://{origin_b}"], env)
    assert switched.returncode == 0, switched.stdout + switched.stderr
    assert "backed up previous profile:" in switched.stdout
    assert "0.9.0" in switched.stdout
    assert "0.9.0" in (
        shared / "co-writer" / "core" / "voice-profile.md"
    ).read_text(encoding="utf-8")
    backups = list(shared.parent.glob(f"{shared.name}.bak-*"))
    assert len(backups) == 1
    assert "0.5.0" in (
        backups[0] / "co-writer" / "core" / "voice-profile.md"
    ).read_text(encoding="utf-8")


def test_interactive_tty_prompts_to_keep_and_pull_or_switch_profile(
    tmp_path: pathlib.Path,
) -> None:
    """Interactive TTY shows repo + last updated; Enter pulls; path switches."""
    env = _isolated_env(tmp_path)
    origin_a = tmp_path / "profile-a"
    origin_b = tmp_path / "profile-b"
    _init_shared_profile_repo(origin_a)
    _init_shared_profile_repo(origin_b)
    (origin_b / "co-writer" / "core" / "voice-profile.md").write_text(
        "# Core\n**Version:** 0.8.0\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(origin_b), "commit", "-am", "voice 0.8.0"],
        check=True,
    )

    first = _run_install(["--profile", f"file://{origin_a}"], env)
    assert first.returncode == 0, first.stdout + first.stderr
    shared = pathlib.Path(env["RESEARCH_HARNESS_PROFILE"])

    # Advance upstream origin_a to 0.6.0, then press Enter at the TTY prompt.
    (origin_a / "co-writer" / "core" / "voice-profile.md").write_text(
        "# Core\n**Version:** 0.6.0\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(origin_a), "commit", "-am", "voice 0.6.0"],
        check=True,
    )
    rc_keep, out_keep = _run_install_tty(
        [],
        env,
        [("else provide a local path / git repo URL:", "\n")],
    )
    assert rc_keep == 0, out_keep
    assert f"We already have your profile here: {shared}" in out_keep
    assert f"synced with: file://{origin_a} (last updated:" in out_keep
    assert (
        "Press Enter to use the same profile and pull in the latest changes,"
        in out_keep
    )
    assert "synced:" in out_keep
    assert "0.6.0" in out_keep

    # Enter origin_b at the TTY prompt to switch repos seamlessly.
    rc_switch, out_switch = _run_install_tty(
        [],
        env,
        [
            ("else provide a local path / git repo URL:", f"file://{origin_b}\n"),
            ("branch (Enter for repo default):", "\n"),
        ],
    )
    assert rc_switch == 0, out_switch
    assert "backed up previous profile:" in out_switch
    assert "0.8.0" in out_switch
    assert "0.8.0" in (
        shared / "co-writer" / "core" / "voice-profile.md"
    ).read_text(encoding="utf-8")


def test_noninteractive_fresh_install_and_hypothesis_gen_profile(
    tmp_path: pathlib.Path,
) -> None:
    """Non-interactive installs explain skipped prompt; hypothesis-gen links."""
    env = _isolated_env(tmp_path)
    fresh = _run_install([], env)
    assert fresh.returncode == 0, fresh.stdout + fresh.stderr
    assert "non-interactive stdin — skipped private repo prompt" in fresh.stdout

    hg_root = tmp_path / "hg"
    hg_root.mkdir()
    env_hg = _isolated_env(hg_root)
    local = tmp_path / "local-hg-profile"
    (local / "hypothesis-gen").mkdir(parents=True)
    res = subprocess.run(
        [
            "bash",
            str(INSTALL_SH),
            "--skill",
            "hypothesis-gen",
            "--skip-mcp",
            "--profile",
            str(local),
        ],
        env=env_hg,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    shared = pathlib.Path(env_hg["RESEARCH_HARNESS_PROFILE"])
    assert shared.is_symlink()
    assert shared.resolve() == local.resolve()
