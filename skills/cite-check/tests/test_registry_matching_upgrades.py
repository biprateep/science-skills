# ---
# jupyter:
#   jupytext:
#     formats: ipynb,py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
#       jupytext_version: 1.16.0
#   kernelspec:
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---
"""Offline unit tests for P1.1 & P1.2 registry and matching upgrades."""

# %%
import importlib
import pathlib
import tempfile
from typing import Any
import unittest
import unittest.mock
import urllib.parse

import test_evidence

SERVER = test_evidence.SERVER
TEXT = importlib.import_module("cite_check_engine.text")
REGISTRY = importlib.import_module("cite_check_engine.registry_clients")
RESOLUTION = importlib.import_module("cite_check_engine.resolution")
DISCOVERY = importlib.import_module("cite_check_engine.discovery")
BIBLIOGRAPHY = importlib.import_module("cite_check_engine.bibliography")
TRANSPORT = importlib.import_module("cite_check_engine.transport")


def _oa_work(
    work_id: str,
    title: str,
    authors: list[str],
    year: int = 2020,
    doi: str | None = None,
    venue: str = "Example Journal",
    volume: str = "",
    first_page: str = "",
    last_page: str = "",
    pdf_url: str | None = None,
) -> dict[str, Any]:
    work: dict[str, Any] = {
        "id": f"https://openalex.org/{work_id}",
        "ids": {"openalex": f"https://openalex.org/{work_id}"},
        "display_name": title,
        "publication_year": year,
        "authorships": [{"author": {"display_name": a}} for a in authors],
        "primary_location": {"source": {"display_name": venue}},
        "biblio": {
            "volume": volume,
            "first_page": first_page,
            "last_page": last_page,
        },
        "type": "article",
        "cited_by_count": 42,
    }
    if doi:
        work["doi"] = f"https://doi.org/{doi}"
        work["ids"]["doi"] = f"https://doi.org/{doi}"
    if pdf_url:
        work["best_oa_location"] = {"pdf_url": pdf_url}
    return work


def _cr_work(
    doi: str,
    title: str,
    authors: list[dict[str, str]],
    year: int = 2020,
    venue: str = "The Astrophysical Journal",
    volume: str = "",
    page: str = "",
    updated_by: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "DOI": doi,
        "title": [title],
        "author": authors,
        "issued": {"date-parts": [[year]]},
        "container-title": [venue],
        "type": "journal-article",
    }
    if volume:
        msg["volume"] = volume
    if page:
        msg["page"] = page
    if updated_by is not None:
        msg["updated-by"] = updated_by
    return msg


