#!/usr/bin/env bash
# ==============================================================================
# research-harness installer — the one script. Clone the repo, run this, done.
#
#   bash scripts/install.sh              # install / refresh everything
#   bash scripts/install.sh --harness cite-check  # one harness and its MCP
#   bash scripts/install.sh --harness cite-check --harness co-writer  # selected
#   bash scripts/install.sh --profile /path/or/git-url [--profile-branch BR]
#                                        # link or clone your private profile repo
#   bash scripts/install.sh --uninstall --harness cite-check  # remove one harness
#   bash scripts/install.sh --uninstall  # remove what this script created
#   bash scripts/install.sh --dry-run    # show what would change, touch nothing
#   bash scripts/install.sh --skip-mcp   # harnesses only, no MCP toolbox
#   bash scripts/install.sh --skip-keys  # do not ask for registry API keys
#   bash scripts/install.sh --uninstall --purge-keys   # …and forget stored keys
#   (--skill is accepted as a compatibility alias for --harness.)
#
# Step 1 registers every harness in harness/ with each agent backend found on
# this machine. With --harness, only the named harnesses are changed;
# dependencies referenced by their instructions are not installed automatically.
#
# A selective Codex operation converts an owned collection link into individual
# harness links while preserving already installed siblings. A default
# all-harness install restores recursive collection discovery.
#
# Targets (backend discovery directories keep the `skills/` path backends scan):
#
#   Claude Code  -> per-harness symlinks in  ~/.claude/skills/<name>
#                   (no directory-registry exists; rerun to pick up new harnesses)
#   Antigravity  -> per-harness symlinks in ~/.gemini/config/skills/<name>
#                   (rerun to pick up new harnesses)
#   OpenAI Codex -> one symlink  ~/.agents/skills/research-harness -> harness/
#                   (scanned recursively — new harnesses appear with no rerun)
#
# Step 2 runs the selected harnesses' mcp/setup_mcp.sh scripts (all by default),
# which build each harness's Python
# venv and registers its MCP server with each backend. This needs the network
# and takes a minute; --skip-mcp leaves it out. A toolbox that talks to
# registries (cite-check) asks for its API keys here — input is not echoed,
# secrets go to the OS keychain or a 0600 file, never into a backend config,
# and Enter skips a key so that source stays disabled. With no terminal the
# questions are skipped; --skip-keys skips them explicitly. Enter or change
# keys later with:  bash harness/cite-check/mcp/setup_mcp.sh --keys
#
# Step 3 configures the private profile: the author-specific half of the
# harnesses (co-writer's voice in co-writer/, slides' identity and assets in
# slides/), kept outside this public repo. It links a local profile repo or
# clones a private git repo to ~/.research-harness/profile/ (with --profile /
# --profile-branch, or an interactive prompt) and points co-writer's
# ~/.co-writer/profile at it; with no private repo, co-writer starts a clean
# v0.0.0 voice that grows from edits and slides-style uses its public
# defaults. A profile an older install cloned into ~/.co-writer/profile moves
# to ~/.research-harness/profile once it holds per-harness folders. On reinstall,
# a git-backed profile (cloned or symlinked) is fast-forwarded to the latest
# upstream commit when the working tree is clean. --voice-profile and
# --voice-branch remain as aliases. Profiles are never deleted on uninstall.
#
# Step 4 configures harness-update maintenance workspaces when harness-update is
# selected (or on a default all-harness install): it auto-registers this
# research-harness repository clone in ~/.research-harness/maintenance/workspaces.json
# while keeping all external project repositories strictly opt-in. Maintenance
# state is never deleted on uninstall.
#
# Step 5 checks the command-line tools the harnesses run: uv (code-style formats,
# lints and type-checks through it, and the toolboxes build faster with it)
# and python3. A missing one is reported with how to install it; this script
# installs neither.
#
# No harness file is copied: every backend reads the repo working tree, so a
# `git pull` publishes edits immediately. Unrelated links and config
# entries are left untouched.
#
# To update a machine: `git pull`, then rerun this script. It links harnesses
# that are new since the last run, removes links to harnesses renamed or deleted
# upstream, reinstalls each toolbox's requirements, fast-forwards a git-backed
# co-writer voice profile and repeats the tool check.
#
# Overrides: CLAUDE_CONFIG_DIR (default ~/.claude), GEMINI_CONFIG_DIR
# (default ~/.gemini/config), CODEX_HOME (default ~/.codex),
# AGENTS_SKILLS_DIR (default ~/.agents/skills, where Codex finds user skills),
# CO_WRITER_HOME (default ~/.co-writer), CO_WRITER_PROFILE_DIR,
# RESEARCH_HARNESS_PROFILE (default ~/.research-harness/profile), and
# RESEARCH_HARNESS_MAINTENANCE_HOME (default ~/.research-harness/maintenance).
# Set any of them to a path to target a custom install.
# ==============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HARNESS_DIR="$REPO_ROOT/harness"

CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
AG_DIR="${GEMINI_CONFIG_DIR:-$HOME/.gemini/config}"
CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"
AGENTS_DIR="${AGENTS_SKILLS_DIR:-$HOME/.agents/skills}"
CODEX_FOUND=0

