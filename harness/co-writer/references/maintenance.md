# Maintenance — the improvement loop

Not read at write time. How the profile starts, lives outside the public skill
repository, and improves from use: setup, log, update (harvest and digest),
review, eval, new genre. Logging happens at every rewrite; the update runs only
when the author asks for it; the profile changes only when the author rules.
Everything below happens per genre: each genre has its own overlay, its own
packets and proposals and its own version; the core changes only through a
candidate scoped to it.

```
route ──► genre of the file (registry; signals; else ask the author once)
every rewrite ──► cowriter.py log ──► ~/.co-writer/documents/<doc>/log/ (+ snapshot of the file)
                                                  │
author edits the text (file, Overleaf, chat)      │
                                                  ▼
"co-writer update" ──► update.sh ──► harvest, file by file ──► pairs.jsonl (genre, draft → delivered → accepted)
                                       │
                                       ▼  for each genre with a new edit
                    packet <stamp>-<genre> ──► digest agent ──► proposals/<stamp>-<genre>.md  (status: pending)
                                                              │
                    "co-writer review" ◄──────────────────────┘
                      the author rules on each candidate ──► ~/.co-writer/profile/genres/<genre>/ (scope genre, override)
                                                         └─► ~/.co-writer/profile/core/          (scope core)
```

## 0. Profile location & private repo setup

Personal voice data never lives in `research-harness`. It lives in the active
profile directory, as `core/` and `genres/<genre>/`, resolved in order:

1. `$CO_WRITER_PROFILE_DIR` (if set and non-empty),
2. `$CO_WRITER_HOME/profile/` (default `~/.co-writer/profile/`),

and, when the directory found is a private profile shared by several skills
(one folder per skill), its `co-writer/` folder. `scripts/install.sh
--profile <dir|git-url>` clones or links such a profile at
`~/.research-harness/profile/` and points `~/.co-writer/profile/` at it.

Run `python3 <skill>/scripts/cowriter.py profile` to inspect the layers and
their versions, and `cowriter.py profile --genre G --render` for the one file
a writer reads. A version-1 profile (one flat `voice-profile.md`, the paper
profile) is moved into `genres/paper/` by `cowriter.py migrate-profile`
(`git mv` inside a git repository; nothing is committed); its general rules
reach the core only through a ruled proposal.

Two ways to initialize it:

- **Fresh user (builds slowly from edits):**
  `python3 <skill>/scripts/cowriter.py init`
  Copies the `0.0.0` starter core and one starter overlay per genre (each
  `voice-profile.md`, `counterexamples.md`, `lexicon.json`) into
  `~/.co-writer/profile/`. The skill works immediately with preservation
  rules, generic anti-AI defaults and each genre's baseline; each
  `"co-writer update"` + `"co-writer review"` cycle adds rules, Never/keep
  words, and verbatim specimens from the author's own edits.
- **Private voice repository (sync across machines):**
  Keep `core/` and `genres/` in a private git repository (raw logs,
  snapshots, harvested pairs, and proposals stay local in `~/.co-writer/`),
  then link it once per machine:
  `python3 <skill>/scripts/cowriter.py init --link /path/to/my-co-writer-voice`

## 1. Log (every rewrite, any agent)

[session-log.md](session-log.md): `cowriter.py log` after each delivery,
`cowriter.py session` at the end. One script, one format, one location —
`~/.co-writer/`, never a repository. `log` also snapshots the `.tex` as it
stands, so the state at delivery is kept even if it is never committed.

## 2. Update ("co-writer update", when the author asks)

`bash <skill>/scripts/update.sh` harvests, then digests whatever the last
update has not seen. Nothing runs on a schedule. The two halves:

### Harvest

`cowriter.py harvest` rebuilds `~/.co-writer/pairs.jsonl` (and the readable
`pairs.md`) for every document in `~/.co-writer/documents.json`. A file is
registered, with its genre, the first time something is logged or routed for
it (`harvest --add FILE` registers one by hand). Events are joined file by
file, each in its format: LaTeX; Markdown, MyST and Quarto (code fences,
front matter, directive options and tables are not prose); py:percent
scripts and Jupyter notebooks (markdown cells only). A `.tex` an agent
touches anywhere in a document's repository is registered automatically;
any other file only when logged, routed or added, so a repository's code is
never read as prose. It reads:

