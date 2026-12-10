# ---
# jupyter:
#   jupytext:
#     formats: py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
# ---

# %%
"""Validate Draft 2020-12 output JSON Schemas and cross-field invariants."""

import copy
import importlib
import json
import pathlib
import tempfile
from typing import Any
import unittest
import unittest.mock

import jsonschema
import pypdf
import pypdf.generic
import test_evidence

SERVER = test_evidence.SERVER
SCHEMA_DIR = (
    pathlib.Path(__file__).resolve().parents[1] / "references" / "schemas"
)
SCHEMA_FILES = (
    "audit.schema.json",
    "corrections.schema.json",
    "ledger.schema.json",
    "extract_cites.schema.json",
)


def _load_validator(name: str) -> jsonschema.Draft202012Validator:
    """Load a Draft 2020-12 JSON Schema and verify it against the metaschema."""
    path = SCHEMA_DIR / name
    schema = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def _build_pdf_with_uri(
    dest: pathlib.Path, lines: list[str], uri: str
) -> None:
    """Create a minimal single-page PDF with text and a clickable /URI link."""
    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font_ref = writer._add_object(
        pypdf.generic.DictionaryObject(
            {
                pypdf.generic.NameObject("/Type"): pypdf.generic.NameObject(
                    "/Font"
                ),
                pypdf.generic.NameObject("/Subtype"): pypdf.generic.NameObject(
                    "/Type1"
                ),
                pypdf.generic.NameObject(
                    "/BaseFont"
                ): pypdf.generic.NameObject("/Helvetica"),
            }
        )
    )
    page[pypdf.generic.NameObject("/Resources")] = (
        pypdf.generic.DictionaryObject(
            {
                pypdf.generic.NameObject("/Font"): (
                    pypdf.generic.DictionaryObject(
                        {pypdf.generic.NameObject("/F1"): font_ref}
                    )
                )
            }
        )
    )
    commands = ["BT", "/F1 12 Tf"]
    y = 740
    for line in lines:
        escaped = (
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        )
        commands.append(f"1 0 0 1 50 {y} Tm ({escaped}) Tj")
        y -= 18
    commands.append("ET")
    stream = pypdf.generic.DecodedStreamObject()
    stream.set_data("\n".join(commands).encode("latin-1"))
    page[pypdf.generic.NameObject("/Contents")] = writer._add_object(stream)
    annot = pypdf.generic.DictionaryObject(
        {
            pypdf.generic.NameObject("/Type"): pypdf.generic.NameObject(
                "/Annot"
            ),
            pypdf.generic.NameObject("/Subtype"): pypdf.generic.NameObject(
                "/Link"
            ),
            pypdf.generic.NameObject("/Rect"): pypdf.generic.ArrayObject(
                [
                    pypdf.generic.NumberObject(50),
                    pypdf.generic.NumberObject(y + 12),
                    pypdf.generic.NumberObject(400),
                    pypdf.generic.NumberObject(y + 28),
                ]
            ),
            pypdf.generic.NameObject("/A"): pypdf.generic.DictionaryObject(
                {
                    pypdf.generic.NameObject("/S"): pypdf.generic.NameObject(
                        "/URI"
                    ),
                    pypdf.generic.NameObject("/URI"): (
                        pypdf.generic.TextStringObject(uri)
                    ),
                }
            ),
        }
    )
    page[pypdf.generic.NameObject("/Annots")] = pypdf.generic.ArrayObject(
        [writer._add_object(annot)]
    )
    with open(dest, "wb") as handle:
        writer.write(handle)


