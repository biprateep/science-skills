## Summary

- What changed and why:

## Sources & Acknowledgments

- [ ] All published literature, open-source repositories, standards, APIs, and assets leveraged in this change are cited under the relevant skill in `README.md` (`## Acknowledgments and Sources`) and credited in the skill's `SKILL.md` / `references/` (or N/A — no external sources introduced).
- [ ] All academic citations (DOIs, arXiv IDs, titles, authors, years) have been verified rather than written from memory.
- [ ] Upstream copyright/license notices are preserved for any ported or adapted code, and no code was copied from incompatible licenses.

## Verification

- [ ] `python -m evaluation validate --require-coverage`
- [ ] `python -m pytest --import-mode=importlib evaluation/tests evals/tests skills/*/evals/tests -q`
- [ ] Relevant skill/installer unit tests run and passing