# %%
class TransliterationAndAuthorMatchingTest(unittest.TestCase):
    """P1.2: Transliteration, umlauts, suffixes, East-Asian swap, et al."""

    def test_pure_python_transliteration_handles_non_nfkd_chars(self) -> None:
        with unittest.mock.patch.object(TEXT, "_ANYASCII", None):
            self.assertEqual(TEXT.transliterate_ascii("Sørensen"), "Sorensen")
            self.assertEqual(TEXT.transliterate_ascii("Gauß"), "Gauss")
            self.assertEqual(TEXT.transliterate_ascii("Łukasz"), "Lukasz")
            self.assertEqual(TEXT.transliterate_ascii("Æther"), "AEther")
            self.assertEqual(TEXT.transliterate_ascii("Cœur"), "Coeur")
            self.assertEqual(TEXT.transliterate_ascii("Müller"), "Muller")
            self.assertEqual(
                TEXT.transliterate_ascii("Xue\u2013Mei"), "Xue-Mei"
            )

    def test_german_umlauts_match_both_plain_and_expanded_forms(self) -> None:
        self.assertTrue(TEXT.names_equal_folded("Müller", "Muller"))
        self.assertTrue(TEXT.names_equal_folded("Müller", "Mueller"))
        self.assertTrue(TEXT.names_equal_folded(r'M{\"u}ller', "Mueller"))
        self.assertTrue(TEXT.names_equal_folded(r'M{\"u}ller', "Muller"))
        self.assertTrue(TEXT.names_equal_folded("Schröder", "Schroeder"))
        self.assertTrue(TEXT.names_equal_folded("Bär", "Baer"))
        self.assertFalse(TEXT.names_equal_folded("Müller", "Miller"))
        self.assertTrue(TEXT.authors_match("Müller, Hans", "Mueller, H."))
        self.assertTrue(TEXT.authors_match(r'M{\"u}ller, H.', "Hans Muller"))
        self.assertTrue(TEXT.authors_match("Sørensen, P.", "Sorensen, Peter"))
        self.assertTrue(TEXT.authors_match(r"Gau{\ss}, C. F.", "Carl F. Gauss"))

    def test_generational_and_academic_suffixes_stripped(self) -> None:
        pairs = [
            ("Bommarito II, Michael", "Michael Bommarito"),
            ("King, Jr., Martin Luther", "Martin Luther King"),
            ("John Smith III", "Smith, John"),
            ("Robert Jones IV", "Jones, R."),
            ("Doe, Jane, PhD", "Jane Doe"),
            ("Jane Doe, MD", "Doe, J."),
            ("Smith Sr., William", "William Smith"),
        ]
        for bib_name, reg_name in pairs:
            with self.subTest(bib_name=bib_name, reg_name=reg_name):
                self.assertTrue(TEXT.authors_match(bib_name, reg_name))

    def test_east_asian_name_swap_and_negative_control(self) -> None:
        self.assertTrue(TEXT.authors_match("He, Kaiming", "Kaiming He"))
        self.assertTrue(TEXT.authors_match("He Kaiming", "Kaiming He"))
        self.assertTrue(TEXT.authors_match("He Kaiming", "He, Kaiming"))
        self.assertTrue(TEXT.authors_match("He Kaiming", "He, K."))
        self.assertTrue(TEXT.authors_match("Gao Junyao", "Junyao Gao"))
        # Negative controls must not falsely match.
        self.assertFalse(TEXT.authors_match("John Smith", "Smith Johnson"))
        self.assertFalse(TEXT.authors_match("He, Kaiming", "He, Ming"))

    def test_hyphen_collapse_and_initial_chunks(self) -> None:
        self.assertTrue(TEXT.authors_match("Li, Xue-Mei", "Xuemei Li"))
        self.assertTrue(TEXT.authors_match("Li, Xue\u2013Mei", "Li, Xuemei"))
        self.assertTrue(TEXT.authors_match("Rowling, J.K.", "Joanne K Rowling"))
        self.assertTrue(
            TEXT.authors_match("Rowling, J. K.", "Joanne Kathleen Rowling")
        )
        self.assertTrue(
            TEXT.authors_match("Smith, Edward J", "J. Edward Smith")
        )
        self.assertFalse(TEXT.authors_match("Smith, J. A.", "Smith, J. B."))

    def test_full_author_list_with_trailing_and_middle_et_al(self) -> None:
        full = [
            "Vaswani, Ashish",
            "Shazeer, Noam",
            "Parmar, Niki",
            "Uszkoreit, Jakob",
            "Jones, Llion",
            "Gomez, Aidan N.",
            "Kaiser, Łukasz",
            "Polosukhin, Illia",
        ]
        trailing = TEXT.author_lists_match(
            ["Vaswani, A.", "Shazeer, N.", "et al."], full
        )
        self.assertTrue(trailing["match"])
        self.assertTrue(trailing["first"])
        self.assertTrue(trailing["has_etal"])

        attached = TEXT.author_lists_match(["Vaswani, A. et al."], full)
        self.assertTrue(attached["match"])
        self.assertTrue(attached["first"])

        middle = TEXT.author_lists_match(
            ["Vaswani, A.", "Shazeer, N.", "et al.", "Polosukhin, I."], full
        )
        self.assertTrue(middle["match"])
        self.assertTrue(middle["first"])
        self.assertTrue(middle["has_etal"])

        wrong_tail = TEXT.author_lists_match(
            ["Vaswani, A.", "et al.", "Einstein, Albert"], full
        )
        self.assertFalse(wrong_tail["match"])
        self.assertTrue(wrong_tail["first"])

        # Complete list with wrong co-authors fails full-list match.
        wrong_list = TEXT.author_lists_match(
            ["Vaswani, A.", "Doe, Jane", "Smith, Bob"], full[:3]
        )
        self.assertFalse(wrong_list["match"])

    def test_organization_and_consortium_matching(self) -> None:
        self.assertTrue(
            TEXT.authors_match(
                "Planck Collaboration", "The Planck Collaboration"
            )
        )
        self.assertTrue(TEXT.authors_match("OpenAI", "OpenAI"))
        self.assertTrue(TEXT.authors_match("Planck", "Planck Collaboration"))
        self.assertFalse(
            TEXT.authors_match("Planck Collaboration", "DESI Collaboration")
        )
        self.assertFalse(TEXT.authors_match("OpenAI", "Anthropic"))

        consortium = TEXT.author_lists_match(
            ["DESI Collaboration"],
            ["DESI Collaboration", "Adame, A. G.", "Aguilar, J."],
        )
        self.assertTrue(consortium["match"])
        self.assertTrue(consortium["first"])
        self.assertTrue(consortium["has_organization"])

        # Braced corporate author containing 'and' stays intact.
        split = TEXT._split_bib_authors(
            "{LIGO Scientific Collaboration and Virgo Collaboration}"
        )
        self.assertEqual(
            split, ["LIGO Scientific Collaboration and Virgo Collaboration"]
        )

    def test_compound_surname_boundary_resplit_and_negative_controls(
        self,
    ) -> None:
        positive_pairs = [
            ("Awrad Mohammed Ali", "Mohammed Ali, Awrad E."),
            ("Mohammed Ali, Awrad E.", "Awrad Mohammed Ali"),
            ("Awrad E. Mohammed Ali", "Mohammed Ali, Awrad"),
            ("Maria Garcia Lopez", "Garcia-Lopez, Maria E."),
            ("Tariq Al Mansoor", "Al Mansoor, Tariq K."),
            ("Carlos Dos Santos", "Dos Santos, C. M."),
        ]
        for bib_name, reg_name in positive_pairs:
            with self.subTest(bib_name=bib_name, reg_name=reg_name):
                self.assertTrue(TEXT.authors_match(bib_name, reg_name))

        negative_pairs = [
            ("Awrad E. Mohammed Ali", "Mohammed Ali, Awrad F."),
            ("Awrad Mohammed Ali", "Mohammed Ali, Zainab"),
            ("Mohammed Ali", "Mohammed Ali, Awrad"),
            ("John Smith", "Smith Johnson"),
        ]
        for bib_name, reg_name in negative_pairs:
            with self.subTest(bib_name=bib_name, reg_name=reg_name):
                self.assertFalse(TEXT.authors_match(bib_name, reg_name))


