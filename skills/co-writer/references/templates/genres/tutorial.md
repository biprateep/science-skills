# Voice profile — tutorial (starter)

**Version:** 0.0.0 · **Layer:** genre `tutorial` · **Status:** starter (unpersonalized) · **Built:** initialized by `cowriter.py init --genre tutorial`
Genre covered: Tutorials, notebooks and software documentation. Registers: `notebook`, `guide`, `reference`. Slots: `motivation`, `prerequisites`, `step`, `output`, `concept`, `aside`, `troubleshooting`, `next-steps`, `caption`, `mixed`.

This overlay adds to the core (`core/voice-profile.md`) what belongs to this
genre alone. It is read after the core, in the file `cowriter.py profile
--genre tutorial --render` writes. It may override a core rule **only** in the
"Overrides core" section, one entry per rule, each naming the core rule it
replaces. Grades and tags as in the core. **Authority:** the specimens in §6
outrank the rules of this overlay and of the core; where a rule and a
specimen disagree, imitate the specimen. Size cap on this file: 300 lines.

---

## Overrides core

*(none — every core rule applies in full)*

---

## 1. Genre baseline — do not fight these

- The reader is following along and running the code: say what a step does and why before the code, and what to look at in its output after it. `STRONG · starter`
- Code, commands, API names, parameter values and printed outputs pass through untouched; prose never paraphrases a code span. `HARD · starter`
- Second person ("you") and imperatives ("Install", "Run") are normal here; so are numbered steps and short lists where the reader acts on each item. `LIGHT · starter`
- One idea per cell or paragraph; the explanation sits next to the code it explains. `STRONG · starter`
- Registers: **notebook** (a narrated, runnable walk-through), **guide** (task-oriented pages), **reference** (concise, complete, scannable).

---

## 2. Section moves

*(empty — one entry per slot as evidence arrives)*

---

## 3. Paragraphs, sentences and vocabulary in this genre

*(empty)*

---

## 4. Registers

*(empty — a row per register once the author's documents show a difference)*

---

## 5. Content to quarantine

*(Topic nouns and framings from the specimens below, so specimen subject matter never leaks into unrelated documents.)*

---

## 6. Specimens by slot

*(empty — verbatim paragraphs the author wrote or accepted, indexed by slot. Sentences the author rejected go in [counterexamples.md](counterexamples.md).)*

---

## 7. Rejected

*(Candidates for this genre the author declined, with the reason, so future digests do not re-propose them.)*

---

## Changelog

- **0.0.0** — starter overlay for `tutorial` created from `co-writer` templates.