MODE=install
DRY_RUN=0
SKIP_MCP=0
SKIP_KEYS=0
PURGE_KEYS=0
VOICE_PROFILE=""
VOICE_BRANCH=""
SELECTED_SKILLS=()
while [ "$#" -gt 0 ]; do
    arg="$1"
    shift
    case "$arg" in
        --uninstall)  MODE=uninstall ;;
        --dry-run)    DRY_RUN=1 ;;
        --skip-mcp)   SKIP_MCP=1 ;;
        --skip-keys)  SKIP_KEYS=1 ;;
        --purge-keys) PURGE_KEYS=1 ;;
        --profile|--voice-profile)
            if [ "$#" -eq 0 ] || [ -z "$1" ] || [[ "$1" == --* ]]; then
                echo "--profile requires a local directory or git URL" >&2
                exit 1
            fi
            VOICE_PROFILE="$1"
            shift ;;
        --profile=*|--voice-profile=*)
            VOICE_PROFILE="${arg#*=}"
            if [ -z "$VOICE_PROFILE" ]; then
                echo "--profile requires a local directory or git URL" >&2
                exit 1
            fi ;;
        --profile-branch|--voice-branch)
            if [ "$#" -eq 0 ] || [ -z "$1" ] || [[ "$1" == --* ]]; then
                echo "--profile-branch requires a branch name" >&2
                exit 1
            fi
            VOICE_BRANCH="$1"
            shift ;;
        --profile-branch=*|--voice-branch=*)
            VOICE_BRANCH="${arg#*=}"
            if [ -z "$VOICE_BRANCH" ]; then
                echo "--profile-branch requires a branch name" >&2
                exit 1
            fi ;;
        --harness|--skill)
            if [ "$#" -eq 0 ] || [ -z "$1" ] || [[ "$1" == --* ]]; then
                echo "$arg requires a harness name" >&2
                exit 1
            fi
            SELECTED_SKILLS+=("$1")
            shift ;;
        --harness=*|--skill=*)
            val="${arg#*=}"
            if [ -z "$val" ]; then
                echo "${arg%%=*} requires a harness name" >&2
                exit 1
            fi
            SELECTED_SKILLS+=("$val") ;;
        # The header runs from line 2 to the line before `set -euo pipefail`.
        -h|--help)    sed -n '2,/^set -euo pipefail$/p' "${BASH_SOURCE[0]}" \
                          | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $arg (try --help)" >&2; exit 1 ;;
    esac
done

run() {  # execute, or just narrate under --dry-run
    if [ "$DRY_RUN" = 1 ]; then echo "    [dry-run] $*"; else "$@"; fi
}
# Past tense for a real run, conditional for a dry run: "linked" vs "would link".
said() { if [ "$DRY_RUN" = 1 ]; then echo "would $2"; else echo "$1"; fi; }