# %%
class VenueEquivalenceTest(unittest.TestCase):
    """P1.2: Deterministic ML/CS and physics/astronomy venue equivalence."""

    def test_equivalent_ml_cs_and_astro_physics_venues(self) -> None:
        equivalent_pairs = [
            ("NeurIPS", "Advances in Neural Information Processing Systems"),
            ("NIPS", "NeurIPS 2020"),
            ("ICML", "International Conference on Machine Learning"),
            ("ICML", "PMLR"),
            ("ICML", "Proceedings of Machine Learning Research"),
            ("ICLR", "International Conference on Learning Representations"),
            (
                "CVPR",
                "Proceedings of the IEEE/CVF Conference on Computer Vision "
                "and Pattern Recognition (CVPR)",
            ),
            ("ECCV", "Lecture Notes in Computer Science"),
            ("ECCV", "LNCS"),
            ("JMLR", "Journal of Machine Learning Research"),
            ("TMLR", "Transactions on Machine Learning Research"),
            ("ApJ", "The Astrophysical Journal"),
            (r"\apj", "The Astrophysical Journal"),
            ("ApJS", "The Astrophysical Journal Supplement Series"),
            (r"\apjl", "Astrophys. J. Lett."),
            ("MNRAS", "Monthly Notices of the Royal Astronomical Society"),
            (r"\mnras", "Mon. Not. R. Astron. Soc."),
            ("A&A", "Astronomy & Astrophysics"),
            (r"\aap", "Astronomy and Astrophysics"),
            ("AJ", "The Astronomical Journal"),
            ("PRD", "Physical Review D"),
            ("PRL", "Physical Review Letters"),
            ("Nature", r"\nat"),
            ("Science", "Sci."),
        ]
        for venue_a, venue_b in equivalent_pairs:
            with self.subTest(venue_a=venue_a, venue_b=venue_b):
                self.assertTrue(TEXT.venues_equivalent(venue_a, venue_b))
                self.assertTrue(TEXT.venues_equivalent(venue_b, venue_a))

    def test_distinct_venues_are_not_conflated(self) -> None:
        distinct_pairs = [
            ("ApJ", "ApJL"),
            ("ApJ", "ApJS"),
            ("PRD", "PRL"),
            ("PRA", "PRD"),
            ("Nature", "Nature Physics"),
            ("ICML", "AISTATS"),
            ("NeurIPS", "ICLR"),
            ("MNRAS", "A&A"),
            ("", "Nature"),
        ]
        for venue_a, venue_b in distinct_pairs:
            with self.subTest(venue_a=venue_a, venue_b=venue_b):
                self.assertFalse(TEXT.venues_equivalent(venue_a, venue_b))

    def test_iso4_ltwa_abbreviations_volume_stripping_and_aliases(
        self,
    ) -> None:
        equivalent_pairs = [
            ("Mach. Learn.", "Machine Learning"),
            ("Mach Learn", "Machine Learning"),
            ("Biomed. Opt. Express", "Biomedical Optics Express"),
            ("J. Am. Chem. Soc.", "Journal of the American Chemical Society"),
            (
                "IEEE Trans. Inf. Theory",
                "IEEE Transactions on Information Theory",
            ),
            ("Ann. Stat.", "Annals of Statistics"),
            (
                "Int. J. Comput. Vis.",
                "International Journal of Computer Vision",
            ),
            ("Int. Conf. Mach. Learn.", "ICML"),
            ("Int. Conf. Learn. Represent.", "ICLR"),
            (
                "Advances in Neural Information Processing Systems 35",
                "NeurIPS",
            ),
            (
                "Advances in Neural Information Processing Systems, Vol. 34",
                "NeurIPS",
            ),
            ("WWW", "The Web Conference"),
            ("WWW", "ACM Web Conference"),
            ("MLSys", "SysML"),
            (
                "COLING",
                "International Conference on Computational Linguistics",
            ),
            ("SIGIR", "ACM SIGIR"),
            ("SIGMOD", "ACM SIGMOD"),
            ("VLDB", "Proceedings of the VLDB Endowment"),
        ]
        for venue_a, venue_b in equivalent_pairs:
            with self.subTest(venue_a=venue_a, venue_b=venue_b):
                self.assertTrue(TEXT.venues_equivalent(venue_a, venue_b))
                self.assertTrue(TEXT.venues_equivalent(venue_b, venue_a))

    def test_iso4_and_volume_negative_controls_not_conflated(self) -> None:
        distinct_pairs = [
            ("ApJ", "ApJL"),
            ("ICML", "AISTATS"),
            ("Phys. Rev. A", "Phys. Rev. B"),
            ("Nonexistent Journal", "Nature"),
            ("Nonexistent Journal", "Machine Learning"),
            ("Machine Learning", "Deep Learning"),
            ("Machine Learning", "Machine Intelligence"),
            (
                "J. Artif. Intell.",
                "Journal of Artificial Intelligence Research",
            ),
            ("Journal of Optics Part 1", "Journal of Optics Part 2"),
        ]
        for venue_a, venue_b in distinct_pairs:
            with self.subTest(venue_a=venue_a, venue_b=venue_b):
                self.assertFalse(TEXT.venues_equivalent(venue_a, venue_b))
                self.assertFalse(TEXT.venues_equivalent(venue_b, venue_a))

    def test_venue_matches_any(self) -> None:
        self.assertIsNone(TEXT.venue_matches_any("", ["Nature"]))
        self.assertIsNone(TEXT.venue_matches_any("ICLR", []))
        self.assertIsNone(TEXT.venue_matches_any("ICLR", ["", "   "]))
        self.assertTrue(
            TEXT.venue_matches_any(
                "ICLR",
                [
                    "arXiv (Cornell University)",
                    "International Conference on Learning Representations",
                ],
            )
        )
        self.assertTrue(
            TEXT.venue_matches_any(
                "Mach. Learn.", ["arXiv", "Machine Learning"]
            )
        )
        self.assertFalse(
            TEXT.venue_matches_any("ICLR", ["arXiv", "NeurIPS"])
        )


