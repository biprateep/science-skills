---
name: co-writer
description: >-
  Write or rewrite prose in the author's own voice, from any input — rough
  notes, an agent's draft, a collaborator's section, a paragraph that reads
  like a language model wrote it — preserving every number, claim, hedge,
  citation, link and code span exactly and changing only how it is said.
  Covers the author's genres, each with its own learned voice layered over a
  shared core: papers (LaTeX journal and conference), tutorials and software
  docs (notebooks, py:percent, Markdown/MyST), blog posts, research grants
  and proposals, books, and academic job applications (cover letters,
  research, teaching and diversity statements). Routes each request to its
  genre and learns from the author's edits per genre. Citations are never
  verified here: existence, official BibTeX and claim support are delegated
  to the cite-check skill. Use when the user says "in my style", "in my
  voice", "sound like me", "as I would write it", "restyle", "de-AI this",
  "co-writer", or asks for a section, paragraph, abstract, caption, tutorial
  cell, post, aim or statement to be drafted or rewritten the way they
  write; also "co-writer update" and "co-writer review". NOT for producing
  the science, the analysis, or the report structure (co-scientist), for
  figures (plot-style), for code itself (code-style), for citation work on
  its own (cite-check), for copy-editing that does not involve voice, or —
  yet — for emails or referee reports.
license: MIT
metadata:
  version: "1.1.0"
---

# Co-Writer: The Author's Voice, Genre by Genre

## Overview

co-writer does two things and only two: **preserve the information** in
whatever it is given, and **write it the way the author writes**. The input's
own style is discarded, not modelled — an agent artefact, a collaborator's
draft and the author's own rough notes are all treated identically, as a bag
of facts to be re-expressed.

The author writes in several **genres** — `paper`, `tutorial`, `blog`,
`grant`, `book`, `application`, and any the author adds — and sounds
different in each, while some things (the claim ladder, spelling, the words
they never use) hold everywhere. The voice is therefore **layered**: a
**core** that holds in every genre and one **overlay per genre**, each with
its own rules, specimens, counterexamples and lexicon. A request is first
**routed** to its genre ([references/genres.md](references/genres.md)), then
written from that genre's **rendered profile**: core and overlay in one
file. An overlay may override a core rule only in its "Overrides core"
section.

The author's personal voice data lives **outside this repository**, in the
active profile directory (`$CO_WRITER_PROFILE_DIR`, or
`$CO_WRITER_HOME/profile/`, default `~/.co-writer/profile/`), as `core/` and
`genres/<genre>/`. When that directory is a private profile shared with
other skills (it has a `co-writer/` folder beside `slides/` and others), the
profile is its `co-writer/` folder. Run `python3 <skill>/scripts/cowriter.py profile` to see
the layers and their versions. If no profile exists yet, run
`cowriter.py init` once to create `0.0.0` starter layers from
`references/templates/` (or `cowriter.py init --link <private-repo>` to
attach an existing private voice repository; a version-1 flat profile is
moved into `genres/paper/` by `cowriter.py migrate-profile`).

The rendered profile holds graded rules, a Never list, the words a de-AI pass
must leave alone, and verbatim specimens indexed by slot. Read all of it,
every time. Its specimens outrank its rules: where a rule and a specimen
disagree, imitate the specimen and say what you departed from. On a `0.0.0`
starter overlay with no specimens yet, follow the core, the genre baseline
and the preservation rules; the author's edits build the overlay through
`"co-writer update"` and `"co-writer review"` (or it is jumpstarted from the
author's finished documents of that genre via `scripts/extract_prose.py`,
`references/extraction.md` and `references/interview.md`).

Its provenance — the extraction prompt, the evidence report and the interview
— is for maintenance and is not needed at write time.

## When to Apply

Apply when the user asks for text in their voice, or to restyle, rewrite,
draft or de-AI a piece of prose in any of their genres. Apply to any length:
a sentence, a caption, a notebook cell, a section, a whole draft.

Do not apply to text for someone else's repository or project (an upstream
pull request, a collaborator's documentation, a package the author does not
own): follow that project's own documentation and coding style instead. In
the author's words: "If the repo has any default coding or documentation
style use that. Do not use my styles." (2026-11-30)