# --- discover installable harnesses -------------------------------------------
# A directory is a harness only if it has SKILL.md; drafts are skipped, not failed.
SKILLS=()
SKIPPED=()
for d in "$HARNESS_DIR"/*/; do
    [ -d "$d" ] || continue
    name="$(basename "$d")"
    if [ -f "$d/SKILL.md" ]; then SKILLS+=("$name"); else SKIPPED+=("$name"); fi
done

if [ "${#SELECTED_SKILLS[@]}" -gt 0 ]; then
    validated=()
    for selected in "${SELECTED_SKILLS[@]}"; do
        found=0
        for name in "${SKILLS[@]}"; do
            [ "$selected" = "$name" ] && found=1
        done
        if [ "$found" = 0 ]; then
            echo "unknown harness: $selected (available: ${SKILLS[*]})" >&2
            exit 1
        fi
        duplicate=0
        for name in ${validated+"${validated[@]}"}; do
            [ "$selected" = "$name" ] && duplicate=1
        done
        [ "$duplicate" = 1 ] || validated+=("$selected")
    done
    SELECTED_SKILLS=("${validated[@]}")
    SKILLS=("${validated[@]}")
fi

if [ "$MODE" = install ] && [ "${#SKILLS[@]}" -eq 0 ]; then
    echo "error: no harnesses with a SKILL.md found under $HARNESS_DIR" >&2
    exit 1
fi

echo "== research-harness $MODE =="
echo "  repo:      $REPO_ROOT"
if [ "${#SKILLS[@]}" -gt 0 ]; then echo "  harnesses: ${SKILLS[*]}"; fi
if [ "${#SKIPPED[@]}" -gt 0 ]; then
    echo "  skipped (no SKILL.md): ${SKIPPED[*]}"
fi

# Harness links are ownership-checked by the same transaction helper as MCPs.
CONFIG_HELPER="$REPO_ROOT/scripts/install_config.py"
LINK_FAILED=0
link_skills() {
    local target="$1"
    shift
    local options=()
    [ "$DRY_RUN" = 1 ] && options+=(--dry-run)
    for selected in ${SELECTED_SKILLS+"${SELECTED_SKILLS[@]}"}; do
        options+=(--harness "$selected")
    done
    if ! python3 "$CONFIG_HELPER" links --source "$HARNESS_DIR" \
            --target "$target" --mode "$MODE" \
            ${options+"${options[@]}"} "$@"; then
        LINK_FAILED=1
    fi
}

echo ""
echo "-- Claude Code"
if [ -d "$CLAUDE_DIR" ] || command -v claude >/dev/null 2>&1; then
    link_skills "$CLAUDE_DIR/skills"
else
    echo "    not found — skipped"
fi

echo ""
echo "-- Antigravity"
if [ -d "$AG_DIR" ] || [ -d "$HOME/.gemini" ] \
        || command -v antigravity >/dev/null 2>&1 \
        || command -v agy >/dev/null 2>&1; then
    link_skills "$AG_DIR/skills" --legacy-registry "$AG_DIR/skills.json"
else
    echo "    not found — skipped"
fi

echo ""
echo "-- OpenAI Codex"
if [ -d "$CODEX_DIR" ] || command -v codex >/dev/null 2>&1; then
    CODEX_FOUND=1
    link_skills "$AGENTS_DIR" --collection
else
    echo "    not found — skipped"
fi

# ==============================================================================
# MCP toolboxes — each skill that ships one sets it up itself
# ==============================================================================
# A skill's tools are part of the skill: installing one without the other leaves
# it half-working, so this runs by default. The sub-scripts take the same flags
# and are just as idempotent, so a rerun is cheap.
MCP_SCRIPTS=()
for name in "${SKILLS[@]}"; do
    setup="$HARNESS_DIR/$name/mcp/setup_mcp.sh"
    [ -f "$setup" ] && MCP_SCRIPTS+=("$setup")
done

MCP_FAILED=()
if [ "${#MCP_SCRIPTS[@]}" -gt 0 ] && [ "$SKIP_MCP" = 1 ]; then
    echo ""
    echo "-- MCP toolboxes"
    if [ "$MODE" = uninstall ]; then hint=" --uninstall"; else hint=""; fi
    echo "    skipped (--skip-mcp); run them later with:"
    for setup in "${MCP_SCRIPTS[@]}"; do echo "      bash ${setup#$REPO_ROOT/}$hint"; done
elif [ "${#MCP_SCRIPTS[@]}" -gt 0 ]; then
    MCP_ARGS=()
    [ "$MODE" = uninstall ] && MCP_ARGS+=(--uninstall)
    [ "$DRY_RUN" = 1 ] && MCP_ARGS+=(--dry-run)
    [ "$SKIP_KEYS" = 1 ] && MCP_ARGS+=(--skip-keys)
    [ "$PURGE_KEYS" = 1 ] && MCP_ARGS+=(--purge-keys)
    echo ""
    echo "-- MCP toolboxes"
    for setup in "${MCP_SCRIPTS[@]}"; do
        # A toolbox that fails to build (no network, no python) must not take the
        # skill links down with it — report it at the end and keep going.
        if ! bash "$setup" ${MCP_ARGS+"${MCP_ARGS[@]}"}; then
            MCP_FAILED+=("${setup#$REPO_ROOT/}")
            echo "    ^ FAILED — skills are still installed; see above" >&2
        fi
    done
fi

# ==============================================================================
# Private profile — lives outside research-harness in ~/.research-harness/profile
# ==============================================================================
COWRITER_SELECTED=0
for name in "${SKILLS[@]}"; do
    [ "$name" = "co-writer" ] && COWRITER_SELECTED=1
done
COWRITER_SCRIPT="$HARNESS_DIR/co-writer/scripts/cowriter.py"
VOICE_FAILED=0
VOICE_ERROR=""

is_git_url() {
    case "$1" in
        git@*:*|http://*|https://*|ssh://*|git://*|file://*|*.git) return 0 ;;
        *) return 1 ;;
    esac
}

normalize_git_url() {
    local u="${1%/}"
    u="${u%.git}"
    case "$u" in
        file://*)
            printf '%s' "$u"
            return ;;
        ssh://*|https://*|http://*|git://*)
            u="${u#*://}"
            u="${u#*@}" ;;
        *@*:*)
            u="${u#*@}"
            u="${u/:/\/}" ;;
    esac
    case "$u" in
        */*)
            local host="${u%%/*}"
            local rest="${u#*/}"
            host="$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')"
            printf '%s/%s' "$host" "$rest" ;;
        *)
            printf '%s' "$u" ;;
    esac
}

profile_origin_url() {
    local dir="$1"
    if [ -e "$dir/.git" ] \
            && git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        git -C "$dir" remote get-url origin 2>/dev/null || true
    fi
}

describe_profile_path() {
    local path="$1"
    local desc="$path"
    if [ -L "$path" ]; then
        desc="$path -> $(readlink "$path")"
    fi
    local origin=""
    origin="$(profile_origin_url "$path")"
    if [ -n "$origin" ]; then
        desc="$desc (origin: $origin)"
    fi
    printf '%s' "$desc"
}

