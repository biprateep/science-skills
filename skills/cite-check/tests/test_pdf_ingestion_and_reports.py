"""Offline tests for PDF URI extraction, bibliography boundaries and HTML."""

import html
import importlib
import pathlib
import re
import tempfile
from typing import Any
import unittest
import unittest.mock

import pypdf
from pypdf import generic as pdf_generic
import test_evidence

SERVER = test_evidence.SERVER
MANUSCRIPTS = importlib.import_module("cite_check_engine.manuscripts")
REPORTS = importlib.import_module("cite_check_engine.reports")


def _pdf_escape(text: str) -> str:
    """Escape a PDF literal string for Helvetica content streams."""
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_pdf_with_links(
    path: pathlib.Path,
    pages: list[tuple[list[str], list[tuple[int, str]]]],
    *,
    unpositioned_links: dict[int, list[str]] | None = None,
) -> None:
    """Write a minimal deterministic PDF with multi-line text and /URI links.

    Args:
        path: Destination PDF file path.
        pages: Per-page ``(lines, [(1-based line_num, uri), ...])`` tuples.
        unpositioned_links: Optional mapping from 1-based page number to URIs
            stored without a ``/Rect`` entry.
    """
    writer = pypdf.PdfWriter()
    extra_links = unpositioned_links or {}
    for page_index, (lines, line_links) in enumerate(pages, 1):
        page = writer.add_blank_page(width=500, height=400)
        font = pdf_generic.DictionaryObject(
            {
                pdf_generic.NameObject("/Type"): pdf_generic.NameObject(
                    "/Font"
                ),
                pdf_generic.NameObject("/Subtype"): pdf_generic.NameObject(
                    "/Type1"
                ),
                pdf_generic.NameObject("/BaseFont"): pdf_generic.NameObject(
                    "/Helvetica"
                ),
            }
        )
        page[pdf_generic.NameObject("/Resources")] = (
            pdf_generic.DictionaryObject(
                {
                    pdf_generic.NameObject("/Font"): (
                        pdf_generic.DictionaryObject(
                            {pdf_generic.NameObject("/F1"): font}
                        )
                    )
                }
            )
        )
        ops = ["BT", "/F1 12 Tf"]
        y_by_line: dict[int, int] = {}
        y_top = 360
        for idx, line in enumerate(lines, 1):
            y_pos = y_top - (idx - 1) * 20
            y_by_line[idx] = y_pos
            if idx == 1:
                ops.append(f"20 {y_pos} Td ({_pdf_escape(line)}) Tj")
            else:
                ops.append(f"0 -20 Td ({_pdf_escape(line)}) Tj")
        ops.append("ET")
        stream = pdf_generic.DecodedStreamObject()
        stream.set_data(" ".join(ops).encode("ascii"))
        page[pdf_generic.NameObject("/Contents")] = writer._add_object(stream)

        annots: list[Any] = []
        for line_num, uri in line_links:
            y_pos = y_by_line[line_num]
            annot = pdf_generic.DictionaryObject(
                {
                    pdf_generic.NameObject("/Type"): pdf_generic.NameObject(
                        "/Annot"
                    ),
                    pdf_generic.NameObject("/Subtype"): pdf_generic.NameObject(
                        "/Link"
                    ),
                    pdf_generic.NameObject("/Rect"): pdf_generic.ArrayObject(
                        [
                            pdf_generic.NumberObject(20),
                            pdf_generic.NumberObject(y_pos - 4),
                            pdf_generic.NumberObject(440),
                            pdf_generic.NumberObject(y_pos + 12),
                        ]
                    ),
                    pdf_generic.NameObject("/A"): pdf_generic.DictionaryObject(
                        {
                            pdf_generic.NameObject("/S"): (
                                pdf_generic.NameObject("/URI")
                            ),
                            pdf_generic.NameObject("/URI"): (
                                pdf_generic.TextStringObject(uri)
                            ),
                        }
                    ),
                }
            )
            annots.append(writer._add_object(annot))
        for uri in extra_links.get(page_index, []):
            annot = pdf_generic.DictionaryObject(
                {
                    pdf_generic.NameObject("/Type"): pdf_generic.NameObject(
                        "/Annot"
                    ),
                    pdf_generic.NameObject("/Subtype"): pdf_generic.NameObject(
                        "/Link"
                    ),
                    pdf_generic.NameObject("/A"): pdf_generic.DictionaryObject(
                        {
                            pdf_generic.NameObject("/S"): (
                                pdf_generic.NameObject("/URI")
                            ),
                            pdf_generic.NameObject("/URI"): (
                                pdf_generic.TextStringObject(uri)
                            ),
                        }
                    ),
                }
            )
            annots.append(writer._add_object(annot))
        if annots:
            page[pdf_generic.NameObject("/Annots")] = pdf_generic.ArrayObject(
                annots
            )
    with path.open("wb") as handle:
        writer.write(handle)