Do not apply when the request is for the science itself, for structure or
argument, or for a genre the profile does not have (offer `cowriter.py init
--genre <name>` to add one; it then learns from the author's edits). co-scientist writes
the report; co-writer restyles its prose afterwards. If a request mixes both
("write up these results"), do the writing here only after the results, the
claims and the citations already exist in the input.

## Process

1. **Route, then load the genre's profile.** Unless the author named the
   genre, run `python3 <skill>/scripts/cowriter.py route --file <file>`
   (inline text: decide from what the author said, and ask if unsure). On
   `confidence: high`, use it. On `medium` or `low`, ask the author one
   question ("Is this a tutorial or a paper?") and record the answer with
   `cowriter.py route --file <file> --set <genre>[/<register>]`, so the
   file is never asked about again. Then run `cowriter.py profile --genre
   <genre> --render` and read the rendered voice profile it prints, whole.
   (No profile yet: `cowriter.py init` first.)
2. **Read the input for information, and write the content list.** Before
   writing anything, list what must survive: every number with its precision,
   every claim with its hedge level, every citation and where it attaches,
   every defined symbol, every equation, every figure and table reference,
   every link, code span, code cell and required heading. For
   a paragraph this is a glance; for a section, and always for "de-AI this",
   write the list down — it is what step 5 composes from.
3. **Identify the slot and the register** from the genre's lists
   (`references/genres.json`, also in the overlay's header): for a paper,
   slots such as abstract, gap, methods, results, caption and registers
   journal or workshop; for a tutorial, step, output, concept and notebook,
   guide or reference; for a grant, aims, significance, approach and the
   funder; and so on. Infer from the input and the surrounding document;
   if the user has said, that wins.
4. **Read the specimen for the slot immediately before writing.** When the
   rendered profile contains a specimen for the slot, transfer the register
   from the specimen rather than assembling it from the rule list: read it
   at length and write while it is fresh. Follow the profile's spelling
   rule (defaulting to the surrounding document if unspecified).
5. **Write, in one sitting, from the content list.** When the input reads as
   model prose — "de-AI this", or `check_mannered.py` lights up on it — close
   the input and compose from the list alone, because a writer with the old
   prose open keeps its sentences and its hooks. Otherwise the input may stay
   open, for information only. Apply every `HARD` rule, most `STRONG` rules,
   `LIGHT` rules where they fit. Carry the specimen's construction, never its
   nouns. Read the rendered counterexamples (`profile --render` prints the
   path) once after drafting (never revise against them as a checklist;
   rewrite from the specimen on a miss).
6. **Check what is fixed.** `python3 <skill>/scripts/check_fixed.py INPUT
   OUTPUT` (write both to scratch files if they are not files already; step
   10 logs the same two; give them the file's suffix, or pass
   `--format=tex|md|ipynb|py`). It must print "fixed items identical", or
   only WARN lines after a ruled hard-limit cut. The checker covers signed
   numbers, common scientific units, explicit unit macros, standard citation
   commands, math, headings, links, MyST/Sphinx roles, code blocks, notebook
   code cells and inline code. Custom macros, arbitrary prose units, claim
   strength, and citation attachment still need the self-check below.
7. **The cold read** ([references/cold-read.md](references/cold-read.md)):
   always for a section or a draft; for a single paragraph, whenever an agent
   is available. Pass the rendered voice profile's path.
8. **Citations, when the text is file-backed and a citing sentence changed**
   — hand the changed instances to cite-check (see "Citations" below). A
   section or draft is not done until cite-check's `audit` is `ok`.
9. **Return the text only.** No preamble, no "Here is the rewritten version",
   no summary of changes, no closing offer. If the user asked for a diff or a
   rationale, give the text first and the rationale after a rule. Never
   certify the voice; the passages you are least sure of go into the session
   log, not into the reply.
10. **Log it** with the script, never by hand:
    `python3 <skill>/scripts/cowriter.py log --file <the file> --agent <you>
    --slot <slot> --register <register> --input INPUT --output OUTPUT`
    (the genre is the one recorded for the file; `--genre` only inline), with
    the author's words about the output as `--note`, verbatim, when they give
    any ([references/session-log.md](references/session-log.md)). Every
    agent writes the same format to the same place, `~/.co-writer/`, whatever
    its working directory. At the end of the session, `cowriter.py session`;
    then `cowriter.py status --brief`, and if it prints a line, pass that one
    line on to the author after the text. A rewrite that is not logged
    teaches nothing.

## Hard Rules — Preservation

These are correctness rules and outrank every voice rule. A rewrite that
reads exactly like the author and breaks one of these is a failure.

- **Numbers survive exactly.** Value, precision, unit, sign, uncertainty.
  `0.00898` does not become "about 0.009". A number the input lacks is not
  invented; write `[NEEDS: value]` and say so after the text.
- **Modality is never strengthened.** Follow the active profile's claim ladder
  (default weakest to strongest: *suggests < is consistent with < indicates <
  shows < demonstrates < proves*; *find / observe / see* are reporting, not
  claims; negations and "we cannot rule out" sit below everything). A claim may
  stay where it is or move down; "suggests" may not become "demonstrates", "we
  cannot rule out X" may not become "we show X". Any section exception (such as
  abstract vs. results) applies only when explicitly attested in the active
  profile. Weakening elsewhere is allowed only if the user asked.
- **Flourish is not information.** An evaluation with no checkable content —
  "a substantial leap forward", "proved pivotal", "remarkable" — is style and
  may be dropped. A comparison with a referent — "outperforms the CNN
  baseline", "important for this performance" — is a claim and survives.
- **No reference is invented.** Never introduce a `\ref`, `\cite`, equation
  number, figure, or table that the input does not have just to satisfy a
  slot pattern.
- **The citation set never grows or moves.** `keys_out ⊆ keys_in`, and
  every `\cite` key in the output is attached to the claim it was attached
  to in the input; a key drops out only under a reported hard-limit cut.
  This is a set comparison, needs no lookup, and is the only citation check
  co-writer performs itself. Whether the paper exists, whether the `.bib`
  entry is genuine, whether the paper supports the sentence — that is
  cite-check's, below.
- **Markup and code pass through untouched.** `\cite`, `\ref`, `\label`,
  `\eqref`, math (inline and display), `\begin{figure}` … `\end{figure}`
  bodies, macros; in Markdown, MyST and notebooks, code blocks and cells,
  inline code, links, roles such as {func}`x`, directives and front matter;
  every heading a funder or institution requires. Rewrite the prose around
  them. The output is in the input's format.
- **Specimen content does not leak.** Check the profile's quarantine list; if
  any phrase of eight or more words from a specimen appears in the output and
  was not in the input, remove it.
- **Hard limits are met by the trim** ([references/trim.md](references/trim.md)),
  never by writing shorter or by compressing a claim away. What leaves under a
  ruled cut is listed after the text.
- **The author's drafting markers are instructions, not text.** In an
  author's draft, square-bracketed notes ("[Note: the readers will be
  astronomers …]", "[write a sentence about …]") are carried out and never
  appear in the output; "CITE" (and "CITE" inside a parenthesis or after a
  word) marks a claim that needs a citation, which is trigger 2 below, never
  filled by hand. Report any note that could not be carried out after the
  text. (The author's convention, attested 2026-09-29 and 2026-10-01, ruled
  for every genre 2026-12-01.)