profile_last_updated() {
    local dir="$1"
    if [ -e "$dir/.git" ] \
            && git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        git -C "$dir" log -1 --format='%cs (%cr)' 2>/dev/null || true
        return 0
    fi
    if [ -d "$dir" ] && command -v python3 >/dev/null 2>&1; then
        python3 - "$dir" <<'PY' 2>/dev/null || true
import datetime, pathlib, sys
root = pathlib.Path(sys.argv[1])
latest = root.stat().st_mtime
for p in root.rglob("*"):
    try:
        m = p.stat().st_mtime
    except OSError:
        continue
    if m > latest:
        latest = m
print(datetime.datetime.fromtimestamp(latest).strftime("%Y-%m-%d"))
PY
    fi
}

print_existing_profile_status() {
    local path="$1"
    local loc="$path"
    if [ -L "$path" ]; then
        loc="$path -> $(readlink "$path")"
    fi
    echo "    We already have your profile here: $loc"
    local origin=""
    origin="$(profile_origin_url "$path")"
    local updated=""
    updated="$(profile_last_updated "$path")"
    if [ -n "$origin" ]; then
        echo "    synced with: $origin${updated:+ (last updated: $updated)}"
    elif [ -e "$path/.git" ] \
            && git -C "$path" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "    local git repo (no remote)${updated:+ (last updated: $updated)}"
    elif [ -n "$updated" ]; then
        echo "    local directory (last updated: $updated)"
    else
        echo "    local directory"
    fi
}

backup_existing_path() {
    local path="$1"
    if [ ! -e "$path" ] && [ ! -L "$path" ]; then
        return 0
    fi
    if [ -L "$path" ]; then
        rm -f "$path"
        return 0
    fi
    local stamp=""
    stamp="$(date +%Y%m%d-%H%M%S)"
    local bak="${path}.bak-${stamp}"
    local n=1
    while [ -e "$bak" ] || [ -L "$bak" ]; do
        bak="${path}.bak-${stamp}-${n}"
        n=$((n + 1))
    done
    mv "$path" "$bak"
    echo "    backed up previous profile: $path -> $bak"
}

expand_tilde() {
    case "$1" in
        "~")   printf '%s' "$HOME" ;;
        "~/"*) printf '%s/%s' "$HOME" "${1#"~/"}" ;;
        *)     printf '%s' "$1" ;;
    esac
}

ask_tty() {
    if { : </dev/tty; } 2>/dev/null; then read "$@" </dev/tty; else read "$@"; fi
}

show_voice_profile() {
    # The profile's layers and versions; a version-1 flat profile gets the
    # command that moves it into core/ + genres/paper/.
    python3 "$COWRITER_SCRIPT" profile 2>/dev/null \
        | grep -E '^(layout|  [a-z][a-z0-9_-]* +v)' | sed 's/^/    /' || true
}

sync_git_voice_profile() {
    local dir="$1"
    local branch="${2:-}"
    # Only sync when the profile directory itself is a git repository root.
    if [ ! -e "$dir/.git" ] \
            || ! git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        return 0
    fi

    local current_branch=""
    current_branch="$(git -C "$dir" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
    local upstream=""
    upstream="$(git -C "$dir" rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null || true)"
    local has_origin=0
    if git -C "$dir" remote get-url origin >/dev/null 2>&1; then
        has_origin=1
    fi

    if [ -z "$upstream" ] && [ "$has_origin" = 0 ] && [ -z "$branch" ]; then
        echo "    sync: local git repo with no remote — skipped"
        return 0
    fi

    if [ "$DRY_RUN" = 1 ]; then
        if [ -n "$branch" ] && [ "$branch" != "$current_branch" ]; then
            echo "    [dry-run] would switch $dir to branch $branch and sync via git pull --ff-only"
        else
            echo "    [dry-run] would sync $dir via git pull --ff-only"
        fi
        return 0
    fi

    if ! git -C "$dir" diff --quiet || ! git -C "$dir" diff --cached --quiet; then
        echo "    warning: uncommitted local changes in $dir — skipped voice profile sync" >&2
        echo "    (commit or stash local edits, then run: git -C \"$dir\" pull --ff-only)" >&2
        return 0
    fi

    if [ -n "$branch" ] && [ "$branch" != "$current_branch" ]; then
        local fetch_out=""
        if [ "$has_origin" = 1 ]; then
            if ! fetch_out="$(git -C "$dir" fetch origin "$branch" 2>&1)"; then
                echo "    warning: could not fetch branch '$branch' from origin — keeping current profile" >&2
                printf '%s\n' "$fetch_out" | sed 's/^/      /' >&2
                return 0
            fi
        fi
        local co_out=""
        if git -C "$dir" show-ref --verify --quiet "refs/heads/$branch"; then
            if ! co_out="$(git -C "$dir" checkout "$branch" 2>&1)"; then
                echo "    warning: could not switch to branch '$branch' — keeping current profile" >&2
                printf '%s\n' "$co_out" | sed 's/^/      /' >&2
                return 0
            fi
        elif [ "$has_origin" = 1 ] \
                && git -C "$dir" show-ref --verify --quiet "refs/remotes/origin/$branch"; then
            if ! co_out="$(git -C "$dir" checkout -b "$branch" --track "origin/$branch" 2>&1)"; then
                echo "    warning: could not check out origin/$branch — keeping current profile" >&2
                printf '%s\n' "$co_out" | sed 's/^/      /' >&2
                return 0
            fi
        else
            echo "    warning: branch '$branch' not found in $dir — keeping current profile" >&2
            return 0
        fi
        current_branch="$branch"
        upstream="$(git -C "$dir" rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null || true)"
    fi

    local pull_args=()
    if [ -n "$upstream" ]; then
        pull_args=(pull --ff-only)
    elif [ "$has_origin" = 1 ] && [ -n "$current_branch" ]; then
        pull_args=(pull --ff-only origin "$current_branch")
    else
        echo "    sync: detached HEAD in $dir — skipped (pass --voice-branch <branch> to track a branch)"
        return 0
    fi

    local before=""
    before="$(git -C "$dir" rev-parse --short HEAD 2>/dev/null || true)"
    local pull_out=""
    if pull_out="$(git -C "$dir" "${pull_args[@]}" 2>&1)"; then
        local after=""
        after="$(git -C "$dir" rev-parse --short HEAD 2>/dev/null || true)"
        if [ "$before" != "$after" ]; then
            echo "    synced: $before -> $after (${current_branch:-HEAD})"
        else
            echo "    synced: already up to date (${current_branch:-HEAD} @ $after)"
        fi
    else
        echo "    warning: could not fast-forward voice profile in $dir (offline or diverged); keeping current profile" >&2
        printf '%s\n' "$pull_out" | sed 's/^/      /' >&2
    fi
}

