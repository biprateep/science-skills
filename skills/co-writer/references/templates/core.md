# Voice profile — core (starter)

**Version:** 0.0.0 · **Layer:** core · **Status:** starter (unpersonalized) · **Built:** initialized by `cowriter.py init`

The core holds what is the author's in **every** genre: identity, claim
ladder, spelling and mechanics, the words they never use and the words that
are theirs. What belongs to one genre (section moves, registers, specimens,
genre-specific bans such as "no contractions" in papers) lives in that
genre's overlay, `genres/<genre>/voice-profile.md`. At write time the two are
rendered into one file (`cowriter.py profile --genre G --render`), core
first. **Precedence:** a genre overlay overrides a core rule only through an
entry in its "Overrides core" section; everything else in the core applies
in full.

Every rule carries a grade and a tag. **Grades:** `HARD` (never violate),
`STRONG` (roughly four times in five; breaking it occasionally is fine),
`LIGHT` (nice when it fits; context decides — also the default when
unlabelled). **Tags:** `measured` (from the author's documents, with a code
into an `extraction-report.md`), `attested` (from the author's interview or
explicit notes, with the date), `starter` (universal baseline until
overridden by the author). A rule enters the core only when the author states
it generally or when the evidence for it spans two or more genres.
Size cap on this file: 250 lines. When it grows past that, compress — do not
append.

---

## Core identity

*(Starter — no author-specific voice captured yet. Write clear, direct,
restrained prose without generic LLM flourish, and let the author's edits
build this profile through `"co-writer update"` and `"co-writer review"`.)*

---

## Quick reference card

### Always
- Preserve every number, unit, sign, uncertainty, citation, reference, link, code span and math expression verbatim. `HARD · starter`
- State claims directly with concrete referents instead of empty flourish. `HARD · starter`

### Never
- Sentence-initial empty emphasis or boilerplate ("It is worth noting", "It should be noted", "In summary,"). `HARD · starter`
- Generic hype or field-impact claims ("revolutionize", "change how science is done", "paradigm shift", "game-changing"). `HARD · starter`
- Rhetorical reveal constructions ("It is not X, it is Y"). `HARD · starter`

### Words that stay (do not scrub in a de-AI pass)
*(empty — populated from the author's documents and accepted edits)*

---

## 1. Claim ladder

Weakest to strongest (`starter` default; customize via interview or review):

`suggests < is consistent with < indicates < shows < demonstrates < proves`

- *find / observe / see* are reporting verbs, not claims.
- Negations and "we cannot rule out" sit below everything.
- A rewrite may hold a claim at its input level or weaken it only if requested; never strengthen it.

---

## 2. Spelling, mechanics, and punctuation

- Follow the spelling convention of the surrounding document (defaulting to American English if unspecified). `LIGHT · starter`
- Avoid stacking em-dashes, rhetorical questions, or stock AI transitions. `STRONG · starter`

---

## 3. Sentences and vocabulary

*(empty — grows from digests whose evidence spans genres)*

---

## 4. Rejected candidates

*(Core candidates the author declined in `"co-writer review"`, with the reason, so future digests do not re-propose them.)*

---

## Changelog

- **0.0.0** — starter core created from `co-writer` templates.