# %%
class TitleWordMismatchAndScientificTokenizationTest(unittest.TestCase):
    """Symmetric title mismatch detection and scientific _content_words."""

    def test_title_word_mismatch_catches_single_word_substitutions(
        self,
    ) -> None:
        title_a = (
            "Adaptive Gradient Regularization for Large-Scale "
            "Transformer Training on Image Datasets"
        )
        title_b = (
            "Adaptive Gradient Regularization for Large-Scale "
            "Transformer Training on Video Datasets"
        )
        self.assertGreaterEqual(TEXT._title_sim(title_a, title_b), 0.94)
        res = TEXT.title_word_mismatch(title_a, title_b)
        self.assertTrue(res["mismatch"])
        self.assertEqual(res["only_a"], ["image"])
        self.assertEqual(res["only_b"], ["video"])

        dim_res = TEXT.title_word_mismatch(
            "3D Object Detection with Point Cloud Transformers",
            "2D Object Detection with Point Cloud Transformers",
        )
        self.assertTrue(dim_res["mismatch"])
        self.assertEqual(dim_res["only_a"], ["3d"])
        self.assertEqual(dim_res["only_b"], ["2d"])

        quant_res = TEXT.title_word_mismatch(
            "One-Shot Meta-Learning for Medical Segmentation",
            "Few-Shot Meta-Learning for Medical Segmentation",
        )
        self.assertTrue(quant_res["mismatch"])
        self.assertEqual(quant_res["only_a"], ["one"])
        self.assertEqual(quant_res["only_b"], ["few"])

    def test_title_word_mismatch_benign_variations(self) -> None:
        benign_pairs = [
            (
                "Attention Is All You Need",
                "Attention Is All You Need: A Transformer Architecture",
            ),
            (
                "Attention Is All You Need: A Transformer Architecture",
                "Attention Is All You Need",
            ),
            (
                "Pre-training Deep Bidirectional Transformers for "
                "Language Modelling",
                "Pretraining Deep Bidirectional Transformers for "
                "Language Modeling",
            ),
            (
                "Diffusion Models Beat {GAN}s on Image Synthesis",
                "Diffusion Models Beat GANs on Image Synthesis",
            ),
            (
                r"$\alpha$-Divergence Regularisation in 16$\times$16 Vision "
                "Transformers",
                "alpha-Divergence Regularization in 16x16 Vision Transformers",
            ),
            (
                "An Image is Worth 16x16 Words",
                "An Image is Worth 16\u00d716 Words",
            ),
            (
                "An Image is Worth 16x16 Words",
                "An Image is Worth 16 x 16 Words",
            ),
            (
                r"$L_2$-Regularized Optimisation & Behavioural Analysis",
                "L2-Regularised Optimization and Behavioral Analysis",
            ),
            (
                "Fisher's Information for Self-Supervised Learning.",
                "Fisher Information for Self Supervised Learning",
            ),
            (
                "Tumour Ageing and Analysing Cellular Pathways",
                "Tumor Aging and Analyzing Cellular Pathways",
            ),
            ("", "Non-Empty Title"),
            ("Non-Empty Title", ""),
        ]
        for title_a, title_b in benign_pairs:
            with self.subTest(title_a=title_a, title_b=title_b):
                res = TEXT.title_word_mismatch(title_a, title_b)
                self.assertFalse(res["mismatch"], res)

    def test_content_words_scientific_tokenization(self) -> None:
        # Hyphen/slash split + join normalization.
        err_hyphen = set(TEXT._content_words("error-prone DNA polymerase"))
        err_space = set(TEXT._content_words("error prone DNA polymerase"))
        self.assertTrue({"error", "prone", "dna"} <= err_hyphen)
        self.assertTrue(err_space <= err_hyphen)

        bcl_hyphen = set(TEXT._content_words("BCL-2 expression"))
        bcl_joined = set(TEXT._content_words("Bcl2 expression"))
        self.assertIn("bcl2", bcl_hyphen)
        self.assertIn("bcl", bcl_hyphen)
        self.assertNotIn("2", bcl_hyphen)
        self.assertIn("bcl2", bcl_joined)

        gata_hyphen = set(TEXT._content_words("GATA-3 transcription"))
        gata_joined = set(TEXT._content_words("Gata3 transcription"))
        self.assertIn("gata3", gata_hyphen)
        self.assertIn("gata3", gata_joined)

        self.assertEqual(
            TEXT._content_words("TCR/CD3 signaling"),
            TEXT._content_words("TCR-CD3 signalling"),
        )
        self.assertEqual(
            TEXT._content_words("10-20 patients"), ["10", "20", "patient"]
        )

        # 2-char uppercase/alphanumeric scientific symbols vs English stopwords.
        no_chem = TEXT._content_words(
            "NO inhibits respiration in T2 IL-6 CD p53"
        )
        self.assertTrue({"no", "t2", "il", "il6", "cd", "p53"} <= set(no_chem))
        no_stop = TEXT._content_words(
            "No significant effect; OF IN TO no change"
        )
        self.assertNotIn("no", no_stop)
        self.assertNotIn("of", no_stop)
        self.assertNotIn("in", no_stop)
        self.assertNotIn("to", no_stop)

        # UK/US spelling folding (preserving non-UK exceptions like contour).
        self.assertEqual(
            TEXT._content_words("ageing tumour optimised haematopoietic"),
            TEXT._content_words("aging tumor optimized hematopoietic"),
        )
        self.assertEqual(TEXT._content_words("contour"), ["contour"])

        # Greek letter folding (Unicode + LaTeX, glued + hyphenated + spaced).
        pkc_sym = set(TEXT._content_words("PKCζ activation"))
        pkc_hyph = set(TEXT._content_words("PKC-zeta activation"))
        pkc_space = set(TEXT._content_words("PKC zeta activation"))
        pkc_join = set(TEXT._content_words("PKCzeta activation"))
        self.assertEqual(pkc_sym, pkc_hyph)
        self.assertTrue(pkc_space <= pkc_sym)
        self.assertTrue(pkc_join <= pkc_sym)

        tnf_sym = set(TEXT._content_words("TNF-α and IFNγ"))
        tnf_ascii = set(TEXT._content_words("TNF-alpha and IFN-gamma"))
        self.assertEqual(tnf_sym, tnf_ascii)
        self.assertIn("gamma", TEXT._content_words(r"$\gamma$-ray burst"))


# %%
class OpenAlexBulkPrefetchAndAutocompleteTest(unittest.TestCase):
    """P1.1: OpenAlex DOI/ID/title batching and /autocomplete/works."""

    def test_openalex_prefetch_dois_chunks_by_50(self) -> None:
        dois = [f"10.1234/p{i:03d}" for i in range(65)]
        calls: list[str] = []

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            calls.append(url)
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            filter_val = parsed["filter"][0]
            self.assertTrue(filter_val.startswith("doi:"))
            chunk = filter_val[len("doi:") :].split("|")
            self.assertLessEqual(len(chunk), 50)
            return 200, {
                "results": [
                    _oa_work(f"W{idx}", f"Paper {d}", ["Doe, Jane"], doi=d)
                    for idx, d in enumerate(chunk)
                ]
            }

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            found = REGISTRY.openalex_prefetch_dois(dois)

        self.assertEqual(len(calls), 2)
        self.assertEqual(len(found), 65)
        self.assertIn("10.1234/p000", found)
        self.assertIn("10.1234/p064", found)

    def test_openalex_prefetch_titles_chunks_by_20_boolean_or(self) -> None:
        titles = [f"Quantum Measurement Study Number {i}" for i in range(25)]
        calls: list[str] = []

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            calls.append(url)
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            search_q = parsed["search"][0]
            terms = [t.strip().strip('"') for t in search_q.split(" OR ")]
            self.assertLessEqual(len(terms), 20)
            return 200, {
                "results": [
                    _oa_work(
                        f"W{idx}", term, ["Doe, Jane"], doi=f"10.1234/t{idx}"
                    )
                    for idx, term in enumerate(terms)
                ]
            }

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            indexed = REGISTRY.openalex_prefetch_titles(titles)

        self.assertEqual(len(calls), 2)
        self.assertEqual(len(indexed), 25)

    def test_openalex_autocomplete_uses_first_8_words_and_batch_hydrates(
        self,
    ) -> None:
        long_title = (
            "One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve"
        )
        urls: list[str] = []

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            urls.append(url)
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/autocomplete/works":
                self.assertEqual(
                    qs["q"][0],
                    "One Two Three Four Five Six Seven Eight",
                )
                return 200, {
                    "results": [
                        {
                            "id": "https://openalex.org/W999",
                            "display_name": "Completely Unrelated Biology",
                        },
                        {
                            "id": "https://openalex.org/W100",
                            "display_name": long_title,
                        },
                        {
                            "id": "https://openalex.org/W101",
                            "display_name": long_title + " Extended",
                        },
                    ]
                }
            # Batch ID hydration excludes implausible W999.
            self.assertEqual(qs["filter"][0], "openalex_id:W100|W101")
            return 200, {
                "results": [
                    _oa_work(
                        "W100",
                        long_title,
                        ["Doe, Jane"],
                        doi="10.1234/ac100",
                    ),
                    _oa_work(
                        "W101",
                        long_title + " Extended",
                        ["Doe, Jane"],
                        doi="10.1234/ac101",
                    ),
                ]
            }

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            recs = REGISTRY.openalex_autocomplete_works(long_title)

        self.assertEqual(len(urls), 2)
        self.assertEqual([r["openalex"] for r in recs], ["W100", "W101"])

    def test_openalex_prefetch_respects_budget_deadline(self) -> None:
        controller = SERVER._RequestBudget(
            SERVER._validated_budget({"max_seconds": 0}), lambda _u: None
        )
        token = SERVER._request_budget.set(controller)
        try:
            with self.assertRaises(SERVER.BudgetExhaustedError):
                REGISTRY.openalex_prefetch_dois(["10.1234/a", "10.1234/b"])
        finally:
            SERVER._request_budget.reset(token)