is_shared_profile() {
    # A profile shared by several skills keeps one folder per skill.
    [ -d "$1/co-writer" ] || [ -d "$1/slides" ] \
        || [ -d "$1/deep-review" ] || [ -d "$1/hypothesis-gen" ]
}

has_voice_profile() {
    [ -f "$1/core/voice-profile.md" ] || [ -f "$1/voice-profile.md" ] \
        || [ -f "$1/co-writer/core/voice-profile.md" ]
}

real_dir() {
    (cd "$1" 2>/dev/null && pwd -P)
}

link_cowriter_to() {
    # Points co-writer's store profile at a directory, unless it already is.
    local dest="$1"
    local store_profile="$2"
    [ "$COWRITER_SELECTED" = 1 ] && [ -f "$COWRITER_SCRIPT" ] || return 0
    if [ -e "$store_profile" ] \
            && [ "$(real_dir "$store_profile")" = "$(real_dir "$dest")" ]; then
        return 0
    fi
    if [ -e "$store_profile" ] && [ ! -L "$store_profile" ]; then
        echo "    note: $store_profile is a separate co-writer profile; left as is" >&2
        return 0
    fi
    python3 "$COWRITER_SCRIPT" init --link "$dest" | sed 's/^/    /'
}

adopt_shared_profile() {
    # Moves a shared profile that an older install cloned into co-writer's
    # store to the shared location every skill reads, and links it back.
    local store_profile="$1"
    if [ -e "$SHARED_PROFILE" ] || [ -L "$SHARED_PROFILE" ] \
            || ! is_shared_profile "$store_profile"; then
        return 0
    fi
    if [ "$DRY_RUN" = 1 ]; then
        echo "    [dry-run] would make $SHARED_PROFILE the shared profile (from $store_profile)"
        return 0
    fi
    mkdir -p "$(dirname "$SHARED_PROFILE")"
    if [ -L "$store_profile" ]; then
        ln -s "$(real_dir "$store_profile")" "$SHARED_PROFILE"
        echo "    shared: $SHARED_PROFILE -> $(real_dir "$store_profile")"
    else
        mv "$store_profile" "$SHARED_PROFILE"
        echo "    moved: $store_profile -> $SHARED_PROFILE (shared by every skill)"
        link_cowriter_to "$SHARED_PROFILE" "$store_profile"
    fi
}