## Citations — cite-check does the verifying

co-writer has no citation logic beyond the set comparison above. Existence,
provenance and claim support are computed by the **cite-check** skill
(`harness/cite-check/`, a sibling of this one), and every improvement made
there applies here with no change to this file. Before the first citation
action in a session read its contract,
`<skills>/cite-check/references/integration.md`: it says how to reach the
tools (listed by the harness as `mcp__cite-check__*` — in Claude Code
perhaps by name only, deferred tools to load first, not absent — or run its
`mcp/setup_mcp.sh` once and use the identical CLI for the session, `ping`
once for the ADS token) and it wins wherever this section differs.

Three triggers:

1. **A rewrite changed a sentence carrying a citation.** `extract_cites` on
   the rewritten file, cite-check's support check on every instance whose
   claim changed, then `audit(tex_path, require_support=true)`. Two rules
   must both hold: co-writer's, that the sentence is no stronger than the
   input's; cite-check's, that the paper supports the sentence as written.
2. **The user asks for a citation, or the input carries a gap** — `[cite]`,
   `\cite{?}`, "(REF)", "CITE". cite-check's Workflow A: `search_citation` → a `high`
   candidate, ask about a `medium`, never a `low` → `bib_add` → write
   `\cite{<key>}` → support check. `no-official-bibtex` → leave it uncited and
   say so. This is the only way a key enters the output that was not in the
   input.
3. **A draft the user calls finished.** `audit` returns `ok: true`; relay its
   failures and warnings verbatim and do not lower `require_support`.

