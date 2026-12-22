#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# co-writer's update, run when the author asks for it ("co-writer update"):
# harvest the logs, each document's git history and every agent's
# transcripts; if there are edits no digest has seen, write one packet per
# genre with new edits, have an agent digest each into a proposal, and file
# the proposals for the author to rule on in "co-writer review". The profile
# is never changed here.
#
#   update.sh [--manual]
#
# The digest agent is a headless Claude Code run confined to the packet
# directory (Read/Write/Glob/Grep only). Set CO_WRITER_DIGEST_CMD to use
# another agent: it is run with the packet directory as its working
# directory and the prompt as its one argument, and must leave proposal.md
# there. A copy of the output goes to $CO_WRITER_HOME/update.log.

set -euo pipefail

manual=false
if [[ "${1:-}" == "--manual" && $# -eq 1 ]]; then
  manual=true
elif [[ $# -ne 0 ]]; then
  echo "usage: update.sh [--manual]" >&2
  exit 2
fi

SKILL="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STORE="${CO_WRITER_HOME:-$HOME/.co-writer}"
COWRITER=(python3 "$SKILL/scripts/cowriter.py")
mkdir -p "$STORE"
exec > >(tee -a "$STORE/update.log") 2>&1
echo "== $(date -Iseconds) co-writer update"

"${COWRITER[@]}" harvest

set +e
packets="$("${COWRITER[@]}" packet)"
status=$?
set -e
if [[ $status -eq 3 ]]; then
  echo "$packets"
  exit 0
elif [[ $status -ne 0 ]]; then
  echo "packet creation failed (exit $status)" >&2
  exit "$status"
fi
mapfile -t packet_list <<<"$packets"
for packet in "${packet_list[@]}"; do echo "packet: $packet"; done
if [[ "$manual" == true ]]; then
  echo "Follow digest.md in each packet above in the current agent session."
  for packet in "${packet_list[@]}"; do
    echo "Then run: python3 '$SKILL/scripts/cowriter.py' file '$packet'"
  done
  exit 0
fi

prompt="You are running the co-writer digest. Read digest.md in this \
directory and follow it exactly: read packet.json, pairs.jsonl, notes.md, \
core/, genre/, other-genres/ and any extra-*.md here, and write \
proposal.md here. Write no other file."

for packet in "${packet_list[@]}"; do
  if [[ -n "${CO_WRITER_DIGEST_CMD:-}" ]]; then
    (cd "$packet" && $CO_WRITER_DIGEST_CMD "$prompt")
  elif command -v claude >/dev/null; then
    (cd "$packet" && claude -p "$prompt" \
      --allowedTools "Read,Write,Glob,Grep" \
      --permission-mode acceptEdits \
      --output-format text >digest.out)
  else
    echo "no digest agent (install claude or set CO_WRITER_DIGEST_CMD);" \
      "packet left at $packet: digest it in a session with references/digest.md"
    continue
  fi
  "${COWRITER[@]}" file "$packet"
done