| source | what it gives |
|---|---|
| the store's log entries | deliveries with their slot and profile version; the author's Notes |
| the paper's git history, commit by commit | the file as it stood (Overleaf syncs land here); commits with AI `Co-Authored-By:` trailers or agent fingerprints in the `.tex` diff are flagged `ai-touched` |
| snapshots of the working tree, at each `log` and each harvest | uncommitted states |
| Claude Code, `~/.claude/projects/*/*.jsonl` | Edit/Write/MultiEdit on the `.tex`, prose in Bash splices, Read results, the author's turns |
| Codex, `${CODEX_HOME:-~/.codex}/sessions/YYYY/MM/DD/rollout-*.jsonl` and `archived_sessions/` | `apply_patch` hunks on the `.tex` (cut back to the lines they change), prose in shell splices, `exec_command` output that prints it (direct or from a code-mode `exec` script), the author's turns; sessions Codex imported from Claude Code are skipped |
| Antigravity, `~/.gemini/antigravity/conversations/*.db` | `edit_file` / `write_file` and legacy `replace_file_content` / `multi_replace_file_content` / `write_to_file` edits (the new text and the text it replaced), `view_file` results, the author's turns |

A session is included if it mentions the paper's repository path; which
directory the agent ran in does not matter. For each delivered paragraph or
caption it finds the **accepted** version (the last version seen before an
agent next rewrote it) and, where it can, the author's **draft** that the
delivery rewrote, and records the author's turns in between as
**feedback**. Text an agent delivered is never counted as the author's.
Agents often edit by script (a Python heredoc with a dictionary of
replacements, `re.sub`, `sed -i`): whatever of that the harvester cannot
read, it still knows the file changed, so the next version of the file it
sees (a read, a snapshot, a log entry's input, a commit) counts as that
agent's delivery, never as the author's acceptance. A changed harvester
replaces the records an older one paired; digested status carries over.
(Found 2026-12-01: 47 of 62 "author edits" on one grant, and 48 records in
this store, were an agent's own script edits.) A
paragraph the author merged from two deliveries has the merged-in words
marked `agent_spans`. Paragraphs kept verbatim are recorded too (`kind:
kept`); they are evidence the delivery was right.

**Another machine.** Work done on another computer (a laptop) reaches the
loop through an export of that machine's transcripts and repositories:
`cowriter.py homes --add DIR --host NAME` records a folder laid out like a
home directory (`.claude/projects`, `.codex/sessions`,
`.gemini/antigravity/conversations`), and every harvest reads it after the
local ones. A repository cloned here from that machine (for example from a
git bundle) is registered as usual and told the path it had there,
`cowriter.py doc <doc> --alias /home/me/Documents/grant`, because its
transcripts name it by that path. Before such material enters the real
store, harvest it into a scratch store (`CO_WRITER_HOME=…`) and check it:
the export may carry other people's files, templates and agent output.

A document that is mostly an agent's text, edited by the author, is marked
`cowriter.py doc <doc> --evidence weak --note "<why>"`; its records stay in
the loop as weak evidence (see [digest.md](digest.md)).

`cowriter.py status` prints the active profile path and core version, then
for each genre the counts and the mean edit distance per overlay version (a
later version is better if and only if the author edits less), and any
proposal awaiting a ruling.

### Digest

`cowriter.py packet` writes `~/.co-writer/packets/<stamp>-<genre>/` for each
genre with at least one edited record not yet digested. A packet holds that
genre's records, its log Notes since its last proposal, copies of the core
and the genre's layer, the other genres' overlays (read only) and the brief
[digest.md](digest.md). An agent confined to that directory follows the brief
and writes `proposal.md`: each record sorted into voice, content, artifact or
trim, the voice edits clustered, and each cluster made into one candidate
change, scoped to the genre, the core or an override, with its evidence and
a lean. `cowriter.py file PACKET` moves the proposal to
`~/.co-writer/proposals/` and marks its records digested (by id, and by
genre, document and delivered text, so a re-paired record is not digested
twice).

The digest never edits the profile. It proposes; the author rules.

For a digest in the current Codex, Claude, or Antigravity session, run
`bash <skill>/scripts/update.sh --manual`. This prepares the packet without
starting another agent, even if Claude is installed or
`CO_WRITER_DIGEST_CMD` is set. Follow its `digest.md`, write `proposal.md`,
then run `cowriter.py file PACKET`. Explicit logging works on every agent;
transcript harvesting is optional enrichment and depends on locally available
transcript formats. After the update, tell the author how many edits were
digested and offer "co-writer review".

## 3. Review (the author, when a proposal is pending)

co-writer mentions a pending proposal once, at the end of any session in
which it is used (`cowriter.py status --brief` prints a line only when there
is one). When the author says "co-writer review":

1. Open the oldest pending proposal. Give the author the candidates one at a
   time: the change, its scope, the evidence as the few changed words, your
   lean. One question per candidate: **adopt**, **test**, **hold** or
   **reject**; the author may also move a candidate's scope (genre ↔ core).
2. **Adopt**: apply the change to the layer its scope names —
   `genres/<genre>/` for genre and override, `core/` for core — in
   `voice-profile.md` (or `counterexamples.md`, and `lexicon.json` when
   adding a mechanical Never/allow pattern), exactly as ruled.
   A specimen is the author's text verbatim except for obvious typing
   slips (a misspelling, a dropped or doubled word, a wrong agreement),
   which are corrected and each correction noted under the specimen; the
   wording, punctuation choices and constructions stay as written (the
   author's ruling, 2026-12-01).
3. **Test**: run co-writer in a fresh context (a subagent that has not seen
   this conversation) on the listed records' `draft` (or `delivered`, where
   no draft) with the amended rendered profile and nothing the author said,
   and
   compare with their `accepted` text: the change passes if the new output
   makes the author's edit unprompted, meaning its similarity to `accepted`
   rises for most of the listed records. Passing adopts. Failing rejects.
4. **Reject**, or a failed test: record the candidate in the Rejected
   section of the layer it was scoped to, with the reason (the author's
   words, or what the test showed), so it is not proposed again.
5. **Hold**: nothing changes; the next digest sees it again, and
   recurrence is evidence.
6. Under the proposal's `## Rulings`, one line per candidate with the
   ruling, then change its header to `status: ruled`. Bump the Version line
   of each layer that changed and add one changelog entry per changed layer
   for the whole review. In a git-backed profile, commit the layers with
   the proposal's name in the message.

A proposal is ruled all at once or not at all; a half-reviewed proposal stays
pending.

## 4. Eval (at each profile version)

The protocol in `eval/README.md`: six fixed paper inputs, rewritten and
edited by the author, harvested like any document. A genre gets its own
fixed inputs once its overlay has specimens.

## 5. Bootstrapping a genre from finished documents

To jumpstart a genre's starter overlay from the author's finished documents
of that genre (or fold in a new one): get their prose (`scripts/extract_prose.py`
for `.tex`; the markdown cells of notebooks and py:percent scripts; the text
of Markdown pages), keeping only text the author wrote, not an agent (check
the history: commits with agent trailers, or files an agent generated, are
out); run [extraction.md](extraction.md) over the set, for that genre, into
`<profile>/genres/<genre>/extraction-report.md`; run the genre questions of
[interview.md](interview.md) (answers in `<profile>/genres/<genre>/interview.md`);
and revise the overlay. What the extraction finds in every genre already on
file is proposed for the core in a co-writer review, never written there
directly. Rules whose evidence disappears are demoted, not kept.

The interview's Part 1 (who the author is) runs once, for the core; its
genre questions run once per genre. An overlay has a 300-line cap and the
core 250 — past it, compress; do not append.

## 6. A new genre

`cowriter.py init --genre <name>` adds an overlay from the generic starter
and a `genre.json` (title, slots, registers, routing signals) to fill in as
the author's documents show them; `route --set <name>` assigns files to it.
It learns from edits like any other genre.