Inline mode — no file, no `.bib` — gets the set comparison only, and one
sentence saying the support check runs when the paragraph is in its file.
Never: write or complete a `.bib` entry; cite a key, DOI, arXiv id or
bibcode from memory; record a support verdict yourself; re-implement a
cite-check check with your own reasoning; edit anything under
`cite-check/mcp/`.

## Modes by Input

| Input | What changes |
|---|---|
| A sentence or paragraph pasted inline | Rewrite in place; return the paragraph. Genre from what the author said, else ask. |
| A notebook, py:percent script or Markdown page | Rewrite markdown cells and prose only; code cells, outputs and front matter are never touched. |
| A section (`\section` to `\section`) | Keep the paragraph count and order unless a `HARD` rule in the profile forbids it. Keep every heading. |
| A whole draft | Section by section, re-reading the profile's register rules between sections. Keep the document's structure; do not add or remove sections. |
| A word or page limit | The trim (`references/trim.md`): measure, propose in two classes, the author rules, cut, measure again. |
| "de-AI this" | Compose from the content list with the input closed. Respect both the profile's Never list and its "Words that stay" list so the author's own vocabulary is never scrubbed as an AI-ism. |
| Any file-backed input with citations | After the rewrite, the cite-check pass in "Citations"; a section or draft is not done until `audit` is `ok`. |

## Anti-Patterns

What a model reaching for "good academic prose" will do, and must not:

- **Stack signatures.** Overusing any construction from the profile turns a
  voice into parody; keep signature constructions restrained (at most once or
  twice per paragraph).
- **Scrub the author's words as AI-isms.** Check the profile's "Words that
  stay" list before cutting any word a generic de-AI pass would flag.
- **Carry one genre's voice into another.** A paper's "We" and its ban on
  contractions, a blog's first person, a tutorial's imperatives belong to
  their overlays; only the core travels.
- **Violate the profile's punctuation or paragraph cadence.** Respect any dash
  budget, list preference, paragraph-length preference, or caveat placement
  attested in the profile.
- **Strengthen a claim** to make the paragraph land. See Preservation.
- **Import a framing from the specimens.** Topic nouns in specimens are
  content, not voice.
- **Conjure a figure, table, or summary sentence** the input did not have.
- **Verify a citation by reasoning.** "This DOI looks right", "I recall that
  paper shows this" — not a check. cite-check's tools are the check.
- **Revise against the list.** When a stretch misses, re-read the specimen
  and write it again. Patching sentence by sentence against the Never list
  yields prose that satisfies every rule and still reads as a model.
- **Certify the voice.** "This sounds like you" is not a finding. Only the
  author says that; the writer records what it is least sure of.
- **Write a preamble or postamble.** Text only.

## Self-Check Before Finishing

1. `check_fixed.py INPUT OUTPUT` prints "fixed items identical", or only WARN
   lines after a ruled cut. ☐
2. No claim is stronger than it was (honoring only exceptions explicitly
   attested in the active profile). ☐
3. Each `\cite` key is attached to the claim it was attached to (the script
   checks the set; you check the attachment). ☐
4. File-backed and a citing sentence changed → cite-check's support pass run;
   a section or draft is called done only with `audit` ok. ☐
5. No phrase of eight-plus words from a specimen that was not in the input. ☐
6. `check_mannered.py OUTPUT` read: every hit looked at, tallies within the
   profile's limits. A hit is a place to look, not a fault. ☐
7. Nothing from the active profile's Never list. ☐
8. No profile signature stacked more than twice in a paragraph. ☐
9. Spelling matches the profile (or surrounding document). ☐
10. The cold read has run where the mode requires it, and each surviving item
    was answered by rewriting from the specimen (if present). ☐

## Maintenance

The profile improves from use through the loop in
[references/maintenance.md](references/maintenance.md). Nothing runs on its
own: when the author says "co-writer update", `bash <skill>/scripts/update.sh`
harvests the logs, each document's git history and the Claude Code, Codex
and Antigravity transcripts, file by file and in each file's format, into
pairs of what an agent delivered and what the author kept, tagged with the
file's genre. It writes one packet per genre with new edits, and an agent
digests each into a proposal ([references/digest.md](references/digest.md)),
scoping every candidate to the genre's overlay or, when the evidence spans
genres or the author said it generally, to the core. The profile changes
only when the author rules on a proposal ("co-writer review"): adopt, test,
hold or reject, one candidate at a time, in the layer the candidate names.
Nothing there is read at write time.

