# Voice profile — application (starter)

**Version:** 0.0.0 · **Layer:** genre `application` · **Status:** starter (unpersonalized) · **Built:** initialized by `cowriter.py init --genre application`
Genre covered: Academic job applications (cover letters, research, teaching and diversity statements). Registers: `cover-letter`, `research-statement`, `teaching-statement`, `diversity-statement`, `other`. Slots: `opening`, `summary`, `past-research`, `current-research`, `future-research`, `fit`, `teaching-philosophy`, `teaching-experience`, `mentoring`, `service`, `close`, `caption`, `mixed`.

This overlay adds to the core (`core/voice-profile.md`) what belongs to this
genre alone. It is read after the core, in the file `cowriter.py profile
--genre application --render` writes. It may override a core rule **only** in the
"Overrides core" section, one entry per rule, each naming the core rule it
replaces. Grades and tags as in the core. **Authority:** the specimens in §6
outrank the rules of this overlay and of the core; where a rule and a
specimen disagree, imitate the specimen. Size cap on this file: 300 lines.

---

## Overrides core

*(none — every core rule applies in full)*

---

## 1. Genre baseline — do not fight these

- First person singular is the norm here: the applicant is the subject of most sentences. `starter`
- Each statement follows the institution's requested structure and length; a requested heading or prompt is answered, never renamed or dropped. `HARD · starter`
- Accomplishments are stated with their concrete evidence (papers, numbers, students, courses) exactly as in the input; nothing is inflated, and no accomplishment is invented. `HARD · starter`
- The research statement moves from past work to the agenda ahead, ending on what the applicant will build at the institution. `STRONG · starter`
- A cover letter names the position and the fit with the department in its opening paragraph. `STRONG · starter`
- Registers are statement types: **cover-letter**, **research-statement**, **teaching-statement**, **diversity-statement**, **other**.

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

- **0.0.0** — starter overlay for `application` created from `co-writer` templates.