class PdfUriExtractionAndBibliographyTest(unittest.TestCase):
    """Exercise embedded PDF URI recovery and bibliography boundaries."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)

    def test_pdf_embedded_uris_classified_mapped_and_filtered(self) -> None:
        pdf_path = self.root / "paper.pdf"
        _build_pdf_with_links(
            pdf_path,
            [
                (
                    [
                        "Introduction",
                        "Earlier work reported strong clustering [1, 2].",
                        "Code is available online [3].",
                    ],
                    [
                        (1, "https://orcid.org/0000-0001-2345-6789"),
                        (2, "mailto:author@example.org"),
                        (2, "javascript:alert(1)"),
                        (3, "https://example.org/supplementary-dataset"),
                    ],
                ),
                (
                    [
                        "8. References",
                        "[1] Smith, J. (2020). Cosmic expansion. Nature.",
                        "[2] Doe, A. (2021). Dark matter halos. ApJ.",
                        "[3] Astropy Team (2022). Astropy package.",
                        "[4] Lee, K. (2024). Preprint analysis.",
                    ],
                    [
                        (2, "https://doi.org/10.1038/s41586-020-2649-2"),
                        (
                            3,
                            "https://ui.adsabs.harvard.edu/abs/"
                            "2021ApJ...900..100D/abstract",
                        ),
                        (4, "https://github.com/astropy/astropy/tree/v6.0"),
                        (5, "https://arxiv.org/abs/2401.12345v2"),
                    ],
                ),
                (
                    [
                        "[5] Patel, R. (2023). PDF mirror reference.",
                        "Appendix A",
                        "An extra check cites [6].",
                    ],
                    [
                        (1, "https://arxiv.org/pdf/2305.01234.pdf"),
                    ],
                ),
            ],
        )
        extracted = SERVER.extract_cites(str(pdf_path))
        self.assertTrue(extracted["complete"], extracted)
        self.assertEqual(extracted["input_format"], "pdf")
        self.assertTrue(extracted["review_only"])
        self.assertFalse(extracted["scope_complete"])

        # Filtered links exclude orcid, mailto, and javascript.
        uris = [link["uri"] for link in extracted["pdf_links"]]
        self.assertNotIn("https://orcid.org/0000-0001-2345-6789", uris)
        self.assertNotIn("mailto:author@example.org", uris)
        self.assertNotIn("javascript:alert(1)", uris)
        self.assertIn("https://example.org/supplementary-dataset", uris)

        by_page = extracted["pdf_links_by_page"]
        self.assertEqual(sorted(by_page), ["1", "2", "3"])
        self.assertEqual(by_page["1"][0]["kind"], "uri")
        self.assertIsNone(by_page["1"][0]["identifier"])

        page2_by_kind = {link["kind"]: link for link in by_page["2"]}
        self.assertEqual(
            page2_by_kind["doi"]["identifier"],
            "doi:10.1038/s41586-020-2649-2",
        )
        self.assertEqual(
            page2_by_kind["bibcode"]["identifier"],
            "bibcode:2021ApJ...900..100D",
        )
        self.assertEqual(
            page2_by_kind["github"]["identifier"],
            "github:astropy/astropy",
        )
        self.assertEqual(
            page2_by_kind["arxiv"]["identifier"],
            "arXiv:2401.12345",
        )
        self.assertEqual(by_page["3"][0]["identifier"], "arXiv:2305.01234")

        # Multi-page bibliography stops cleanly at Appendix A.
        section = extracted["bibliography_section"]
        self.assertIsNotNone(section)
        self.assertEqual(section["heading"], "8. References")
        self.assertEqual(section["stopped_at_heading"], "Appendix A")
        self.assertEqual(section["pages"], [2, 3])
        self.assertIn("L6| 8. References", section["line_anchored_text"])
        self.assertNotIn("Appendix A", section["line_anchored_text"])

        # Five candidates recovered with hidden PDF IDs matched to exact lines.
        candidates = extracted["bibliography_candidates"]
        self.assertEqual(len(candidates), 5)
        self.assertEqual(
            candidates[0]["identifiers"], ["doi:10.1038/s41586-020-2649-2"]
        )
        self.assertEqual(
            candidates[1]["identifiers"], ["bibcode:2021ApJ...900..100D"]
        )
        self.assertEqual(
            candidates[2]["identifiers"], ["github:astropy/astropy"]
        )
        self.assertEqual(candidates[3]["identifiers"], ["arXiv:2401.12345"])
        self.assertEqual(candidates[4]["identifiers"], ["arXiv:2305.01234"])
        self.assertTrue(
            all(
                re.fullmatch(r"L\d+", item["anchor"]) for item in candidates
            )
        )

        # Citation [6] in Appendix A after References is NOT masked out.
        appendix_diags = [
            diag
            for diag in extracted["diagnostics"]
            if diag["code"] == "unsupported-citation-syntax"
            and diag.get("page") == 3
        ]
        self.assertEqual(len(appendix_diags), 1)

    def test_pdf_unpositioned_single_candidate_link_is_recovered(self) -> None:
        pdf_path = self.root / "single_ref.pdf"
        _build_pdf_with_links(
            pdf_path,
            [
                (["Body text [1]."], []),
                (
                    [
                        "Literature Cited",
                        "[1] Author, A. (2022). Hidden DOI reference.",
                    ],
                    [],
                ),
            ],
            unpositioned_links={2: ["https://doi.org/10.5555/hidden-link"]},
        )
        extracted = SERVER.extract_cites(str(pdf_path))
        self.assertEqual(len(extracted["bibliography_candidates"]), 1)
        candidate = extracted["bibliography_candidates"][0]
        self.assertEqual(
            candidate["ids"], {"doi": "10.5555/hidden-link"}
        )
        self.assertEqual(
            candidate["identifiers"], ["doi:10.5555/hidden-link"]
        )

    def test_pdfium2_guard_and_link_merge_behavior(self) -> None:
        with unittest.mock.patch.object(
            MANUSCRIPTS.importlib.util, "find_spec", return_value=None
        ):
            self.assertIsNone(MANUSCRIPTS._extract_pdfium2_page_links(b"", 1))
        base = [
            {
                "page": 1,
                "uri": "https://doi.org/10.1234/a",
                "kind": "doi",
                "identifier": "doi:10.1234/a",
                "value": "10.1234/a",
                "page_line": None,
                "bbox": None,
            },
            {
                "page": 1,
                "uri": "https://github.com/org/repo",
                "kind": "github",
                "identifier": "github:org/repo",
                "value": "org/repo",
                "page_line": 4,
                "bbox": None,
            },
        ]
        spatial = [
            {
                "page": 1,
                "uri": "https://doi.org/10.1234/a",
                "kind": "doi",
                "identifier": "doi:10.1234/a",
                "value": "10.1234/a",
                "page_line": 2,
                "bbox": [10.0, 20.0, 100.0, 32.0],
            }
        ]
        merged = MANUSCRIPTS._merge_page_links(base, spatial)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["page_line"], 2)
        self.assertEqual(merged[1]["identifier"], "github:org/repo")

    def test_bibliography_headings_and_trailing_section_stops(self) -> None:
        headings = [
            "References",
            "## References",
            "8. References",
            "### 8. References",
            "**References**",
            "Literature Cited",
            "Works Cited",
            "Bibliography",
            "IV. References",
            "References and Notes",
        ]
        stops = [
            "Appendix",
            "## Appendix A: Proofs",
            "Supplementary Material",
            "Supplemental Information",
            "Acknowledgements",
            "Acknowledgments",
            "Checklist",
            "NeurIPS Paper Checklist",
            "Author Contributions",
            "Ethics Statement",
            "Impact Statement",
            "## A. Extra Derivations",
        ]
        for heading in headings:
            for stop in stops:
                with self.subTest(heading=heading, stop=stop):
                    text = (
                        "Intro prose [@a].\n\n"
                        f"{heading}\n\n"
                        "[1] Smith, J. (2020). Appendix on stability, "
                        "ApJ, 900, 1. doi:10.1234/smith2020\n"
                        "[2] Doe, A. (2021). Code repo "
                        "https://github.com/example/pkg\n\n"
                        f"{stop}\n\n"
                        "Trailing prose with [@b].\n"
                    )
                    sec = MANUSCRIPTS.detect_bibliography_section(
                        text, "markdown"
                    )
                    self.assertIsNotNone(sec)
                    assert sec is not None
                    self.assertEqual(sec["heading"], heading)
                    self.assertEqual(sec["stopped_at_heading"], stop)
                    self.assertEqual(
                        text[sec["start_char"] : sec["end_char"]].strip(),
                        f"{heading}\n\n"
                        "[1] Smith, J. (2020). Appendix on stability, "
                        "ApJ, 900, 1. doi:10.1234/smith2020\n"
                        "[2] Doe, A. (2021). Code repo "
                        "https://github.com/example/pkg",
                    )
                    self.assertNotIn(
                        f"| {stop}", sec["line_anchored_text"]
                    )
                    self.assertNotIn(
                        "Trailing prose", sec["line_anchored_text"]
                    )

    def test_markdown_code_block_references_heading_is_ignored(self) -> None:
        text = (
            "Normal text [@a].\n\n"
            "```markdown\n"
            "## References\n"
            "[1] Fake code reference.\n"
            "```\n"
        )
        self.assertIsNone(
            MANUSCRIPTS.detect_bibliography_section(text, "markdown")
        )
        md_path = self.root / "code.md"
        md_path.write_text(text, encoding="utf-8")
        extracted = SERVER.extract_cites(str(md_path))
        self.assertIsNone(extracted["bibliography_section"])
        self.assertEqual(extracted["bibliography_candidates"], [])
        self.assertTrue(extracted["scope_complete"])
        self.assertFalse(extracted["review_only"])

    def test_markdown_and_text_candidates_preserve_appendix_and_review_only(
        self,
    ) -> None:
        text = (
            "Table of Contents\n"
            "References\n\n"
            "Body claim [@a].\n\n"
            "## Literature Cited\n"
            "Smith, J. (2020). Cosmic survey. arXiv:2001.00001\n"
            "Doe, A. (2021). Catalog https://ui.adsabs.harvard.edu/abs/"
            "2021MNRAS.500..100D/abstract\n\n"
            "## Ethics Statement\n"
            "Appendix citation [@b].\n"
        )
        for suffix in (".md", ".txt"):
            with self.subTest(suffix=suffix):
                path = self.root / f"doc{suffix}"
                path.write_text(text, encoding="utf-8")
                extracted = SERVER.extract_cites(str(path))
                self.assertTrue(extracted["complete"])
                self.assertTrue(extracted["review_only"])
                self.assertFalse(extracted["scope_complete"])
                # Both body [@a] and post-bibliography [@b] are extracted.
                self.assertEqual(extracted["keys"], ["a", "b"])
                section = extracted["bibliography_section"]
                self.assertIsNotNone(section)
                self.assertEqual(section["heading"], "## Literature Cited")
                self.assertEqual(
                    section["stopped_at_heading"], "## Ethics Statement"
                )
                candidates = extracted["bibliography_candidates"]
                self.assertEqual(len(candidates), 2)
                self.assertEqual(
                    candidates[0]["identifiers"], ["arXiv:2001.00001"]
                )
                self.assertEqual(
                    candidates[1]["identifiers"],
                    ["bibcode:2021MNRAS.500..100D"],
                )


class UpgradedStaticHtmlReportTest(unittest.TestCase):
    """Exercise P2.2 static HTML tabs, metric cards, coords and XSS safety."""

    def _sample_report(self) -> tuple[dict[str, Any], dict[str, str]]:
        sources = {
            "/tmp/paper.tex": (
                "First line with \\cite{retracted_key}.\n"
                "Second line says the slope doubles \\cite{claim_key}.\n"
            ),
            "/tmp/refs.bib": (
                "@article{retracted_key,title={Retracted Paper}}\n"
                "@article{claim_key,title={Evidence Paper}}\n"
            ),
        }
        report: dict[str, Any] = {
            "policy": "exploratory",
            "submission_ready": False,
            "publication_status": {
                "retracted_key": {"state": "RETRACTED"},
            },
            "existence_counts": {
                "VERIFIED": 1,
                "MISMATCH": 2,
                "NOT_FOUND": 1,
            },
            "support_counts": {
                "CONTRADICTS": 1,
                "UNSUPPORTED": 2,
                "PARTIAL": 3,
                "UNVERIFIABLE": 4,
            },
            "coverage": {
                "existence": {"assessed": 3, "expected": 4, "verified": 1},
                "provenance": {"assessed": 1, "expected": 4, "verified": 1},
                "support": {"assessed": 10, "expected": None, "verified": 0},
            },
            "corrections": [
                {
                    "finding_id": "bib001",
                    "severity": "failure",
                    "type": "publication-status",
                    "key": "retracted_key",
                    "occurrence_id": "occ-1",
                    "atom_id": None,
                    "location": {"file": "/tmp/paper.tex", "line": 1},
                    "bibliography_locations": [
                        {"file": "/tmp/refs.bib", "line": 1}
                    ],
                    "claim": "First line with ⟨cite:retracted_key⟩.",
                    "context": None,
                    "assertion": None,
                    "detail": "Crossref reports retraction notice.",
                    "verdict": None,
                    "status": "RETRACTED",
                    "publication_status": {"state": "RETRACTED"},
                    "source_evidence": None,
                    "proposed_correction": None,
                    "next_action": {
                        "action": "review-publication-status",
                        "instruction": "Review the retraction notice.",
                    },
                    "applied": False,
                },
                {
                    "finding_id": "claim001",
                    "severity": "failure",
                    "type": "support",
                    "key": "claim_key",
                    "occurrence_id": "occ-2",
                    "atom_id": "atom-1",
                    "location": {"file": "/tmp/paper.tex", "line": 2},
                    "bibliography_locations": [
                        {"file": "/tmp/refs.bib", "line": 2}
                    ],
                    "claim": (
                        "Second line says the slope doubles "
                        "⟨cite:claim_key⟩."
                    ),
                    "context": "Context around the second line.",
                    "assertion": "the slope doubles",
                    "detail": "Cited paper reports the slope halves.",
                    "verdict": "CONTRADICTS",
                    "status": None,
                    "publication_status": None,
                    "evidence_tags": [[2, 1, 4]],
                    "source_evidence": {
                        "attribution": "verified",
                        "quotes": [
                            {
                                "source_text": (
                                    "We find the measured slope decreases "
                                    "by half under these conditions."
                                ),
                                "tag": [2, 1, 4],
                            },
                            {
                                "source_text": (
                                    "Paragraph-level confirmation in "
                                    "section three."
                                ),
                                "evidence_tag": [3, 2],
                            },
                        ],
                    },
                    "proposed_correction": {
                        "action": "revise-claim",
                        "rationale": "Match source direction.",
                        "replacement_text": "the slope halves",
                        "approval": "unapproved",
                        "replacement_verified": False,
                    },
                    "next_action": {
                        "action": "review-assertion",
                        "instruction": "Review disputed assertion.",
                    },
                    "applied": False,
                },
            ],
        }
        return report, sources

    def test_static_html_tabs_metrics_comparison_and_coords(self) -> None:
        report, sources = self._sample_report()
        rendered = REPORTS._corrections_html(report, sources)

        # Strict CSP, zero scripts, zero external CDN URLs.
        self.assertIn("Content-Security-Policy", rendered)
        self.assertIn("script-src 'none'", rendered)
        self.assertIn("default-src 'none'", rendered)
        self.assertNotIn("<script", rendered.lower())
        self.assertNotIn("http://", rendered)
        self.assertNotIn("https://", rendered)

        # Pure-CSS All / Bibliography / Claims radio-label view switcher.
        self.assertIn('id="view-all" checked', rendered)
        self.assertIn('id="view-bib"', rendered)
        self.assertIn('id="view-claims"', rendered)
        self.assertIn('for="view-all">All (2)</label>', rendered)
        self.assertIn('for="view-bib">Bibliography (1)</label>', rendered)
        self.assertIn('for="view-claims">Claims (1)</label>', rendered)
        self.assertIn(
            "#view-bib:checked~.findings-list .finding:not(.finding-bib)"
            "{display:none}",
            rendered,
        )
        self.assertIn(
            "#view-claims:checked~.findings-list "
            ".finding:not(.finding-claim){display:none}",
            rendered,
        )
        self.assertIn(
            'data-category="bibliography" id="finding-bib001"', rendered
        )
        self.assertIn(
            'data-category="claims" id="finding-claim001"', rendered
        )

        # Summary metric cards with exact counts.
        expected_metrics = {
            "RETRACTED": 1,
            "MISMATCH": 2,
            "NOT_FOUND": 1,
            "CONTRADICTS": 1,
            "UNSUPPORTED": 2,
            "PARTIAL": 3,
            "UNVERIFIABLE": 4,
        }
        for name, count in expected_metrics.items():
            pattern = (
                rf'data-metric="{name}">'
                rf'<span class="metric-label">{name}</span>'
                rf'<span class="metric-value">{count}</span>'
            )
            self.assertRegex(rendered, pattern)

        # Coverage axes cards including honest unknown denominator.
        self.assertIn('data-coverage-axis="existence"', rendered)
        self.assertIn("3 / 4", rendered)
        self.assertIn('data-coverage-axis="support"', rendered)
        self.assertIn("10 / unknown", rendered)

        # Side-by-side comparison block + coordinate tag badges.
        self.assertIn('<div class="comparison-grid">', rendered)
        self.assertIn(
            '<div class="comparison-pane comparison-claim">', rendered
        )
        self.assertIn(
            '<div class="comparison-pane comparison-evidence">', rendered
        )
        self.assertIn('<span class="coord-badge">(2, 1, 4)</span>', rendered)
        self.assertIn('<span class="coord-badge">(3, 2)</span>', rendered)
        self.assertIn("We find the measured slope decreases by half", rendered)
        self.assertIn("Unapproved judge-authored proposal", rendered)

        # Bidirectional anchors & exact source reconstruction.
        self.assertIn('href="#source-0-line-1"', rendered)
        self.assertIn('href="#source-0-line-2"', rendered)
        self.assertIn('href="#source-1-line-1"', rendered)
        self.assertIn('href="#finding-bib001"', rendered)
        self.assertIn('href="#finding-claim001"', rendered)
        source_lines = re.findall(
            r'<code class="source-text">(.*?)</code>', rendered, re.DOTALL
        )
        self.assertEqual(
            "".join(html.unescape(line) for line in source_lines[:2]),
            sources["/tmp/paper.tex"],
        )

    def test_static_html_escapes_xss_in_all_untrusted_payloads(self) -> None:
        xss_script = "<script>alert('xss')</script>"
        xss_img = '<img src=x onerror="alert(2)">'
        xss_attr = '" onclick="alert(3)'
        xss_style = "</style><script>alert(4)</script>"
        report, sources = self._sample_report()
        sources = {
            f"/tmp/{xss_script}.tex": f"{xss_img} {xss_style}\n",
        }
        claim_item = report["corrections"][1]
        claim_item["finding_id"] = f"id-{xss_attr}"
        claim_item["type"] = f"support-{xss_script}"
        claim_item["verdict"] = f"CONTRADICTS{xss_img}"
        claim_item["assertion"] = xss_script
        claim_item["claim"] = xss_img
        claim_item["context"] = xss_style
        claim_item["detail"] = xss_attr
        claim_item["location"] = {"file": f"/tmp/{xss_script}.tex", "line": 1}
        claim_item["bibliography_locations"] = []
        claim_item["source_evidence"]["attribution"] = xss_img
        claim_item["source_evidence"]["quotes"][0]["source_text"] = (
            f"{xss_script} {xss_style}"
        )
        claim_item["proposed_correction"]["replacement_text"] = xss_img
        report["corrections"] = [claim_item]

        rendered = REPORTS._corrections_html(report, sources)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("<img ", rendered)
        self.assertNotIn('onclick="alert', rendered)
        self.assertNotIn('onerror="alert', rendered)
        self.assertIn(
            "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;", rendered
        )
        self.assertIn(
            "&lt;img src=x onerror=&quot;alert(2)&quot;&gt;", rendered
        )
        self.assertIn("&quot; onclick=&quot;alert(3)", rendered)


if __name__ == "__main__":
    unittest.main()
