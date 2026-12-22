# Voice profile — grant (starter)

**Version:** 0.0.0 · **Layer:** genre `grant` · **Status:** starter (unpersonalized) · **Built:** initialized by `cowriter.py init --genre grant`
Genre covered: Research grants and proposals. Registers: `nsf`, `nasa`, `doe`, `foundation`, `fellowship`, `internal`. Slots: `summary`, `aims`, `significance`, `background`, `gap`, `approach`, `preliminary`, `timeline`, `management`, `broader-impacts`, `risks`, `data-management`, `budget-justification`, `caption`, `mixed`.

This overlay adds to the core (`core/voice-profile.md`) what belongs to this
genre alone. It is read after the core, in the file `cowriter.py profile
--genre grant --render` writes. It may override a core rule **only** in the
"Overrides core" section, one entry per rule, each naming the core rule it
replaces. Grades and tags as in the core. **Authority:** the specimens in §6
outrank the rules of this overlay and of the core; where a rule and a
specimen disagree, imitate the specimen. Size cap on this file: 300 lines.

---

## Overrides core

*(none — every core rule applies in full)*

---

## 1. Genre baseline — do not fight these

- Follows the funder's required structure and headings exactly; a heading the solicitation requires is never renamed, merged or dropped. `HARD · starter`
- Each aim or objective is stated as what will be done and what it will deliver, followed by how success is measured. `STRONG · starter`
- Significance is argued from the gap and the stakes for the field, with the evidence (preliminary results, prior work) cited where it is claimed. `STRONG · starter`
- Risks are named with their mitigation in the same paragraph. `STRONG · starter`
- Page and character limits are met by the trim (`references/trim.md`), never by compressing a commitment away. `HARD · starter`
- Registers are funders: **nsf**, **nasa**, **doe**, **foundation**, **fellowship**, **internal**; each has its own required sections (record them in the register table below as the author writes them).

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

- **0.0.0** — starter overlay for `grant` created from `co-writer` templates.