# %%
class ResolutionBulkPrefetchTest(unittest.TestCase):
    """P1.1: Bulk DOI prefetch preserves Crossref status, order & honesty."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = unittest.mock.patch.object(SERVER, "CACHE_DIR", self.tmp.name)
        patch.start()
        self.addCleanup(patch.stop)
        ads_patch = unittest.mock.patch.object(
            SERVER, "_ads_token", return_value=""
        )
        ads_patch.start()
        self.addCleanup(ads_patch.stop)

    def test_multi_doi_uses_bulk_prefetch_and_preserves_retraction_status(
        self,
    ) -> None:
        dois = ["10.1234/retracted", "10.1234/clean", "10.5281/zenodo.99999"]
        urls: list[str] = []
        retraction_event = {
            "DOI": "10.1234/retraction-notice",
            "type": "retraction",
            "label": "Retraction",
            "source": "publisher",
            "updated": {"date-parts": [[2024, 5, 1]]},
        }

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            urls.append(url)
            if "api.openalex.org/works?" in url:
                return 200, {
                    "results": [
                        _oa_work(
                            "W1",
                            "Retracted Study",
                            ["Doe, Jane"],
                            doi="10.1234/retracted",
                            pdf_url="https://oa.example/1.pdf",
                        ),
                        _oa_work(
                            "W2",
                            "Clean Study",
                            ["Smith, John"],
                            doi="10.1234/clean",
                        ),
                        _oa_work(
                            "W3",
                            "Zenodo Dataset",
                            ["Team, Data"],
                            doi="10.5281/zenodo.99999",
                        ),
                    ]
                }
            if "api.crossref.org/works?" in url:
                return 200, {
                    "message": {
                        "items": [
                            _cr_work(
                                "10.1234/retracted",
                                "Retracted Study",
                                [{"family": "Doe", "given": "Jane"}],
                                updated_by=[retraction_event],
                            ),
                            _cr_work(
                                "10.1234/clean",
                                "Clean Study",
                                [{"family": "Smith", "given": "John"}],
                            ),
                        ]
                    }
                }
            raise AssertionError(f"Unexpected per-DOI network call: {url}")

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            res = RESOLUTION.resolve_citation(dois)

        # Exactly 2 bulk calls (1 OpenAlex + 1 Crossref) for 3 mixed DOIs!
        self.assertEqual(len(urls), 2, urls)
        self.assertTrue(res["resolved"])
        by_input = {r["input"]: r for r in res["results"]}
        # Crossref stays primary with exact publication_status + OA enrichment.
        retracted = by_input["10.1234/retracted"]
        self.assertEqual(retracted["publication_status"]["state"], "RETRACTED")
        self.assertEqual(retracted["registries"], ["crossref", "openalex"])
        self.assertEqual(retracted["ids"]["openalex"], "W1")
        # Clean Crossref work has NO_UPDATES_REPORTED.
        clean = by_input["10.1234/clean"]
        self.assertEqual(
            clean["publication_status"]["state"], "NO_UPDATES_REPORTED"
        )
        # Zenodo DOI resolved via OpenAlex batch with honest UNKNOWN status.
        zenodo = by_input["10.5281/zenodo.99999"]
        self.assertEqual(zenodo["registries"], ["openalex"])
        self.assertEqual(zenodo["publication_status"]["state"], "UNKNOWN")

    def test_multi_doi_outage_stays_unresolved_not_not_found(self) -> None:
        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", return_value=(503, None)
        ):
            res = RESOLUTION.resolve_citation(["10.1234/a", "10.1234/b"])
        self.assertFalse(res["resolved"])
        for row in res["results"]:
            self.assertTrue(row["lookup_error"])
            self.assertEqual(row["outcome"], "unavailable")

    def test_multi_doi_genuine_absence_is_not_found(self) -> None:
        def fake_get_json(url: str, **_kw: Any) -> tuple[int, Any]:
            if "api.openalex.org/works?" in url:
                return 200, {"results": []}
            if "api.crossref.org/works?" in url:
                return 200, {"message": {"items": []}}
            return 404, None

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            res = RESOLUTION.resolve_citation(
                ["10.1234/fake1", "10.1234/fake2"]
            )
        self.assertFalse(res["resolved"])
        for row in res["results"]:
            self.assertEqual(row["outcome"], "not-found")
            self.assertNotIn("lookup_error", row)

    def test_multi_openalex_ids_use_single_batch_call(self) -> None:
        calls: list[str] = []

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            calls.append(url)
            return 200, {
                "results": [
                    _oa_work("W1111", "First Paper", ["Doe, Jane"]),
                    _oa_work("W2222", "Second Paper", ["Smith, John"]),
                ]
            }

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            res = RESOLUTION.resolve_citation(["W1111", "W2222"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(res["resolved"])
        self.assertEqual(
            [r["title"] for r in res["results"]],
            ["First Paper", "Second Paper"],
        )

    def test_fast_metadata_mode_skips_crossref_when_openalex_hits(self) -> None:
        calls: list[str] = []

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            calls.append(url)
            self.assertIn("api.openalex.org/works?", url)
            return 200, {
                "results": [
                    _oa_work(
                        "W1001", "Fast One", ["Doe, Jane"], doi="10.1234/f1"
                    ),
                    _oa_work(
                        "W1002", "Fast Two", ["Smith, John"], doi="10.1234/f2"
                    ),
                ]
            }

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            res = RESOLUTION._resolve_many(
                ["doi:10.1234/f1", "doi:10.1234/f2"],
                require_publication_status=False,
            )
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(r["resolved"] for r in res))
        self.assertEqual(res[0]["publication_status"]["state"], "UNKNOWN")


# %%
class DiscoveryAutocompleteFallbackTest(unittest.TestCase):
    """P1.1: OpenAlex /autocomplete/works fallback with local re-scoring."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = unittest.mock.patch.object(SERVER, "CACHE_DIR", self.tmp.name)
        patch.start()
        self.addCleanup(patch.stop)

    def test_low_similarity_hits_trigger_autocomplete_and_local_rescore(
        self,
    ) -> None:
        target = "Deep Residual Learning for Image Recognition"
        low_hit = REGISTRY._record(
            registry="crossref",
            doi="10.1234/low",
            title="Unrelated Shallow Classification Methods",
            authors=["Other, Author"],
            year=2016,
        )
        # Autocomplete returns a bad hit FIRST and the true hit SECOND to prove
        # cite-check locally re-scores and never trusts autocomplete rank.
        ac_bad = REGISTRY._record(
            registry="openalex",
            openalex="W888",
            doi="10.1234/ac-bad",
            title="Deep Residual Notes on Something Else Entirely",
            authors=["Wrong, Person"],
            year=2019,
        )
        ac_good = REGISTRY._record(
            registry="openalex",
            openalex="W777",
            doi="10.1109/cvpr.2016.90",
            title=target,
            authors=["He, Kaiming"],
            year=2016,
        )
        with (
            unittest.mock.patch.object(
                REGISTRY, "_crossref_search", return_value=[low_hit]
            ),
            unittest.mock.patch.object(
                REGISTRY, "_openalex_search", return_value=[]
            ),
            unittest.mock.patch.object(
                REGISTRY,
                "openalex_autocomplete_works",
                return_value=[ac_bad, ac_good],
            ) as ac_mock,
        ):
            result = DISCOVERY.search_citation(
                title=target,
                author="He",
                year=2016,
                registries=["crossref", "openalex"],
            )
        ac_mock.assert_called_once_with(target)
        self.assertEqual(
            result["candidates"][0]["id"], "doi:10.1109/cvpr.2016.90"
        )
        self.assertEqual(result["candidates"][0]["confidence"], "high")

    def test_high_similarity_hit_skips_autocomplete(self) -> None:
        target = "Attention Is All You Need"
        good_hit = REGISTRY._record(
            registry="crossref",
            doi="10.1234/attn",
            title=target,
            authors=["Vaswani, Ashish"],
            year=2017,
        )
        with (
            unittest.mock.patch.object(
                REGISTRY, "_crossref_search", return_value=[good_hit]
            ),
            unittest.mock.patch.object(
                REGISTRY, "_openalex_search", return_value=[]
            ),
            unittest.mock.patch.object(
                REGISTRY, "openalex_autocomplete_works"
            ) as ac_mock,
        ):
            result = DISCOVERY.search_citation(
                title=target, registries=["crossref", "openalex"]
            )
        ac_mock.assert_not_called()
        self.assertEqual(result["candidates"][0]["confidence"], "high")

    def test_openalex_search_falls_back_to_dehyphenation_and_autocomplete(
        self,
    ) -> None:
        calls: list[str] = []
        target = "Self-Supervised Representation Learning"

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            calls.append(url)
            parsed = urllib.parse.urlparse(url)
            if parsed.path == "/autocomplete/works":
                return 200, {
                    "results": [
                        {
                            "id": "https://openalex.org/W5555",
                            "display_name": target,
                        }
                    ]
                }
            if parsed.path.endswith("/W5555"):
                return 200, _oa_work(
                    "W5555", target, ["Doe, Jane"], doi="10.1234/ssrl"
                )
            return 200, {"results": []}

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            recs = REGISTRY._openalex_search(title=target)

        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["doi"], "10.1234/ssrl")
        self.assertTrue(any("/autocomplete/works" in u for u in calls))


