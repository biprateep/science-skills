# Genres — routing and layering

Read when routing a request is not obvious, when adding a genre, or when
deciding whether a rule belongs to the core or to one genre. Not needed for
an ordinary rewrite once `route` has answered.

## The genres

| genre | covers | registers | typical files |
|---|---|---|---|
| `paper` | journal and conference papers | journal, workshop | `.tex` |
| `tutorial` | tutorials, notebooks, software docs, READMEs | notebook, guide, reference | `.ipynb`, py:percent `.py`, `.md` / MyST, `.rst` |
| `blog` | blog posts and essays | technical, personal | `.md`, `.qmd`, `.mdx` |
| `grant` | research grants and proposals | nsf, nasa, doe, foundation, fellowship, internal | `.tex`, `.md` |
| `book` | books and chapters | textbook, popular | `.tex`, `.md`, Quarto |
| `application` | academic job applications | cover-letter, research-statement, teaching-statement, diversity-statement, other | `.tex`, `.md` |

Each genre's slots, registers and routing signals are engine data in
[genres.json](genres.json). A profile adds a genre, or extends one (more
slots, a register, a signal), with `<profile>/genres/<genre>/genre.json` in
the same shape; lists are appended, other fields replaced.

## Routing

The genre of a request is decided once per file and remembered:

1. **The author said so** ("rewrite this grant aim"): that is the genre.
   Record it with `cowriter.py route --file F --set grant[/nsf]`.
2. **The file is on record** in `~/.co-writer/documents.json`:
   `cowriter.py route --file F` answers `confidence: high (registry)`.
3. **Signals.** Otherwise `route` scores every genre on the file's suffix,
   its path inside its repository (`docs/`, `_posts/`, `proposals/`,
   `chapters/`, `jobs/` …) and its text (`\documentclass{aastex7}`,
   `# %% [markdown]`, "Broader Impacts", "Dear Search Committee" …) and
   prints the winner, the signals that fired and the scores.
   - `high` (clear lead): use it; the file is recorded on its first log.
   - `medium` or `low`: **ask the author once**, naming the top two
     ("Is DSI-RSE.tex part of the grant, or a paper?"), then `--set` the
     answer. Never guess silently on a weak score: a wrong genre teaches
     the wrong overlay.
   - The author writes every Python script in py:percent, so `# %%
     [markdown]` alone is weak evidence of a tutorial, and a notebook or
     script with under 150 words of prose is never routed above `low`.
     Notes, slides, referee reports and agent workflow files belong to no
     genre: say so and ask rather than force one (tested 2026-12-01 on
     a 1,370-file export of the author's laptop).
4. **Inline text with no file**: decide from what the author said and the
   text itself; ask if it could be two genres; log with `--doc D --genre G`.

A document (one repository) may hold files of several genres — a paper's
repository with a tutorial notebook, a package whose README is a tutorial
and whose `paper/` is a paper. The genre is per file.

## Layering

```
rendered/<genre>.md  =  Part I: core/voice-profile.md
                     +  Part II: genres/<genre>/voice-profile.md
```

- **Core** — what holds in every genre: identity, claim ladder, spelling
  and mechanics, the Never words, the words that stay. Small (250-line cap).
- **Overlay** — what holds in this genre: its baseline, section moves,
  registers, sentence habits, specimens, quarantine, rejected candidates.
  Specimens live only in overlays.
- **Overrides core** — the only way an overlay departs from the core: one
  entry per core rule, naming it ("Contractions are fine here, replacing
  the core's ban"). Where Part II overrides, Part II wins; everywhere else
  both apply.
- Counterexamples and lexicons layer the same way: `check_mannered.py
  --genre G` reads the core's lexicon, then the genre's (whose `allow` list
  can release a core ban for that genre).

### Core or genre?

A rule goes to the **core** only when the author states it generally, or
when the same rule has been adopted in two or more genres (then it moves up
and leaves the overlays). One genre's edits never put a rule in the core,
and never take one out: the most they produce is an override in their own
overlay. When unsure, the genre.

## Versions

Each layer has its own Version line and changelog. A log entry records the
genre's version as `profile_version` and the core's as `core_version`;
`cowriter.py status` reports the mean edit distance per genre and version.
