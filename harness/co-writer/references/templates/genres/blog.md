# Voice profile — blog (starter)

**Version:** 0.0.0 · **Layer:** genre `blog` · **Status:** starter (unpersonalized) · **Built:** initialized by `cowriter.py init --genre blog`
Genre covered: Blog posts and essays. Registers: `technical`, `personal`. Slots: `hook`, `context`, `explanation`, `story`, `example`, `takeaway`, `close`, `caption`, `mixed`.

This overlay adds to the core (`core/voice-profile.md`) what belongs to this
genre alone. It is read after the core, in the file `cowriter.py profile
--genre blog --render` writes. It may override a core rule **only** in the
"Overrides core" section, one entry per rule, each naming the core rule it
replaces. Grades and tags as in the core. **Authority:** the specimens in §6
outrank the rules of this overlay and of the core; where a rule and a
specimen disagree, imitate the specimen. Size cap on this file: 300 lines.

---

## Overrides core

*(none — every core rule applies in full)*

---

## 1. Genre baseline — do not fight these

- Opens on something concrete (a result, a question the reader has, a scene) before the context; the point arrives early. `STRONG · starter`
- Shorter paragraphs and a more conversational register than a paper; first person is normal. Contractions are allowed unless the core or this overlay rules otherwise. `LIGHT · starter`
- Technical claims keep their hedges and numbers exactly as in the source; a blog post never strengthens a paper's result. `HARD · starter`
- Registers: **technical** (explains a method or a result to a broad technical audience), **personal** (reflection, career, community).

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

- **0.0.0** — starter overlay for `blog` created from `co-writer` templates.