configure_profile() {
    local store="${CO_WRITER_HOME:-$HOME/.co-writer}"
    local store_profile="$store/profile"
    local target="${CO_WRITER_PROFILE_DIR:-$store_profile}"
    local source="$VOICE_PROFILE"
    local branch="$VOICE_BRANCH"

    echo ""
    echo "-- Private profile (co-writer's voice; slides, deep-review & hypothesis-gen)"
    if [ "$MODE" = uninstall ]; then
        echo "    kept at $SHARED_PROFILE and $target (personal data is never deleted on uninstall)"
        return
    fi

    local existing_dir=""
    local existing_is_shared=0
    if [ -d "$SHARED_PROFILE" ]; then
        existing_dir="$SHARED_PROFILE"
        existing_is_shared=1
    elif has_voice_profile "$target"; then
        existing_dir="$target"
    fi

    if [ -z "$source" ] && [ -n "$existing_dir" ]; then
        print_existing_profile_status "$existing_dir"
        if [ "$DRY_RUN" != 1 ] && [ -t 0 ]; then
            echo "    Press Enter to use the same profile and pull in the latest changes,"
            printf '    else provide a local path / git repo URL: '
            ask_tty -r source || source=""
            if [ -n "$source" ] && is_git_url "$source" && [ -z "$branch" ]; then
                printf '    branch (Enter for repo default): '
                ask_tty -r branch || branch=""
            fi
        fi
        if [ -z "$source" ]; then
            sync_git_voice_profile "$existing_dir" "$branch"
            if [ "$existing_is_shared" = 1 ]; then
                if [ "$DRY_RUN" != 1 ] && [ -z "${CO_WRITER_PROFILE_DIR:-}" ] \
                        && [ ! -e "$store_profile" ] && [ ! -L "$store_profile" ] \
                        && { is_shared_profile "$SHARED_PROFILE" || has_voice_profile "$SHARED_PROFILE"; }; then
                    link_cowriter_to "$SHARED_PROFILE" "$store_profile"
                fi
            elif [ "$existing_dir" = "$store_profile" ]; then
                adopt_shared_profile "$existing_dir"
            fi
            if [ "$COWRITER_SELECTED" = 1 ]; then show_voice_profile; fi
            if [ "$DRY_RUN" != 1 ] && [ ! -t 0 ]; then
                echo "    (non-interactive — kept current profile; pass --profile <dir|git-url> to switch)"
            fi
            return
        fi
    fi

    if [ "$DRY_RUN" = 1 ]; then
        if [ -n "$source" ]; then
            if is_git_url "$source"; then
                local existing_origin=""
                existing_origin="$(profile_origin_url "$SHARED_PROFILE")"
                if [ -n "$existing_origin" ] \
                        && [ "$(normalize_git_url "$existing_origin")" = "$(normalize_git_url "$source")" ]; then
                    print_existing_profile_status "$SHARED_PROFILE"
                    sync_git_voice_profile "$SHARED_PROFILE" "$branch"
                else
                    if [ -e "$SHARED_PROFILE" ] && [ ! -L "$SHARED_PROFILE" ]; then
                        echo "    [dry-run] would back up existing $SHARED_PROFILE"
                    fi
                    echo "    [dry-run] would clone $source${branch:+ (branch $branch)} to $SHARED_PROFILE"
                fi
            else
                if [ -e "$SHARED_PROFILE" ] && [ ! -L "$SHARED_PROFILE" ]; then
                    echo "    [dry-run] would back up existing $SHARED_PROFILE"
                fi
                echo "    [dry-run] would link $SHARED_PROFILE -> $(expand_tilde "$source")"
            fi
        elif [ "$COWRITER_SELECTED" = 1 ]; then
            echo "    [dry-run] would initialize starter voice profile (v0.0.0) at $target"
            echo "    [dry-run] (or prompt interactively for a local path / private git repo URL)"
        else
            echo "    [dry-run] no private profile; the skills would use their public defaults"
        fi
        return
    fi

    if [ -z "$source" ]; then
        if [ -t 0 ]; then
            echo "    Personal data lives outside this repo, in a private profile at: $SHARED_PROFILE"
            echo "    Press Enter to skip (co-writer starts a blank v0.0.0 voice that learns from your edits),"
            printf '    or enter a local path / private git repo URL: '
            ask_tty -r source || source=""
            if [ -n "$source" ] && is_git_url "$source" && [ -z "$branch" ]; then
                printf '    branch (Enter for repo default): '
                ask_tty -r branch || branch=""
            fi
        else
            echo "    note: non-interactive stdin — skipped private repo prompt (pass --profile <dir|git-url> to connect one)"
        fi
    fi

    if [ -z "$source" ]; then
        if [ "$COWRITER_SELECTED" != 1 ]; then
            echo "    none: the skills use their public defaults"
            echo "    Connect a private profile later with:"
            echo "      bash scripts/install.sh --profile <path-or-git-url>"
            return
        fi
        if python3 "$COWRITER_SCRIPT" init | sed 's/^/    /'; then
            echo "    location: $target"
            echo "    Connect a private profile later with:"
            echo "      bash scripts/install.sh --profile <path-or-git-url>"
            echo "    or: python3 $COWRITER_SCRIPT init --link <local-voice-repo>"
        else
            VOICE_ERROR="failed to initialize starter co-writer profile at $target"
            VOICE_FAILED=1
        fi
        return
    fi

    if is_git_url "$source"; then
        if [ -e "$SHARED_PROFILE" ] || [ -L "$SHARED_PROFILE" ]; then
            local existing_origin=""
            existing_origin="$(profile_origin_url "$SHARED_PROFILE")"
            if [ -n "$existing_origin" ] \
                    && [ "$(normalize_git_url "$existing_origin")" = "$(normalize_git_url "$source")" ]; then
                print_existing_profile_status "$SHARED_PROFILE"
                sync_git_voice_profile "$SHARED_PROFILE" "$branch"
                link_cowriter_to "$SHARED_PROFILE" "$store_profile"
                if [ "$COWRITER_SELECTED" = 1 ]; then show_voice_profile; fi
                return
            fi
        fi
        mkdir -p "$(dirname "$SHARED_PROFILE")"
        local staging=""
        staging="$(dirname "$SHARED_PROFILE")/.profile-staging.$$"
        rm -rf "$staging"
        local clone_args=(clone)
        [ -n "$branch" ] && clone_args+=(--branch "$branch")
        clone_args+=("$source" "$staging")
        if git "${clone_args[@]}"; then
            backup_existing_path "$SHARED_PROFILE"
            mv "$staging" "$SHARED_PROFILE"
            echo "    cloned: $source -> $SHARED_PROFILE"
            if [ -z "${CO_WRITER_PROFILE_DIR:-}" ] \
                    && [ -e "$store_profile" ] && [ ! -L "$store_profile" ]; then
                backup_existing_path "$store_profile"
            fi
            link_cowriter_to "$SHARED_PROFILE" "$store_profile"
            if [ "$COWRITER_SELECTED" = 1 ]; then show_voice_profile; fi
        else
            rm -rf "$staging"
            VOICE_ERROR="git clone failed for $source -> $SHARED_PROFILE (previous profile left untouched)"
            VOICE_FAILED=1
        fi
    else
        source="$(expand_tilde "$source")"
        if [ ! -d "$source" ]; then
            VOICE_ERROR="$source is not a directory"
            echo "    error: $VOICE_ERROR" >&2
            VOICE_FAILED=1
            return
        fi
        if [ -e "$SHARED_PROFILE" ] \
                && [ "$(real_dir "$SHARED_PROFILE")" = "$(real_dir "$source")" ]; then
            print_existing_profile_status "$SHARED_PROFILE"
            sync_git_voice_profile "$SHARED_PROFILE" "$branch"
            link_cowriter_to "$SHARED_PROFILE" "$store_profile"
            if [ "$COWRITER_SELECTED" = 1 ]; then show_voice_profile; fi
            return
        fi
        backup_existing_path "$SHARED_PROFILE"
        mkdir -p "$(dirname "$SHARED_PROFILE")"
        ln -sfn "$(real_dir "$source")" "$SHARED_PROFILE"
        echo "    linked: $(describe_profile_path "$SHARED_PROFILE")"
        if [ "$COWRITER_SELECTED" = 1 ]; then
            if [ -n "${CO_WRITER_PROFILE_DIR:-}" ]; then
                echo "    CO_WRITER_PROFILE_DIR is set to $CO_WRITER_PROFILE_DIR; linking default $store_profile"
            elif [ -e "$store_profile" ] && [ ! -L "$store_profile" ]; then
                backup_existing_path "$store_profile"
            fi
            if python3 "$COWRITER_SCRIPT" init --link "$source" | sed 's/^/    /'; then
                :
            else
                VOICE_ERROR="failed to link co-writer profile to $source"
                VOICE_FAILED=1
                return
            fi
        fi
        sync_git_voice_profile "$SHARED_PROFILE" "$branch"
        if [ "$COWRITER_SELECTED" = 1 ]; then show_voice_profile; fi
    fi
}