# %%
class BibliographyIntegrationAndTitlelessTest(unittest.TestCase):
    """P1.1 + P1.2: Author/venue matching, title prefetch, titleless refs."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        patch = unittest.mock.patch.object(SERVER, "CACHE_DIR", self.tmp.name)
        patch.start()
        self.addCleanup(patch.stop)

    def test_verify_bib_eliminates_false_probable_on_rich_names(self) -> None:
        bib = self.root / "refs.bib"
        bib.write_text(
            '@article{muller2020, title={Quantum Optics}, '
            'author={M{\\"u}ller, Hans and others}, year={2020}, '
            'journal={PRD}, doi={10.1234/m1}}\n'
            '@inproceedings{he2016, title={Deep Residual Learning}, '
            'author={He Kaiming and Zhang, Xiangyu and et al.}, year={2016}, '
            'booktitle={CVPR}, doi={10.1234/h1}}\n'
            '@article{planck2020, title={Planck 2018 results VI}, '
            'author={{Planck Collaboration}}, year={2020}, '
            'journal={A\\&A}, doi={10.1234/p1}}\n',
            encoding="utf-8",
        )
        resolved = [
            {
                "resolved": True,
                "input": "doi:10.1234/m1",
                "id": "doi:10.1234/m1",
                "ids": {"doi": "10.1234/m1"},
                "title": "Quantum Optics",
                "authors": ["Mueller, H.", "Schmidt, K."],
                "n_authors": 2,
                "year": 2020,
                "venue": "Physical Review D",
                "type": "journal-article",
                "registries": ["crossref"],
            },
            {
                "resolved": True,
                "input": "doi:10.1234/h1",
                "id": "doi:10.1234/h1",
                "ids": {"doi": "10.1234/h1"},
                "title": "Deep Residual Learning",
                "authors": [
                    "He, Kaiming",
                    "Zhang, Xiangyu",
                    "Ren, Shaoqing",
                    "Sun, Jian",
                ],
                "n_authors": 4,
                "year": 2016,
                "venue": "IEEE Conference on Computer Vision and Pattern "
                "Recognition",
                "type": "proceedings-article",
                "registries": ["crossref"],
            },
            {
                "resolved": True,
                "input": "doi:10.1234/p1",
                "id": "doi:10.1234/p1",
                "ids": {"doi": "10.1234/p1"},
                "title": "Planck 2018 results VI",
                "authors": ["The Planck Collaboration", "Aghanim, N."],
                "n_authors": 200,
                "year": 2020,
                "venue": "Astronomy & Astrophysics",
                "type": "journal-article",
                "registries": ["crossref"],
            },
        ]
        with unittest.mock.patch.object(
            RESOLUTION, "_resolve_many", return_value=resolved
        ):
            report = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=False)

        self.assertTrue(report["ok"], report)
        for row in report["entries"]:
            self.assertEqual(row["status"], "VERIFIED", row)
            self.assertTrue(row["first_author_match"], row)
            self.assertTrue(row["venue_match"], row)

    def test_lint_bib_uses_venue_equivalence_without_false_flags(self) -> None:
        bib = self.root / "lint.bib"
        bib.write_text(
            "@inproceedings{ok_venue, title={Neural Scaling}, "
            "author={Doe, Jane}, year={2022}, booktitle={NeurIPS}, "
            "doi={10.1234/v1}}\n"
            "@article{bad_venue, title={Stellar Winds}, "
            "author={Doe, Jane}, year={2022}, journal={Nature}, "
            "doi={10.1234/v2}}\n",
            encoding="utf-8",
        )
        resolved = [
            {
                "resolved": True,
                "input": "doi:10.1234/v1",
                "id": "doi:10.1234/v1",
                "ids": {"doi": "10.1234/v1"},
                "title": "Neural Scaling",
                "authors": ["Doe, Jane"],
                "year": 2022,
                "venue": "Advances in Neural Information Processing Systems",
                "type": "proceedings-article",
                "registries": ["crossref"],
            },
            {
                "resolved": True,
                "input": "doi:10.1234/v2",
                "id": "doi:10.1234/v2",
                "ids": {"doi": "10.1234/v2"},
                "title": "Stellar Winds",
                "authors": ["Doe, Jane"],
                "year": 2022,
                "venue": "Physical Review D",
                "type": "journal-article",
                "registries": ["crossref"],
            },
        ]
        with unittest.mock.patch.object(
            RESOLUTION, "_resolve_many", return_value=resolved
        ):
            report = BIBLIOGRAPHY.lint_bib(str(bib), verify=True)

        self.assertTrue(report["ok"], report)
        venue_issues = [
            i
            for i in report["issues"]
            if i["code"] == "registry-venue-difference"
        ]
        self.assertEqual([i["key"] for i in venue_issues], ["bad_venue"])

    def test_titleless_idless_ref_verified_only_on_strict_deterministic_match(
        self,
    ) -> None:
        bib = self.root / "astro.bib"
        bib.write_text(
            "@article{salpeter1955, author={Salpeter, E. E.}, year={1955}, "
            "journal={ApJ}, volume={121}, pages={161--167}}\n"
            "@article{wrong_year, author={Salpeter, E. E.}, year={1956}, "
            "journal={ApJ}, volume={121}, pages={161}}\n"
            "@article{wrong_page, author={Salpeter, E. E.}, year={1955}, "
            "journal={ApJ}, volume={121}, pages={999}}\n"
            "@article{no_vol_page, author={Salpeter, E. E.}, year={1955}, "
            "journal={ApJ}}\n",
            encoding="utf-8",
        )
        cr_item = _cr_work(
            "10.1086/145971",
            "The Luminosity Function and Stellar Evolution.",
            [{"family": "Salpeter", "given": "Edwin E."}],
            year=1955,
            venue="The Astrophysical Journal",
            volume="121",
            page="161",
        )
        cr_payload = {"message": {"items": [cr_item]}}

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            if "query.bibliographic=" in url:
                return 200, cr_payload
            if "/works/10.1086%2F145971" in url:
                return 200, {"message": cr_item}
            raise AssertionError(f"Unexpected URL: {url}")

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_get_json
        ):
            report = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=True)

        by_key = {row["key"]: row for row in report["entries"]}
        self.assertEqual(by_key["salpeter1955"]["status"], "FOUND")
        self.assertEqual(by_key["salpeter1955"]["id"], "doi:10.1086/145971")
        self.assertEqual(by_key["salpeter1955"]["via"], "bibliographic-search")
        self.assertTrue(by_key["salpeter1955"]["titleless_match"]["volume"])
        self.assertTrue(by_key["salpeter1955"]["titleless_match"]["page"])
        self.assertTrue(by_key["salpeter1955"]["venue_match"])
        self.assertEqual(
            by_key["salpeter1955"]["publication_status"]["state"],
            "NO_UPDATES_REPORTED",
        )
        # Strict anti-fabrication controls: no loose fuzzy matches allowed!
        self.assertEqual(by_key["wrong_year"]["status"], "UNRESOLVED")
        self.assertEqual(by_key["wrong_page"]["status"], "UNRESOLVED")
        self.assertEqual(by_key["no_vol_page"]["status"], "UNRESOLVED")

    def test_titleless_retracted_ref_preserves_status_and_no_cache_poisoning(
        self,
    ) -> None:
        bib = self.root / "retracted_titleless.bib"
        bib.write_text(
            "@article{ret1999, author={Smith, A.}, year={1999}, "
            "journal={ApJ}, volume={510}, pages={42}}\n",
            encoding="utf-8",
        )
        retraction = {
            "DOI": "10.1086/retraction-notice",
            "type": "retraction",
            "label": "Retraction",
            "source": "publisher",
            "updated": {"date-parts": [[2023, 4, 15]]},
        }
        search_item = _cr_work(
            "10.1086/306543",
            "Retracted Stellar Claim",
            [{"family": "Smith", "given": "Alice"}],
            year=1999,
            venue="The Astrophysical Journal",
            volume="510",
            page="42",
        )
        full_item = _cr_work(
            "10.1086/306543",
            "Retracted Stellar Claim",
            [{"family": "Smith", "given": "Alice"}],
            year=1999,
            venue="The Astrophysical Journal",
            volume="510",
            page="42",
            updated_by=[retraction],
        )

        def fake_retracted(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            if "query.bibliographic=" in url:
                return 200, {"message": {"items": [search_item]}}
            if "/works/10.1086%2F306543" in url:
                return 200, {"message": full_item}
            raise AssertionError(f"Unexpected URL: {url}")

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", side_effect=fake_retracted
        ):
            report = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=True)

        row = report["entries"][0]
        self.assertEqual(row["status"], "FOUND")
        self.assertEqual(row["id"], "doi:10.1086/306543")
        self.assertEqual(row["publication_status"]["state"], "RETRACTED")
        cached = SERVER._record_cache_get("doi:10.1086/306543")
        self.assertIsNotNone(cached)
        self.assertEqual(cached["publication_status"]["state"], "RETRACTED")

        # When follow-up full Crossref lookup fails, never poison record cache
        # with the UNKNOWN discovery projection.
        def fake_full_fail(url: str, **_kw: Any) -> tuple[int, Any]:
            if "query.bibliographic=" in url:
                return 200, {"message": {"items": [search_item]}}
            return 503, None

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_full_fail
            ),
            unittest.mock.patch.object(
                SERVER, "_record_cache_put"
            ) as cache_put,
        ):
            degraded = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=True)

        cache_put.assert_not_called()
        self.assertEqual(degraded["entries"][0]["status"], "FOUND")
        self.assertEqual(
            degraded["entries"][0]["publication_status"]["state"], "UNKNOWN"
        )

    def test_titleless_ambiguous_tie_and_outage_stay_unresolved(self) -> None:
        bib = self.root / "tie.bib"
        bib.write_text(
            "@article{tie, author={Smith, J.}, year={2020}, "
            "journal={ApJ}, volume={900}, pages={10}}\n",
            encoding="utf-8",
        )
        tie_payload = {
            "message": {
                "items": [
                    _cr_work(
                        "10.1086/tie1",
                        "Paper One",
                        [{"family": "Smith", "given": "Jane"}],
                        year=2020,
                        venue="The Astrophysical Journal",
                        volume="900",
                        page="10",
                    ),
                    _cr_work(
                        "10.1086/tie2",
                        "Paper Two",
                        [{"family": "Smith", "given": "John"}],
                        year=2020,
                        venue="The Astrophysical Journal",
                        volume="900",
                        page="10",
                    ),
                ]
            }
        }
        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", return_value=(200, tie_payload)
        ):
            tie_report = BIBLIOGRAPHY.verify_bib(str(bib))
        self.assertEqual(tie_report["entries"][0]["status"], "UNRESOLVED")

        with unittest.mock.patch.object(
            TRANSPORT, "_get_json", return_value=(503, None)
        ):
            outage_report = BIBLIOGRAPHY.verify_bib(str(bib))
        self.assertEqual(outage_report["entries"][0]["status"], "UNRESOLVED")

    def test_titleless_with_doi_confirms_deterministically_or_stays_probable(
        self,
    ) -> None:
        bib = self.root / "titleless_doi.bib"
        bib.write_text(
            "@article{good, author={Salpeter, E. E.}, year={1955}, "
            "journal={ApJ}, volume={121}, pages={161}, doi={10.1086/145971}}\n"
            "@article{bare, author={Salpeter, E. E.}, year={1955}, "
            "doi={10.1086/145971}}\n",
            encoding="utf-8",
        )
        pub = {
            "resolved": True,
            "input": "doi:10.1086/145971",
            "id": "doi:10.1086/145971",
            "ids": {"doi": "10.1086/145971"},
            "title": "The Luminosity Function and Stellar Evolution.",
            "authors": ["Salpeter, Edwin E."],
            "n_authors": 1,
            "year": 1955,
            "venue": "The Astrophysical Journal",
            "volume": "121",
            "pages": "161",
            "type": "journal-article",
            "registries": ["crossref"],
        }
        with unittest.mock.patch.object(
            RESOLUTION, "_resolve_many", return_value=[pub]
        ):
            report = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=False)

        by_key = {row["key"]: row for row in report["entries"]}
        self.assertEqual(by_key["good"]["status"], "VERIFIED")
        self.assertEqual(by_key["bare"]["status"], "PROBABLE")

    def test_verify_bib_batch_title_prefetch_preserves_retraction_status(
        self,
    ) -> None:
        bib = self.root / "idless.bib"
        bib.write_text(
            "@article{a, title={First Unidentified Paper}, "
            "author={Doe, Jane}, year={2021}}\n"
            "@article{b, title={Second Unidentified Paper}, "
            "author={Smith, John}, year={2022}}\n",
            encoding="utf-8",
        )
        retraction = {
            "DOI": "10.1234/ret-b",
            "type": "retraction",
            "label": "Retraction",
            "source": "publisher",
            "updated": {"date-parts": [[2024, 1, 10]]},
        }
        oa_works = [
            _oa_work(
                "W10",
                "First Unidentified Paper",
                ["Doe, Jane"],
                year=2021,
                doi="10.1234/u1",
            ),
            _oa_work(
                "W20",
                "Second Unidentified Paper",
                ["Smith, John"],
                year=2022,
                doi="10.1234/u2",
            ),
        ]
        cr_items = [
            _cr_work(
                "10.1234/u1",
                "First Unidentified Paper",
                [{"family": "Doe", "given": "Jane"}],
                year=2021,
            ),
            _cr_work(
                "10.1234/u2",
                "Second Unidentified Paper",
                [{"family": "Smith", "given": "John"}],
                year=2022,
                updated_by=[retraction],
            ),
        ]

        def fake_get_json(url: str, **_kw: Any) -> tuple[int, dict[str, Any]]:
            if "api.openalex.org/works?" in url:
                return 200, {"results": oa_works}
            if "api.crossref.org/works?" in url:
                return 200, {"message": {"items": cr_items}}
            raise AssertionError(f"Unexpected call: {url}")

        with (
            unittest.mock.patch.object(
                TRANSPORT, "_get_json", side_effect=fake_get_json
            ),
            unittest.mock.patch.object(
                DISCOVERY,
                "search_citation",
                side_effect=AssertionError("Should be satisfied by prefetch"),
            ),
        ):
            report = BIBLIOGRAPHY.verify_bib(str(bib), search_unresolved=True)

        self.assertTrue(report["ok"], report)
        by_key = {row["key"]: row for row in report["entries"]}
        self.assertEqual(by_key["a"]["status"], "FOUND")
        self.assertEqual(by_key["b"]["status"], "FOUND")
        self.assertEqual(
            by_key["b"]["publication_status"]["state"], "RETRACTED"
        )


# %%
if __name__ == "__main__":
    unittest.main()
