# Voice profile — paper (starter)

**Version:** 0.0.0 · **Layer:** genre `paper` · **Status:** starter (unpersonalized) · **Built:** initialized by `cowriter.py init --genre paper`
Genre covered: Journal and conference papers. Registers: `journal`, `workshop`. Slots: `abstract`, `intro-opener`, `gap`, `methods`, `definition`, `equation`, `results`, `interpretation`, `limitation`, `close`, `caption`, `appendix`, `mixed`.

This overlay adds to the core (`core/voice-profile.md`) what belongs to this
genre alone. It is read after the core, in the file `cowriter.py profile
--genre paper --render` writes. It may override a core rule **only** in the
"Overrides core" section, one entry per rule, each naming the core rule it
replaces. Grades and tags as in the core. **Authority:** the specimens in §6
outrank the rules of this overlay and of the core; where a rule and a
specimen disagree, imitate the specimen. Size cap on this file: 300 lines.

---

## Overrides core

*(none — every core rule applies in full)*

---

## 1. Genre baseline — do not fight these

- Funnel introduction; a gap stated as the limits of prior work, then the contribution; methods narrated, results narrated from their figures; a closing summary. The profile's job is what the author adds to this register, never to remove it. `starter`
- Equations are introduced in running prose and every symbol is named after them. `STRONG · starter`
- Figures and tables are referenced from the text before they appear; captions say what is plotted and what to take from it. `STRONG · starter`
- Citations attach to the claim they support; prior work is credited before it is criticised. `STRONG · starter`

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

- **0.0.0** — starter overlay for `paper` created from `co-writer` templates.