SHARED_PROFILE="$(expand_tilde "${RESEARCH_HARNESS_PROFILE:-$HOME/.research-harness/profile}")"
[ -f "$COWRITER_SCRIPT" ] || COWRITER_SELECTED=0
PROFILE_SELECTED="$COWRITER_SELECTED"
for name in "${SKILLS[@]}"; do
    case "$name" in
        slides-style|deep-review|hypothesis-gen)
            [ -d "$HARNESS_DIR/$name" ] && PROFILE_SELECTED=1 ;;
    esac
done
if [ "$PROFILE_SELECTED" = 1 ]; then
    configure_profile
elif [ -n "$VOICE_PROFILE" ] && [ "$MODE" = install ]; then
    echo ""
    echo "-- Private profile"
    echo "    skipped: no selected harness reads it (${SKILLS[*]})"
fi

# ==============================================================================
# Maintenance workspaces — lives outside research-harness in
# ~/.research-harness/maintenance/workspaces.json (external projects stay opt-in)
# ==============================================================================
HARNESS_UPDATE_SELECTED=0
for name in "${SKILLS[@]}"; do
    [ "$name" = "harness-update" ] && [ -d "$HARNESS_DIR/$name" ] \
        && HARNESS_UPDATE_SELECTED=1
done
MAINTENANCE_HOME="$(expand_tilde "${RESEARCH_HARNESS_MAINTENANCE_HOME:-$HOME/.research-harness/maintenance}")"
MAINTENANCE_FAILED=0

configure_maintenance() {
    echo ""
    echo "-- Maintenance workspaces (harness-update)"
    if [ "$MODE" = uninstall ]; then
        echo "    kept at $MAINTENANCE_HOME (private maintenance state is never deleted on uninstall)"
        return
    fi
    local options=(
        --path "$REPO_ROOT"
        --maintenance-home "$MAINTENANCE_HOME"
        --role research-harness-repo
        --source installer
    )
    [ "$DRY_RUN" = 1 ] && options+=(--dry-run)
    if ! python3 "$CONFIG_HELPER" workspace "${options[@]}"; then
        MAINTENANCE_FAILED=1
    fi
}

if [ "$HARNESS_UPDATE_SELECTED" = 1 ]; then
    configure_maintenance
fi