# %%
class OutputSchemasTest(unittest.TestCase):
    """Exercise all 4 Draft 2020-12 output schemas with real & invalid data."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.tex = self.root / "main.tex"
        self.bib = self.root / "refs.bib"
        self.tex.write_text(
            r"The measurement rises \cite{a}.", encoding="utf-8"
        )
        self.source = self.root / "source.txt"
        self.source.write_text(
            "The measurement rises by ten percent in every controlled trial. "
            "No adverse drift was observed across repeated baselines.",
            encoding="utf-8",
        )
        self.record = {"doi": "10.1234/example", "title": "Example"}
        self.metadata: dict[str, Any] = {
            "id": "doi:10.1234/example",
            "basis": "fulltext",
            "path": str(self.source),
            "intake": test_evidence.source_intake(self.source),
            "source": "local:source.txt",
        }
        self.verification: list[dict[str, Any]] = [
            {
                "key": "a",
                "status": "VERIFIED",
                "id": self.metadata["id"],
                "ids": {"doi": "10.1234/example"},
            }
        ]
        for name, options in (
            ("_full_record", {"side_effect": lambda *_: self.record}),
            ("_with_pin", {"side_effect": lambda record, *_: record}),
            ("_load_text_meta", {"side_effect": lambda *_: self.metadata}),
            ("verify_bib", {"side_effect": self._verify}),
        ):
            patch = unittest.mock.patch.object(SERVER, name, **options)
            patch.start()
            self.addCleanup(patch.stop)
        raw_bib = "@article{a,title={Example},doi={10.1234/example}}"
        self.bib.write_text(
            test_evidence.official_bib_fixture(raw_bib, self.record, self.bib),
            encoding="utf-8",
        )
        self.audit_validator = _load_validator("audit.schema.json")
        self.corrections_validator = _load_validator("corrections.schema.json")
        self.ledger_validator = _load_validator("ledger.schema.json")
        self.extract_validator = _load_validator("extract_cites.schema.json")

    def _verify(self, *args: object, **kwargs: object) -> dict[str, Any]:
        del args, kwargs
        return {"entries": [dict(item) for item in self.verification]}

    def _assert_invalid(
        self,
        validator: jsonschema.Draft202012Validator,
        payload: dict[str, Any],
        label: str,
    ) -> None:
        with self.assertRaises(
            jsonschema.ValidationError, msg=f"Expected rejection for: {label}"
        ):
            validator.validate(payload)

    def test_all_schemas_are_valid_draft_2020_12(self) -> None:
        for filename in SCHEMA_FILES:
            with self.subTest(schema=filename):
                path = SCHEMA_DIR / filename
                self.assertTrue(path.is_file(), f"Missing schema: {path}")
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(
                    raw["$schema"],
                    "https://json-schema.org/draft/2020-12/schema",
                )
                jsonschema.Draft202012Validator.check_schema(raw)

    def test_quality_and_config_integration_glue(self) -> None:
        config_mod = importlib.import_module("cite_check_engine.config")
        pdf_cleaning = importlib.import_module("cite_check_engine.pdf_cleaning")
        quality_mod = importlib.import_module("cite_check_engine.quality")
        meta = dict(
            self.metadata,
            normalization=sorted(pdf_cleaning.ALL_NORMALIZATION_PASSES),
        )
        inspected = quality_mod.current(
            meta, self.source.read_text(encoding="utf-8")
        )
        self.assertEqual(
            set(inspected["normalization"]),
            pdf_cleaning.ALL_NORMALIZATION_PASSES,
        )
        for host in (
            "pmc.ncbi.nlm.nih.gov",
            "pmc-oa-opendata.s3.amazonaws.com",
            "content.openalex.org",
            "api.unpaywall.org",
            "storage.googleapis.com",
        ):
            self.assertIn(host, config_mod._HOST_INTERVAL)
            self.assertGreater(config_mod._HOST_INTERVAL[host], 0.0)

    def test_extract_cites_schema_validates_real_outputs_and_rejects_bad(
        self,
    ) -> None:
        tex_out = SERVER.extract_cites(str(self.tex))
        self.extract_validator.validate(tex_out)
        self.assertTrue(tex_out["scope_complete"])
        self.assertFalse(tex_out["review_only"])

        inline_tex = self.root / "inline.tex"
        inline_tex.write_text(
            r"A result \cite{a}."
            "\n"
            r"\begin{thebibliography}{1}"
            "\n"
            r"\bibitem{a} Example Reference."
            "\n"
            r"\end{thebibliography}",
            encoding="utf-8",
        )
        inline_out = SERVER.extract_cites(str(inline_tex))
        self.extract_validator.validate(inline_out)
        self.assertTrue(inline_out["review_only"])

        md = self.root / "paper.md"
        md.write_text(
            "An observation holds [@a].\n\n"
            "## References\n\n"
            "[1] Doe, J. (2024). Example Study. doi:10.1234/example\n\n"
            "## Appendix\n\n"
            "Additional derivation notes.\n",
            encoding="utf-8",
        )
        md_out = SERVER.extract_cites(str(md))
        self.extract_validator.validate(md_out)
        self.assertIsNotNone(md_out["bibliography_section"])
        self.assertEqual(len(md_out["bibliography_candidates"]), 1)

        empty_txt = self.root / "empty.txt"
        empty_txt.write_text("Plain prose without citations.", encoding="utf-8")
        empty_out = SERVER.extract_cites(str(empty_txt))
        self.extract_validator.validate(empty_out)
        self.assertEqual(empty_out["n_instances"], 0)

        pdf_path = self.root / "manuscript.pdf"
        _build_pdf_with_uri(
            pdf_path,
            [
                "Main finding is reported in [1].",
                "References",
                "[1] Doe, J. (2024). Example Study.",
            ],
            "https://doi.org/10.1234/example",
        )
        pdf_out = SERVER.extract_cites(str(pdf_path))
        self.extract_validator.validate(pdf_out)
        self.assertTrue(pdf_out["review_only"])
        self.assertFalse(pdf_out["scope_complete"])
        self.assertEqual(len(pdf_out["pdf_links"]), 1)

        err_out = SERVER.extract_cites(str(self.root / "missing.tex"))
        self.extract_validator.validate(err_out)
        self.assertIn("error", err_out)

        # Negative controls for extract_cites cross-field invariants.
        bad_pdf_review = copy.deepcopy(pdf_out)
        bad_pdf_review["review_only"] = False
        self._assert_invalid(
            self.extract_validator, bad_pdf_review, "pdf with review_only=False"
        )

        bad_pdf_scope = copy.deepcopy(pdf_out)
        bad_pdf_scope["scope_complete"] = True
        self._assert_invalid(
            self.extract_validator,
            bad_pdf_scope,
            "pdf with scope_complete=True",
        )

        bad_md_links = copy.deepcopy(md_out)
        bad_md_links["pdf_links"] = pdf_out["pdf_links"]
        self._assert_invalid(
            self.extract_validator,
            bad_md_links,
            "markdown with non-empty pdf_links",
        )

        bad_inline = copy.deepcopy(inline_out)
        bad_inline["review_only"] = False
        self._assert_invalid(
            self.extract_validator,
            bad_inline,
            "non-empty inline_bibliography with review_only=False",
        )

        bad_md_scope = copy.deepcopy(md_out)
        bad_md_scope["scope_complete"] = True
        self._assert_invalid(
            self.extract_validator,
            bad_md_scope,
            "markdown scope_complete=True with non-empty diagnostics",
        )

        bad_zero = copy.deepcopy(empty_out)
        bad_zero["cites"] = tex_out["cites"]
        self._assert_invalid(
            self.extract_validator,
            bad_zero,
            "n_instances=0 with non-empty cites",
        )

        bad_err = {"error": "missing", "complete": True}
        self._assert_invalid(
            self.extract_validator, bad_err, "error with complete=True"
        )

    def test_ledger_schema_validates_real_outputs_and_rejects_bad(
        self,
    ) -> None:
        empty_ledger = SERVER.ledger_read(str(self.root))
        self.ledger_validator.validate(empty_ledger)

        extracted = SERVER.extract_cites(str(self.tex))
        sentence = extracted["sentences"][0]
        cite = extracted["cites"][0]
        claim_text = sentence["claim"]
        split_at = claim_text.index("rises")
        reg = SERVER.register_claims(
            str(self.tex),
            sentence["sentence_id"],
            [
                {
                    "start": 0,
                    "end": split_at,
                    "citation_ids": [],
                    "kind": "uncited",
                    "reason": "Subject noun phrase introducing the claim.",
                },
                {
                    "start": split_at,
                    "end": len(claim_text),
                    "citation_ids": sentence["citation_ids"],
                    "kind": "cited",
                },
            ],
        )
        self.assertTrue(reg["ok"], reg)
        cited_atom_id = reg["atoms"][1]["atom_id"]

        # SUPPORTS with evidence_tags and triage booleans.
        res_sup = SERVER.record_support(
            str(self.root),
            "a",
            cite["claim"],
            "SUPPORTS",
            "doi:10.1234/example",
            context=cite["context"],
            tex_path=str(self.tex),
            occurrence_id=cite["occurrence_id"],
            atom_id=cited_atom_id,
            judge="schema-test-judge",
            evidence_tags=[[1, 1, 1]],
            directly_verifiable=True,
            unambiguously_attributed=True,
        )
        self.assertTrue(res_sup["recorded"], res_sup)
        sup_ledger = SERVER.ledger_read(str(self.root))
        self.ledger_validator.validate(sup_ledger)

        # PARTIAL with quotes, note, and unapproved proposed_correction.
        res_partial = SERVER.record_support(
            str(self.root),
            "a",
            cite["claim"],
            "PARTIAL",
            "doi:10.1234/example",
            context=cite["context"],
            tex_path=str(self.tex),
            occurrence_id=cite["occurrence_id"],
            atom_id=cited_atom_id,
            judge="schema-test-judge",
            quotes=["The measurement rises by ten percent in every controlled"],
            note=(
                "The paper reports a ten percent rise only in controlled "
                "trials, not unconditionally."
            ),
            proposed_correction={
                "action": "revise-claim",
                "rationale": (
                    "Scope the claim to controlled trials matching the source."
                ),
                "replacement_text": (
                    "The measurement rises by ten percent in controlled trials."
                ),
            },
        )
        self.assertTrue(res_partial["recorded"], res_partial)
        partial_ledger = SERVER.ledger_read(str(self.root))
        self.ledger_validator.validate(partial_ledger)

        # UNVERIFIABLE against abstract-only basis.
        abstract_meta = dict(self.metadata, basis="abstract")
        with unittest.mock.patch.object(
            SERVER, "_load_text_meta", return_value=abstract_meta
        ):
            res_unv = SERVER.record_support(
                str(self.root),
                "a",
                cite["claim"],
                "UNVERIFIABLE",
                "doi:10.1234/example",
                context=cite["context"],
                tex_path=str(self.tex),
                occurrence_id=cite["occurrence_id"],
                atom_id=cited_atom_id,
                judge="schema-test-judge",
                note=(
                    "Only the abstract is available; full-text methods "
                    "cannot be checked."
                ),
            )
            self.assertTrue(res_unv["recorded"], res_unv)
        unv_ledger = SERVER.ledger_read(str(self.root))
        self.ledger_validator.validate(unv_ledger)

        # Negative controls for ledger cross-field invariants.
        lid = res_sup["ledger_id"]

        bad_no_evidence = copy.deepcopy(sup_ledger)
        bad_no_evidence["ledger"]["entries"][lid]["quotes"] = []
        bad_no_evidence["ledger"]["entries"][lid].pop("evidence_tags", None)
        self._assert_invalid(
            self.ledger_validator,
            bad_no_evidence,
            "SUPPORTS with neither quotes nor evidence_tags",
        )

        bad_unfound_only = copy.deepcopy(partial_ledger)
        bad_unfound_only["ledger"]["entries"][lid]["quotes"] = [
            {"text": "not found", "found": False, "match": 0.0}
        ]
        bad_unfound_only["ledger"]["entries"][lid].pop("evidence_tags", None)
        self._assert_invalid(
            self.ledger_validator,
            bad_unfound_only,
            "PARTIAL with only unfound quotes and no evidence_tags",
        )

        bad_contradicts = copy.deepcopy(partial_ledger)
        entry = bad_contradicts["ledger"]["entries"][lid]
        entry["verdict"] = "CONTRADICTS"
        entry["quotes"] = []
        entry["evidence_tags"] = []
        self._assert_invalid(
            self.ledger_validator,
            bad_contradicts,
            "CONTRADICTS with empty quotes and empty evidence_tags",
        )

        bad_short_note = copy.deepcopy(partial_ledger)
        bad_short_note["ledger"]["entries"][lid]["note"] = "too short"
        self._assert_invalid(
            self.ledger_validator,
            bad_short_note,
            "PARTIAL with note shorter than 15 chars",
        )

        bad_unv_fulltext = copy.deepcopy(unv_ledger)
        bad_unv_fulltext["ledger"]["entries"][lid]["basis"] = "fulltext"
        bad_unv_fulltext["ledger"]["entries"][lid]["source_identity"][
            "quality"
        ]["usable_for_judgment"] = True
        self._assert_invalid(
            self.ledger_validator,
            bad_unv_fulltext,
            "UNVERIFIABLE against usable fulltext",
        )

        bad_sup_proposal = copy.deepcopy(sup_ledger)
        bad_sup_proposal["ledger"]["entries"][lid]["proposed_correction"] = (
            copy.deepcopy(
                partial_ledger["ledger"]["entries"][lid]["proposed_correction"]
            )
        )
        self._assert_invalid(
            self.ledger_validator,
            bad_sup_proposal,
            "SUPPORTS with proposed_correction",
        )

        bad_uncited = copy.deepcopy(sup_ledger)
        sid = sentence["sentence_id"]
        bad_uncited["ledger"]["decompositions"][sid]["atoms"][0]["reason"] = ""
        self._assert_invalid(
            self.ledger_validator,
            bad_uncited,
            "uncited atom with empty reason",
        )

    def test_audit_and_corrections_schemas_validate_real_and_reject_bad(
        self,
    ) -> None:
        # 1. Incomplete audits (missing file and unknown policy).
        missing_audit = SERVER.audit(str(self.root / "missing.tex"))
        self.audit_validator.validate(missing_audit)
        unknown_policy = SERVER.audit(
            str(self.tex), str(self.bib), policy="bogus"
        )
        self.audit_validator.validate(unknown_policy)

        # 2. Exploratory audit without recorded support yet.
        exploratory = SERVER.audit(
            str(self.tex),
            str(self.bib),
            policy="exploratory",
            require_support=False,
            verify=False,
        )
        self.audit_validator.validate(exploratory)
        self.assertFalse(exploratory["submission_ready"])

        # 3. Failing strict audit (missing support).
        failing_strict = SERVER.audit(str(self.tex), str(self.bib))
        self.audit_validator.validate(failing_strict)
        self.assertFalse(failing_strict["ok"])
        self.assertFalse(failing_strict["submission_ready"])

        # 4. Disputed support with evidence_tags & unapproved proposal ->
        #    correction_report with annotated=True.
        cite = SERVER.extract_cites(str(self.tex))["cites"][0]
        rec_partial = SERVER.record_support(
            str(self.root),
            "a",
            cite["claim"],
            "PARTIAL",
            "doi:10.1234/example",
            context=cite["context"],
            tex_path=str(self.tex),
            occurrence_id=cite["occurrence_id"],
            judge="schema-test-judge",
            evidence_tags=[[1, 1, 1]],
            note=(
                "The source states a ten percent rise only in controlled "
                "trials rather than generally."
            ),
            proposed_correction={
                "action": "revise-claim",
                "rationale": (
                    "Qualify the claim to reflect controlled trials only."
                ),
                "replacement_text": (
                    "The measurement rises by ten percent in controlled trials."
                ),
            },
        )
        self.assertTrue(rec_partial["recorded"], rec_partial)
        corr_disputed = SERVER.correction_report(
            str(self.tex), str(self.bib), annotated=True
        )
        self.corrections_validator.validate(corr_disputed)
        self.assertTrue(corr_disputed["report_written"])
        written_json = json.loads(
            pathlib.Path(corr_disputed["artifacts"]["json"]).read_text(
                encoding="utf-8"
            )
        )
        self.corrections_validator.validate(written_json)

        # 5. Full passing submission-ready audit + correction_report.
        rec_sup = SERVER.record_support(
            str(self.root),
            "a",
            cite["claim"],
            "SUPPORTS",
            "doi:10.1234/example",
            context=cite["context"],
            tex_path=str(self.tex),
            occurrence_id=cite["occurrence_id"],
            judge="schema-test-judge",
            evidence_tags=[[1, 1, 1]],
        )
        self.assertTrue(rec_sup["recorded"], rec_sup)
        ready_audit = SERVER.audit(str(self.tex), str(self.bib))
        self.audit_validator.validate(ready_audit)
        self.assertTrue(ready_audit["submission_ready"])
        ready_corr = SERVER.correction_report(str(self.tex), str(self.bib))
        self.corrections_validator.validate(ready_corr)
        self.assertTrue(ready_corr["submission_ready"])

        # 6. Preflight failure correction_report (symlinked .cite-check).
        bad_dir = self.root / "preflight"
        bad_dir.mkdir()
        (bad_dir / "main.tex").write_text(
            r"Claim \cite{a}.", encoding="utf-8"
        )
        (bad_dir / ".cite-check").symlink_to(self.root)
        preflight_corr = SERVER.correction_report(str(bad_dir / "main.tex"))
        self.corrections_validator.validate(preflight_corr)
        self.assertFalse(preflight_corr["report_written"])

        # Negative controls for audit.schema.json.
        bad_policy = copy.deepcopy(ready_audit)
        bad_policy["policy"] = "exploratory"
        self._assert_invalid(
            self.audit_validator,
            bad_policy,
            "submission_ready=True with policy=exploratory",
        )

        bad_failures = copy.deepcopy(ready_audit)
        bad_failures["failures"] = [
            {"type": "existence", "detail": "blocking error"}
        ]
        self._assert_invalid(
            self.audit_validator,
            bad_failures,
            "submission_ready=True with non-empty failures",
        )

        bad_cov = copy.deepcopy(ready_audit)
        bad_cov["coverage"]["support"]["complete"] = False
        self._assert_invalid(
            self.audit_validator,
            bad_cov,
            "submission_ready=True with incomplete support coverage",
        )

        bad_review = copy.deepcopy(ready_audit)
        bad_review["review_only"] = True
        self._assert_invalid(
            self.audit_validator,
            bad_review,
            "submission_ready=True with review_only=True",
        )

        bad_ok = copy.deepcopy(failing_strict)
        bad_ok["ok"] = True
        self._assert_invalid(
            self.audit_validator, bad_ok, "ok=True with non-empty failures"
        )

        bad_not_ok = copy.deepcopy(ready_audit)
        bad_not_ok["ok"] = False
        bad_not_ok["submission_ready"] = False
        self._assert_invalid(
            self.audit_validator,
            bad_not_ok,
            "ok=False with empty failures and no error",
        )

        bad_err_ok = copy.deepcopy(missing_audit)
        bad_err_ok["ok"] = True
        bad_err_ok["failures"] = []
        self._assert_invalid(
            self.audit_validator, bad_err_ok, "error present with ok=True"
        )

        # Negative controls for corrections.schema.json.
        bad_artifacts = copy.deepcopy(corr_disputed)
        bad_artifacts["artifacts"] = {"json": "/tmp/corrections.json"}
        self._assert_invalid(
            self.corrections_validator,
            bad_artifacts,
            "report_written=True missing artifacts.markdown",
        )

        bad_unwritten_arts = copy.deepcopy(preflight_corr)
        bad_unwritten_arts["artifacts"] = {"json": "/tmp/corrections.json"}
        self._assert_invalid(
            self.corrections_validator,
            bad_unwritten_arts,
            "report_written=False with non-empty artifacts",
        )

        bad_unwritten_no_err = copy.deepcopy(preflight_corr)
        bad_unwritten_no_err.pop("error")
        self._assert_invalid(
            self.corrections_validator,
            bad_unwritten_no_err,
            "report_written=False without error",
        )

        bad_corr_policy = copy.deepcopy(ready_corr)
        bad_corr_policy["policy"] = "exploratory"
        self._assert_invalid(
            self.corrections_validator,
            bad_corr_policy,
            "corrections submission_ready=True with policy=exploratory",
        )

        bad_applied = copy.deepcopy(corr_disputed)
        bad_applied["corrections"][0]["applied"] = True
        self._assert_invalid(
            self.corrections_validator,
            bad_applied,
            "correction item with applied=True",
        )

        bad_approved = copy.deepcopy(corr_disputed)
        bad_approved["corrections"][0]["proposed_correction"]["approval"] = (
            "approved"
        )
        self._assert_invalid(
            self.corrections_validator,
            bad_approved,
            "proposed_correction with approval=approved",
        )

        bad_verified = copy.deepcopy(corr_disputed)
        bad_verified["corrections"][0]["proposed_correction"][
            "replacement_verified"
        ] = True
        self._assert_invalid(
            self.corrections_validator,
            bad_verified,
            "proposed_correction with replacement_verified=True",
        )

        bad_action = copy.deepcopy(corr_disputed)
        bad_action["corrections"][0]["proposed_correction"]["action"] = (
            "replace-citation"
        )
        self._assert_invalid(
            self.corrections_validator,
            bad_action,
            "non-revise-claim proposed_correction with replacement_text",
        )

        bad_stale = copy.deepcopy(corr_disputed)
        bad_stale["corrections"][0]["evidence_status"] = (
            "suppressed-stale-report"
        )
        self._assert_invalid(
            self.corrections_validator,
            bad_stale,
            "suppressed-stale-report with non-null source_evidence",
        )


# %%
if __name__ == "__main__":
    unittest.main()