## Interaction With Other Skills

co-writer reads its own `references/`, the rendered profile of the genre
(from `~/.co-writer/profile/core/` and `genres/<genre>/`), and for citation
work cite-check's
`references/integration.md`; it does not load or defer to any other skill's
writing guidance.

- **cite-check** is the citation engine. co-writer keeps only the set
  comparison; existence, BibTeX and claim support are cite-check's, called as
  in "Citations". Improvements to cite-check reach co-writer with no change
  here.
- **co-scientist** produces the science and assembles the report; co-writer
  is run afterwards, section by section, over the prose. co-scientist's
  manifest says which claims are verified; co-writer preserves claims, it
  does not vet them.
- **plot-style** makes the figure; co-writer writes its caption in the
  author's voice (every genre has a caption slot).
- **code-style** and **jupytext** own a tutorial's code and cell layout;
  co-writer writes only its prose cells and leaves code as it is.

## Files — and when each is read

```
harness/co-writer/                    # public skill engine (no personal data)
├── SKILL.md                         # read whole when the skill is invoked
├── references/
│   ├── genres.md                    # routing, layering, adding a genre — when routing is unclear
│   ├── genres.json                  # engine data: each genre's slots, registers, routing signals
│   ├── templates/                   # starter layers copied by `cowriter.py init`
│   │   ├── core.md                  # v0.0.0 core voice profile
│   │   ├── genres/<genre>.md        # v0.0.0 overlay per genre (+ generic.md for new genres)
│   │   ├── counterexamples.md       # blank counterexamples template
│   │   └── lexicon.json             # empty personal lexicon overrides
│   ├── session-log.md               # every rewrite, at the end — the form of the log entry
│   ├── cold-read.md                 # section and draft mode — who reads, what it gets, the brief
│   ├── trim.md                      # only with a page or word limit — protocol and proposer's brief
│   ├── maintenance.md               # never at write time — init, log, update, review, eval, new genre
│   ├── digest.md                    # never at write time — the brief for the agent that digests a packet
│   ├── extraction.md                # never at write time — the deep-read prompt, per genre
│   └── interview.md                 # never at write time — generic interview template
├── scripts/
│   ├── check_fixed.py               # INPUT vs OUTPUT: cites, refs, math, numbers, links, code — the preservation gate
│   ├── check_mannered.py            # stock phrases + core/genre Never/allow lexicon — calibration, not a verdict
│   ├── extract_prose.py             # .tex → readable prose; --counts gives words per section for the trim
│   ├── cowriter.py                  # store & profile CLI: init, profile, route, log, session, harvest, status, packet, file, migrate, migrate-profile
│   └── update.sh                    # "co-writer update": harvest; one packet per genre → digest agent → proposals
└── eval/
    ├── README.md                    # the per-version protocol
    └── 01-abstract.tex … 06-caption.tex   # fixed paper inputs, one per slot

harness/cite-check/references/integration.md   # before any citation action — the contract this skill follows

~/.co-writer/                        # local store, outside every repo ($CO_WRITER_HOME)
├── profile/                         # personal profile ($CO_WRITER_PROFILE_DIR, or symlink to a private repo)
│   ├── core/                        # what holds in every genre
│   │   ├── voice-profile.md         # rendered into every genre's profile
│   │   ├── counterexamples.md
│   │   └── lexicon.json
│   └── genres/<genre>/              # one overlay per genre
│       ├── voice-profile.md         # overrides, baseline, moves, registers, specimens
│       ├── counterexamples.md
│       ├── lexicon.json
│       ├── genre.json               # optional: a new genre, or extra slots/registers/signals
│       ├── extraction-report.md     # optional corpus evidence from extraction.md
│       └── interview.md             # optional interview answers
├── rendered/<genre>.md              # core + overlay, regenerated by `profile --render`; read at write time
├── documents.json                   # document id → root, and each file's genre and register
├── documents/<doc>/log/             # one file per rewrite + one session note, via cowriter.py only
├── documents/<doc>/snapshots/       # each file at each harvest
├── pairs.jsonl, pairs.md            # draft → delivered → accepted, tagged with genre and file
├── packets/<stamp>-<genre>/         # what one genre's digest reads
└── proposals/<stamp>-<genre>.md     # what a digest proposes; ruled in "co-writer review"
```