# ==============================================================================
# Tools the skills run — checked, never installed
# ==============================================================================
# code-style formats, lints and type-checks through uv (uvx ruff, uv run mypy),
# and its checker needs Python 3.10+. Without them the skills still load and
# their rules still apply; only the checks cannot run. So a missing tool is
# reported, here and in the summary, and does not fail the install.
MISSING_TOOLS=()
if [ "$MODE" = install ]; then
    echo ""
    echo "-- Tools"
    if command -v uv >/dev/null 2>&1; then
        echo "    uv: $(uv --version 2>/dev/null || echo found)"
    else
        echo "    uv: NOT FOUND — code-style runs ruff and mypy through it. Install with"
        echo "        curl -LsSf https://astral.sh/uv/install.sh | sh"
        echo "      (other ways: https://docs.astral.sh/uv/getting-started/installation/)"
        MISSING_TOOLS+=(uv)
    fi
    if command -v python3 >/dev/null 2>&1; then
        py_version="$(python3 -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || echo unknown)"
        if python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
            echo "    python3: $py_version"
        else
            echo "    python3: $py_version — older than 3.10, which code-style's checker needs"
            echo "      (inside a uv project, 'uv run' supplies its own Python)"
        fi
    else
        echo "    python3: NOT FOUND — the skills' scripts need Python 3.10+"
        MISSING_TOOLS+=(python3)
    fi
    # Codex runs shell commands in a sandbox that, by default, has no network
    # and cannot write uv's cache, so every uv call (and every registry call
    # made outside the MCP toolboxes) stops for approval. Widening the sandbox
    # is the user's decision; this only says how.
    CODEX_CFG="$CODEX_DIR/config.toml"
    if [ "$CODEX_FOUND" = 1 ] && command -v uv >/dev/null 2>&1 \
            && ! grep -qs "$(uv cache dir 2>/dev/null)" "$CODEX_CFG"; then
        echo "    codex sandbox: uv cannot write its cache there, so Codex will ask before"
        echo "      each uv command. To let uv run inside the sandbox, see README.md,"
        echo "      \"Codex sandbox\"."
    fi
fi

# ==============================================================================
echo ""
if [ "$DRY_RUN" = 1 ]; then
    echo "Dry run — nothing was changed. Rerun without --dry-run to $MODE."
elif [ "$MODE" = uninstall ]; then
    echo "Uninstalled. Restart each harness to drop the skills from its menu."
    echo "The repo itself is untouched — delete this clone by hand if you want it gone."
else
    echo "Done. Harnesses load at the NEXT session start of each backend."
    if [ "${#SELECTED_SKILLS[@]}" -gt 0 ]; then
        printf 'To refresh this selection: git pull && bash scripts/install.sh'
        for selected in "${SELECTED_SKILLS[@]}"; do printf ' --harness %q' "$selected"; done
        echo
        echo "Referenced collaborator harnesses are separate selections; install them when their capabilities are needed."
    else
        echo "To update this machine later:  git pull && bash scripts/install.sh"
        echo "(new harnesses get linked into Claude Code and Antigravity; Codex finds them automatically)."
    fi
    echo "Registry API keys (cite-check) can be entered or changed any time with:"
    echo "  bash harness/cite-check/mcp/setup_mcp.sh --keys"
    if [ "$VOICE_FAILED" = 0 ] && [ "$PROFILE_SELECTED" = 1 ]; then
        if [ -d "$SHARED_PROFILE" ]; then
            echo "Private profile: $(describe_profile_path "$SHARED_PROFILE")"
        fi
        if [ "$COWRITER_SELECTED" = 1 ] && [ -f "$COWRITER_SCRIPT" ]; then
            cw_target="${CO_WRITER_PROFILE_DIR:-${CO_WRITER_HOME:-$HOME/.co-writer}/profile}"
            echo "Co-Writer voice profile: $(describe_profile_path "$cw_target")"
            echo "  python3 harness/co-writer/scripts/cowriter.py profile"
        fi
    fi
    if [ "$HARNESS_UPDATE_SELECTED" = 1 ]; then
        echo "Harness-update workspace registry lives at $MAINTENANCE_HOME/workspaces.json"
        echo "  (this clone is registered; external project repos remain opt-in)."
    fi
fi
if [ "${#MISSING_TOOLS[@]}" -gt 0 ]; then
    echo ""
    echo "Missing tools (see '-- Tools' above): ${MISSING_TOOLS[*]}"
fi
if [ "${#MCP_FAILED[@]}" -gt 0 ]; then
    echo ""
    echo "But these MCP toolboxes did not finish:" >&2
    for f in "${MCP_FAILED[@]}"; do echo "  bash $f" >&2; done
    echo "Fix the error above and rerun that script (or this one)." >&2
    exit 1
fi

if [ "$VOICE_FAILED" = 1 ]; then
    echo "Private profile setup did not finish: ${VOICE_ERROR:-see above}." >&2
    exit 1
fi

if [ "$MAINTENANCE_FAILED" = 1 ]; then
    echo "Maintenance workspace registration did not finish; see above." >&2
    exit 1
fi

if [ "$LINK_FAILED" = 1 ]; then
    echo "Some skill links conflicted with another installation; see above." >&2
    exit 1
fi
