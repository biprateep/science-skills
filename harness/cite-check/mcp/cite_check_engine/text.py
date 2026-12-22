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
"""Pure scientific-text normalization and comparison helpers."""

# %%
import collections
from collections.abc import Callable, Sequence
import difflib
import html
import importlib
import re
from typing import Any
import unicodedata

from cite_check_engine import parsing as _engine_parsing

_STOPWORDS = set(
    """a an and are as at be been but by can could did do does for from had
has have he her his how i if in into is it its may might more most no nor not
of on one or our own same she should so some such than that the their them then
there these they this those through to too under until up upon us use used
using very via was we were what when made make makes based where which while
who whom why will with within without would you your also however here paper
show shows shown results result recent new find found given""".split()
)

_HYPHEN_TABLE = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\ufe58": "-",
        "\ufe63": "-",
        "\uff0d": "-",
    }
)

_UMLAUT_EXPAND_TABLE = str.maketrans(
    {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "Ä": "AE",
        "Ö": "OE",
        "Ü": "UE",
    }
)

_FALLBACK_TRANSLIT_TABLE = str.maketrans(
    {
        "ø": "o",
        "Ø": "O",
        "ß": "ss",
        "ẞ": "SS",
        "ł": "l",
        "Ł": "L",
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "đ": "d",
        "Đ": "D",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "TH",
        "ħ": "h",
        "Ħ": "H",
        "ı": "i",
        "İ": "I",
        "ĸ": "k",
        "ŋ": "n",
        "Ŋ": "N",
        "ŧ": "t",
        "Ŧ": "T",
    }
)

_LATEX_UMLAUT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r'\\"\s*\{?([aouAOU])\}?'), r"\1" + "\u0308"),
    (re.compile(r"\\'\s*\{?([a-zA-Z])\}?"), r"\1" + "\u0301"),
    (re.compile(r"\\`\s*\{?([a-zA-Z])\}?"), r"\1" + "\u0300"),
    (re.compile(r"\\\^\s*\{?([a-zA-Z])\}?"), r"\1" + "\u0302"),
    (re.compile(r"\\~\s*\{?([a-zA-Z])\}?"), r"\1" + "\u0303"),
    (re.compile(r"\\c\s*\{([cCsS])\}"), r"\1" + "\u0327"),
    (re.compile(r"\\v\s*\{([a-zA-Z])\}"), r"\1" + "\u030c"),
    (re.compile(r"\\u\s*\{([a-zA-Z])\}"), r"\1" + "\u0306"),
    (re.compile(r"\\H\s*\{([oOuU])\}"), r"\1" + "\u030b"),
)

_LATEX_SPECIAL_CHAR_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\{\\ss\}|\\ss(?![a-zA-Z])"), "ß"),
    (re.compile(r"\{\\o\}|\\o(?![a-zA-Z])"), "ø"),
    (re.compile(r"\{\\O\}|\\O(?![a-zA-Z])"), "Ø"),
    (re.compile(r"\{\\l\}|\\l(?![a-zA-Z])"), "ł"),
    (re.compile(r"\{\\L\}|\\L(?![a-zA-Z])"), "Ł"),
    (re.compile(r"\{\\ae\}|\\ae(?![a-zA-Z])"), "æ"),
    (re.compile(r"\{\\AE\}|\\AE(?![a-zA-Z])"), "Æ"),
    (re.compile(r"\{\\oe\}|\\oe(?![a-zA-Z])"), "œ"),
    (re.compile(r"\{\\OE\}|\\OE(?![a-zA-Z])"), "Œ"),
    (re.compile(r"\{\\aa\}|\\aa(?![a-zA-Z])"), "å"),
    (re.compile(r"\{\\AA\}|\\AA(?![a-zA-Z])"), "Å"),
    (re.compile(r"\{\\dj\}|\\dj(?![a-zA-Z])"), "đ"),
    (re.compile(r"\{\\DJ\}|\\DJ(?![a-zA-Z])"), "Đ"),
)


def _load_anyascii() -> Callable[[str], str] | None:
    """Load optional anyascii transliterator if installed."""
    try:
        mod = importlib.import_module("anyascii")
    except ImportError:
        return None
    func = getattr(mod, "anyascii", None)
    return func if callable(func) else None


_ANYASCII: Callable[[str], str] | None = _load_anyascii()


# %%
def normalize_hyphens(text: str) -> str:
    """Normalize Unicode dashes and hyphens to ASCII '-'.

    Args:
        text: Input string.

    Returns:
        String with Unicode dashes replaced by ASCII '-'.
    """
    return (text or "").translate(_HYPHEN_TABLE)


def _decode_latex_accents(text: str) -> str:
    """Convert common BibTeX/LaTeX diacritic escapes to NFC Unicode."""
    if not text or "\\" not in text:
        return text or ""
    out = text
    for pattern, repl in _LATEX_SPECIAL_CHAR_PATTERNS:
        out = pattern.sub(repl, out)
    for pattern, repl in _LATEX_UMLAUT_PATTERNS:
        out = pattern.sub(repl, out)
    return unicodedata.normalize("NFC", out)


def expand_umlauts(text: str) -> str:
    """Expand German umlauts (ä->ae, ö->oe, ü->ue) deterministically.

    Args:
        text: Input string (precomposed or decomposed Unicode).

    Returns:
        String with German umlauts expanded to ASCII digraphs.
    """
    if not text:
        return ""
    return unicodedata.normalize("NFC", text).translate(_UMLAUT_EXPAND_TABLE)


def transliterate_ascii(text: str) -> str:
    """Transliterate Unicode text to deterministic ASCII.

    Uses optional ``anyascii`` when installed, and otherwise applies an
    explicit pure-Python transliteration table for characters NFKD does not
    decompose (e.g., ``ø``, ``ß``, ``ł``, ``æ``, ``œ``) followed by NFKD
    diacritic stripping.

    Args:
        text: Input string.

    Returns:
        ASCII-only transliterated string.
    """
    if not text:
        return ""
    cleaned = normalize_hyphens(text)
    if _ANYASCII is not None:
        return _ANYASCII(cleaned)
    mapped = unicodedata.normalize("NFC", cleaned).translate(
        _FALLBACK_TRANSLIT_TABLE
    )
    return (
        unicodedata.normalize("NFKD", mapped)
        .encode("ascii", "ignore")
        .decode("ascii")
    )


def _ascii(s: str) -> str:
    """Convert string to ASCII, preserving existing internal API."""
    return transliterate_ascii(s or "")


def _strip_latex(s: str) -> str:
    """Strip LaTeX commands and grouping characters from a string."""
    s = _decode_latex_accents(s or "")
    s = re.sub(r"\\[a-zA-Z]+\*?\s*(?:\[[^\]]*\])?", " ", s)
    return (
        s.replace("{", "").replace("}", "").replace("$", "").replace("~", " ")
    )


def _norm_title(s: str) -> str:
    """Normalize a title to lowercase alphanumeric ASCII words."""
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = _ascii(_strip_latex(s)).lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _title_sim(a: str, b: str) -> float:
    """Compute normalized title similarity in [0, 1].

    Uses sequence ratio, or token containment for titles that merely reorder or
    extend each other (e.g., a Crossref title+subtitle against a one-line
    title).

    Args:
        a: First title string.
        b: Second title string.

    Returns:
        Similarity score rounded to 3 decimal places.
    """
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return 0.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    lo, hi = min(len(ta), len(tb)), max(len(ta), len(tb))
    if lo >= 4:
        ratio = max(ratio, 0.97 * (len(ta & tb) / lo) * (lo / hi) ** 0.35)
    return round(ratio, 3)


_GREEK_CHAR_MAP: dict[str, str] = {
    "α": "alpha",
    "Α": "alpha",
    "β": "beta",
    "Β": "beta",
    "γ": "gamma",
    "Γ": "gamma",
    "δ": "delta",
    "Δ": "delta",
    "ε": "epsilon",
    "ϵ": "epsilon",
    "Ε": "epsilon",
    "ζ": "zeta",
    "Ζ": "zeta",
    "η": "eta",
    "Η": "eta",
    "θ": "theta",
    "ϑ": "theta",
    "Θ": "theta",
    "ι": "iota",
    "κ": "kappa",
    "Κ": "kappa",
    "λ": "lambda",
    "Λ": "lambda",
    "μ": "mu",
    "µ": "mu",
    "Μ": "mu",
    "ν": "nu",
    "ξ": "xi",
    "Ξ": "xi",
    "π": "pi",
    "Π": "pi",
    "ρ": "rho",
    "Ρ": "rho",
    "σ": "sigma",
    "ς": "sigma",
    "Σ": "sigma",
    "τ": "tau",
    "Τ": "tau",
    "υ": "upsilon",
    "φ": "phi",
    "ϕ": "phi",
    "Φ": "phi",
    "χ": "chi",
    "Χ": "chi",
    "ψ": "psi",
    "Ψ": "psi",
    "ω": "omega",
    "Ω": "omega",
}

_GREEK_CHAR_RE = re.compile(
    f"[{''.join(re.escape(ch) for ch in _GREEK_CHAR_MAP)}]"
)

_GREEK_LATEX_VARIANT_MAP: dict[str, str] = {
    "varepsilon": "epsilon",
    "vartheta": "theta",
    "varpi": "pi",
    "varrho": "rho",
    "varsigma": "sigma",
    "varphi": "phi",
}

_GREEK_LATEX_RE = re.compile(
    r"\\(alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|"
    r"iota|kappa|lambda|mu|nu|xi|pi|varpi|rho|varrho|sigma|varsigma|tau|"
    r"upsilon|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|"
    r"Upsilon|Phi|Psi|Omega)(?![A-Za-z])"
)

_UK_TO_US_EXACT: dict[str, str] = {
    "ageing": "aging",
    "aluminium": "aluminum",
    "anaemia": "anemia",
    "anaemic": "anemic",
    "anaesthesia": "anesthesia",
    "anaesthetic": "anesthetic",
    "analogue": "analog",
    "analogues": "analogs",
    "artefact": "artifact",
    "artefacts": "artifacts",
    "cancelled": "canceled",
    "cancelling": "canceling",
    "catalogue": "catalog",
    "catalogues": "catalogs",
    "centre": "center",
    "centred": "centered",
    "centres": "centers",
    "centring": "centering",
    "defence": "defense",
    "dialogue": "dialog",
    "dialogues": "dialogs",
    "diarrhoea": "diarrhea",
    "disulphide": "disulfide",
    "enquiries": "inquiries",
    "enquiry": "inquiry",
    "fibre": "fiber",
    "fibres": "fibers",
    "foetal": "fetal",
    "foetus": "fetus",
    "foetuses": "fetuses",
    "fulfil": "fulfill",
    "fulfilment": "fulfillment",
    "grey": "gray",
    "haematology": "hematology",
    "haematopoietic": "hematopoietic",
    "haemoglobin": "hemoglobin",
    "haemolysis": "hemolysis",
    "haemolytic": "hemolytic",
    "haemorrhage": "hemorrhage",
    "haemorrhagic": "hemorrhagic",
    "homologue": "homolog",
    "homologues": "homologs",
    "ischaemia": "ischemia",
    "ischaemic": "ischemic",
    "labelled": "labeled",
    "labelling": "labeling",
    "leukaemia": "leukemia",
    "leukaemic": "leukemic",
    "licence": "license",
    "litre": "liter",
    "litres": "liters",
    "manoeuvre": "maneuver",
    "manoeuvres": "maneuvers",
    "metre": "meter",
    "metres": "meters",
    "modelled": "modeled",
    "modeller": "modeler",
    "modellers": "modelers",
    "modelling": "modeling",
    "neurone": "neuron",
    "neurones": "neurons",
    "odour": "odor",
    "odours": "odors",
    "oedema": "edema",
    "oesophageal": "esophageal",
    "oesophagus": "esophagus",
    "oestrogen": "estrogen",
    "oestrogens": "estrogens",
    "offence": "offense",
    "orthologue": "ortholog",
    "orthologues": "orthologs",
    "paediatric": "pediatric",
    "paediatrics": "pediatrics",
    "palaeontology": "paleontology",
    "paralogue": "paralog",
    "paralogues": "paralogs",
    "practise": "practice",
    "practised": "practiced",
    "practising": "practicing",
    "pretence": "pretense",
    "programme": "program",
    "programmes": "programs",
    "sceptical": "skeptical",
    "signalled": "signaled",
    "signalling": "signaling",
    "skilful": "skillful",
    "sulphate": "sulfate",
    "sulphates": "sulfates",
    "sulphide": "sulfide",
    "sulphides": "sulfides",
    "sulphur": "sulfur",
    "theatre": "theater",
    "travelled": "traveled",
    "travelling": "traveling",
    "tumourigenesis": "tumorigenesis",
    "tumourigenic": "tumorigenic",
}

_UK_OUR_EXCEPTIONS = frozenset(
    {
        "amour",
        "contour",
        "detour",
        "devour",
        "scour",
        "troubadour",
        "velour",
    }
)

_UK_OUR_SUFFIXES: tuple[str, ...] = (
    "hood",
    "able",
    "less",
    "ing",
    "ful",
    "ite",
    "ism",
    "ist",
    "ed",
    "al",
    "s",
    "",
)

_UK_ISE_EXCEPTIONS = frozenset(
    {
        "advise",
        "apprise",
        "arise",
        "chastise",
        "circumcise",
        "comprise",
        "compromise",
        "cruise",
        "demise",
        "despise",
        "devise",
        "disguise",
        "enterprise",
        "excise",
        "exercise",
        "expertise",
        "franchise",
        "guise",
        "improvise",
        "incise",
        "merchandise",
        "noise",
        "otherwise",
        "paradise",
        "poise",
        "praise",
        "precise",
        "premise",
        "prise",
        "promise",
        "raise",
        "revise",
        "rise",
        "supervise",
        "surprise",
        "televise",
        "treatise",
        "wise",
    }
)

_UK_ISE_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("isations", "izations"),
    ("isation", "ization"),
    ("ising", "izing"),
    ("isers", "izers"),
    ("ised", "ized"),
    ("ises", "izes"),
    ("iser", "izer"),
    ("ise", "ize"),
)

_UK_YSE_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("ysing", "yzing"),
    ("ysers", "yzers"),
    ("ysed", "yzed"),
    ("yses", "yzes"),
    ("yser", "yzer"),
    ("yse", "yze"),
)

_TITLE_STOPWORDS = frozenset(
    """a an and are as at be been by for from in into is it its of on or
    our over that the their these this those through to toward towards
    under upon using via was were with within without""".split()
)


def _fold_greek(text: str) -> str:
    """Replace Unicode and LaTeX Greek letters with hyphen-delimited names."""
    if not text:
        return ""

    def _replace_latex(match: re.Match[str]) -> str:
        raw_name = match.group(1)
        name = _GREEK_LATEX_VARIANT_MAP.get(raw_name, raw_name.lower())
        start, end = match.span()
        prev_ch = text[start - 1] if start > 0 else ""
        next_ch = text[end] if end < len(text) else ""
        prefix = "-" if (prev_ch.isalnum() or prev_ch == "$") else ""
        suffix = "-" if next_ch.isalnum() else ""
        return f"{prefix}{name}{suffix}"

    out = _GREEK_LATEX_RE.sub(_replace_latex, text)

    def _replace_unicode(match: re.Match[str]) -> str:
        name = _GREEK_CHAR_MAP[match.group(0)]
        start, end = match.span()
        prev_ch = out[start - 1] if start > 0 else ""
        next_ch = out[end] if end < len(out) else ""
        prefix = "-" if prev_ch.isalnum() else ""
        suffix = "-" if next_ch.isalnum() else ""
        return f"{prefix}{name}{suffix}"

    return _GREEK_CHAR_RE.sub(_replace_unicode, out)


def _normalize_uk_us(word: str) -> str:
    """Fold common UK scientific spelling variants to US equivalents."""
    if not word:
        return ""
    exact = _UK_TO_US_EXACT.get(word)
    if exact is not None:
        return exact
    if "our" in word:
        for suf in _UK_OUR_SUFFIXES:
            target = f"our{suf}"
            if word.endswith(target):
                stem = word[: len(word) - len(suf)]
                if len(stem) >= 6 and stem not in _UK_OUR_EXCEPTIONS:
                    return f"{stem[:-3]}or{suf}"
    for uk_suf, us_suf in _UK_ISE_SUFFIXES:
        if word.endswith(uk_suf):
            base = f"{word[: -len(uk_suf)]}ise"
            if len(base) >= 6 and base not in _UK_ISE_EXCEPTIONS:
                return f"{word[: -len(uk_suf)]}{us_suf}"
    for uk_suf, us_suf in _UK_YSE_SUFFIXES:
        if word.endswith(uk_suf):
            base = f"{word[: -len(uk_suf)]}yse"
            if len(base) >= 7:
                return f"{word[: -len(uk_suf)]}{us_suf}"
    return word


def _title_raw_tokens(title: str) -> list[str]:
    """Normalize a title to lowercase ASCII tokens preserving word order."""
    raw = html.unescape(re.sub(r"<[^>]+>", " ", title or ""))
    raw = _fold_greek(raw)
    raw = re.sub(r"\\times(?![A-Za-z])", "x", raw)
    raw = raw.replace("\u00d7", "x")
    raw = raw.replace(r"\&", " and ").replace("&", " and ")
    raw = _strip_latex(raw)
    raw = _ascii(raw).lower()
    raw = re.sub(r"['\u2019]s\b", "", raw)
    raw = re.sub(r"[^a-z0-9]+", " ", raw)
    return raw.split()


def _norm_title_token(token: str) -> str:
    """Fold UK/US spelling and conservative suffixes for a title token."""
    return _stem(_normalize_uk_us(token))


def _cancel_adjacent_compounds(
    source_tokens: Sequence[str],
    diff_source: set[str],
    diff_target: set[str],
) -> None:
    """Cancel hyphen/space compound splits like pre-training vs pretraining."""
    n_tokens = len(source_tokens)
    for span_len in (2, 3):
        for idx in range(n_tokens - span_len + 1):
            piece = source_tokens[idx : idx + span_len]
            joined = _norm_title_token("".join(piece))
            if joined in diff_target:
                diff_target.discard(joined)
                for part in piece:
                    if part not in _TITLE_STOPWORDS:
                        diff_source.discard(_norm_title_token(part))


def title_word_mismatch(title_a: str, title_b: str) -> dict[str, Any]:
    """Detect symmetric content-word substitutions between two paper titles.

    Character-level similarity (``SequenceMatcher``) often exceeds 0.95 when a
    long title has one substantive word replaced. This detector returns
    ``mismatch=True`` only when both titles contain unmatched content words
    after normalization, UK/US spelling folding, conservative stemming, and
    hyphen/space compound reconciliation. Subtitle omissions, punctuation,
    casing, LaTeX braces, and UK/US spelling variants yield ``mismatch=False``.

    Args:
        title_a: First title string.
        title_b: Second title string.

    Returns:
        Dict with ``mismatch`` (bool), ``only_a`` (sorted unmatched content
        words from ``title_a``), and ``only_b`` (sorted unmatched content
        words from ``title_b``).
    """
    raw_a = _title_raw_tokens(title_a)
    raw_b = _title_raw_tokens(title_b)
    words_a = {
        _norm_title_token(tok) for tok in raw_a if tok not in _TITLE_STOPWORDS
    }
    words_b = {
        _norm_title_token(tok) for tok in raw_b if tok not in _TITLE_STOPWORDS
    }
    if not words_a or not words_b:
        return {"mismatch": False, "only_a": [], "only_b": []}

    diff_a = words_a - words_b
    diff_b = words_b - words_a
    if diff_a and diff_b:
        _cancel_adjacent_compounds(raw_a, diff_a, diff_b)
        _cancel_adjacent_compounds(raw_b, diff_b, diff_a)

    only_a = sorted(diff_a)
    only_b = sorted(diff_b)
    return {
        "mismatch": bool(only_a and only_b),
        "only_a": only_a,
        "only_b": only_b,
    }


# %%
_PARTICLES = {
    "da",
    "de",
    "del",
    "della",
    "der",
    "di",
    "du",
    "la",
    "le",
    "van",
    "von",
    "den",
    "ter",
    "af",
}

_COLLAB = re.compile(r"\b(collaboration|consortium|team|group|survey)\b", re.I)

_ORG_RE = re.compile(
    r"\b("
    r"collaboration|consortium|team|group|survey|project|committee|"
    r"working\s+group|task\s+force|institute|laboratory|laboratories|"
    r"observatory|agency|university|center|centre|association|society|"
    r"foundation|corporation|initiative|network|alliance|partnership|"
    r"federation|community|collective|commission|council|department|"
    r"ministry|organization|organisation|labs|inc|llc|ltd|"
    r"openai|deepmind|anthropic|google\s+deepmind|meta\s+ai|microsoft|"
    r"nvidia"
    r")\b",
    re.I,
)

# Case-sensitive institutional acronyms so surnames like "Doe" or "Who" are
# never misclassified as organizations.
_ORG_ACRONYM_RE = re.compile(
    r"\b(?:NASA|ESA|CERN|NIST|NOAA|IEEE|ACM|WHO|CDC|NIH|NSF|DOE|DARPA)\b"
)

_ORG_GENERIC_TOKENS = frozenset(
    {
        "the",
        "and",
        "of",
        "for",
        "in",
        "on",
        "collaboration",
        "consortium",
        "team",
        "group",
        "survey",
        "project",
        "scientific",
        "research",
        "international",
        "working",
        "committee",
        "institute",
        "laboratory",
        "laboratories",
        "observatory",
        "agency",
        "center",
        "centre",
        "association",
        "society",
        "foundation",
        "corporation",
        "organization",
        "organisation",
        "labs",
        "inc",
        "llc",
        "ltd",
    }
)

_NAME_SUFFIXES = frozenset(
    {
        "jr",
        "sr",
        "ii",
        "iii",
        "iv",
        "v",
        "phd",
        "md",
        "esq",
        "dds",
        "dphil",
        "mph",
        "mba",
        "rn",
    }
)

_ETAL_EXACT_RE = re.compile(
    r"^(?:et\s+al\.?|others|\.{3}|\u2026)$", re.IGNORECASE
)
_ETAL_TRAILING_RE = re.compile(
    r"^(.+?)[,\s]+(?:et\s+al\.?|and\s+others)$", re.IGNORECASE
)


def _fold_alnum(text: str) -> str:
    """Reduce text to lowercase ASCII alphanumeric tokens with single spaces."""
    ascii_str = transliterate_ascii(text)
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", ascii_str.casefold())
    return re.sub(r"\s+", " ", cleaned).strip()


def _fold_compact(text: str) -> str:
    """Reduce text to lowercase ASCII alphanumeric characters only."""
    return re.sub(r"[^a-z0-9]+", "", transliterate_ascii(text).casefold())


def names_equal_folded(a: str, b: str) -> bool:
    """Check whether two name strings match after diacritic/umlaut folding.

    Handles standard diacritic stripping (``ü`` -> ``u``), explicit
    transliteration (``ø`` -> ``o``, ``ß`` -> ``ss``, ``ł`` -> ``l``,
    ``æ`` -> ``ae``, ``œ`` -> ``oe``), and German umlaut expansion
    (``ü`` -> ``ue``, ``ä`` -> ``ae``, ``ö`` -> ``oe``) so ``Müller`` matches
    both ``Muller`` and ``Mueller``.

    Args:
        a: First name string.
        b: Second name string.

    Returns:
        True if both strings are non-empty and match after normalization.
    """
    ca = _strip_latex(html.unescape(a or "")).strip()
    cb = _strip_latex(html.unescape(b or "")).strip()
    if not ca or not cb:
        return False
    if _fold_alnum(ca) == _fold_alnum(cb):
        return True
    if _fold_alnum(expand_umlauts(ca)) == _fold_alnum(expand_umlauts(cb)):
        return True
    return False


def _strip_name_suffixes(text: str) -> str:
    """Remove trailing generational and academic suffixes from a name."""
    if not text:
        return ""
    parts = text.split()
    while len(parts) > 1:
        token = re.sub(r"[.,;]+", "", parts[-1]).lower()
        if token in _NAME_SUFFIXES:
            parts.pop()
        else:
            break
    return " ".join(parts).rstrip(", ")


def _is_suffix_only(text: str) -> bool:
    """Return True if text consists solely of generational/academic suffixes."""
    tokens = [re.sub(r"[.,;]+", "", t).lower() for t in text.split() if t]
    return bool(tokens) and all(t in _NAME_SUFFIXES for t in tokens)


def parse_author_name(raw: str) -> dict[str, str]:
    """Parse an author string into structured name components.

    Supports ``Family, Given``, ``Family, Jr., Given``, ``Given Family``,
    nobiliary particles (``van der Waals``), generational/academic suffixes
    (``Jr``, ``Sr``, ``II``, ``III``, ``IV``, ``PhD``, ``MD``), ``et al.`` /
    ``others`` wildcards, and organization/consortium names.

    Args:
        raw: Raw author name string.

    Returns:
        Dict with keys ``surname``, ``given``, ``kind`` (``"person"``,
        ``"organization"``, or ``"etal"``), and ``raw``.
    """
    cleaned = _strip_latex(html.unescape(raw or ""))
    cleaned = normalize_hyphens(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;")
    if not cleaned:
        return {"surname": "", "given": "", "kind": "person", "raw": raw or ""}
    if _ETAL_EXACT_RE.match(cleaned):
        return {
            "surname": "et al.",
            "given": "",
            "kind": "etal",
            "raw": raw or "",
        }
    if _ORG_RE.search(cleaned) or _ORG_ACRONYM_RE.search(cleaned):
        return {
            "surname": cleaned,
            "given": "",
            "kind": "organization",
            "raw": raw or "",
        }

    if "," in cleaned:
        comma_parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        if len(comma_parts) >= 3 and _is_suffix_only(comma_parts[1]):
            # BibTeX "von Last, Jr., First" form.
            surname = _strip_name_suffixes(comma_parts[0])
            given = _strip_name_suffixes(" ".join(comma_parts[2:]))
        elif len(comma_parts) >= 2 and _is_suffix_only(comma_parts[-1]):
            # "Jane Doe, PhD" or "John Smith, Jr." form.
            person_text = ", ".join(comma_parts[:-1])
            if "," in person_text:
                sub = [p.strip() for p in person_text.split(",", 1)]
                surname = _strip_name_suffixes(sub[0])
                given = _strip_name_suffixes(sub[1])
            else:
                return parse_author_name(person_text)
        elif len(comma_parts) >= 2:
            surname = _strip_name_suffixes(comma_parts[0])
            given = _strip_name_suffixes(" ".join(comma_parts[1:]))
        else:
            surname = _strip_name_suffixes(comma_parts[0])
            given = ""
        return {
            "surname": surname,
            "given": given,
            "kind": "person",
            "raw": raw or "",
        }

    stripped = _strip_name_suffixes(cleaned)
    tokens = stripped.split()
    if len(tokens) == 1:
        return {
            "surname": tokens[0],
            "given": "",
            "kind": "person",
            "raw": raw or "",
        }
    fam_idx = len(tokens) - 1
    while fam_idx > 0 and tokens[fam_idx - 1].lower() in _PARTICLES:
        fam_idx -= 1
    surname = " ".join(tokens[fam_idx:])
    given = " ".join(tokens[:fam_idx])
    return {
        "surname": surname,
        "given": given,
        "kind": "person",
        "raw": raw or "",
    }


def _surname(name: str) -> str:
    """Return comparable lowercase surname token for an author string.

    ``'Vaswani, Ashish'``, ``'Ashish Vaswani'``, ``'{Planck Collaboration}'``,
    and ``'van der Waals, J.'`` each reduce to a compact lowercase ASCII key.

    Args:
        name: Author name string in any common bibliographic format.

    Returns:
        Compact lowercase ASCII surname token.
    """
    parsed = parse_author_name(name)
    if parsed["kind"] == "etal" or not parsed["surname"]:
        return ""
    if parsed["kind"] == "organization":
        words = [
            w
            for w in re.split(r"\s+", parsed["surname"])
            if w
            and not _COLLAB.match(w)
            and w.lower() not in ("the", "scientific", "and")
        ]
        return re.sub(
            r"[^a-z]", "", transliterate_ascii("".join(words)).lower()
        )
    return re.sub(
        r"[^a-z]", "", transliterate_ascii(parsed["surname"]).lower()
    )


def _split_bib_authors(field: str) -> list[str]:
    """Split a BibTeX author field on top-level ``and`` separators.

    Preserves ``and`` inside braced corporate author names such as
    ``{LIGO Scientific Collaboration and Virgo Collaboration}``.

    Args:
        field: Raw BibTeX ``author`` field value.

    Returns:
        List of stripped author strings.
    """
    text = (field or "").replace("\n", " ").strip()
    if not text:
        return []
    parts: list[str] = []
    depth = 0
    start = 0
    idx = 0
    length = len(text)
    while idx < length:
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth == 0:
            match = re.match(r"\s+and\s+", text[idx:], flags=re.IGNORECASE)
            if match:
                piece = text[start:idx].strip(" {}")
                if piece:
                    parts.append(piece)
                idx += match.end()
                start = idx
                continue
        idx += 1
    tail = text[start:].strip(" {}")
    if tail:
        parts.append(tail)
    return parts


def _surnames_match(name_a: str, name_b: str) -> bool:
    """Compare two surname strings with umlaut and hyphen-collapse support."""
    if not name_a or not name_b:
        return False
    if names_equal_folded(name_a, name_b):
        return True
    if _fold_compact(name_a) == _fold_compact(name_b):
        return True
    return _fold_compact(expand_umlauts(name_a)) == _fold_compact(
        expand_umlauts(name_b)
    )


def _given_chunks(given: str) -> list[str]:
    """Split a given-name string into comparable chunks.

    Handles periods, hyphens, and compact initials:
    ``'J.K.'`` -> ``['J', 'K']``, ``'Joanne K'`` -> ``['Joanne', 'K']``,
    ``'Hans-Peter'`` -> ``['Hans', 'Peter']``.
    """
    cleaned = normalize_hyphens(given or "").strip()
    if not cleaned:
        return []
    raw_chunks = [c for c in re.split(r"[\s.\-]+", cleaned) if c]
    chunks: list[str] = []
    for chunk in raw_chunks:
        # Split compact all-caps initials like "JK" or "JKR".
        if len(chunk) in (2, 3) and chunk.isalpha() and chunk.isupper():
            chunks.extend(list(chunk))
        else:
            chunks.append(chunk)
    return chunks


def _given_chunk_match(
    chunk_a: str, chunk_b: str, *, allow_prefix: bool = True
) -> bool:
    """Determine if two given-name chunks are compatible."""
    na = _fold_compact(chunk_a)
    nb = _fold_compact(chunk_b)
    if not na or not nb:
        return False
    if len(na) == 1:
        return nb.startswith(na)
    if len(nb) == 1:
        return na.startswith(nb)
    if _surnames_match(chunk_a, chunk_b):
        return True
    if allow_prefix and len(na) >= 3 and len(nb) >= 3:
        if na.startswith(nb) or nb.startswith(na):
            return True
    return False


def _givens_match(
    given_a: str, given_b: str, *, allow_prefix: bool = True
) -> bool:
    """Determine if two given-name strings are compatible.

    Supports missing given names, initial-to-name chunks (``J.K.`` vs
    ``Joanne K``), hyphen-collapsed names (``Xue-Mei`` vs ``Xuemei``),
    umlaut expansion, and reordered multi-part given names.
    """
    if not given_a or not given_b:
        return True
    if _surnames_match(given_a, given_b):
        return True
    chunks_a = _given_chunks(given_a)
    chunks_b = _given_chunks(given_b)
    if not chunks_a or not chunks_b:
        return True
    # Hyphen-collapsed joined form ("Xue-Mei" <-> "Xuemei").
    if _surnames_match("".join(chunks_a), "".join(chunks_b)):
        return True
    # Positional chunk matching (handles omitted middle initials).
    if all(
        _given_chunk_match(ca, cb, allow_prefix=allow_prefix)
        for ca, cb in zip(chunks_a, chunks_b, strict=False)
    ):
        return True
    # Order-independent fallback when both sides have the same chunk count.
    if len(chunks_a) == len(chunks_b) and len(chunks_a) > 1:
        used: set[int] = set()
        for ca in chunks_a:
            matched_idx = next(
                (
                    idx
                    for idx, cb in enumerate(chunks_b)
                    if idx not in used
                    and _given_chunk_match(ca, cb, allow_prefix=allow_prefix)
                ),
                None,
            )
            if matched_idx is None:
                return False
            used.add(matched_idx)
        return True
    return False


def _token_f1(tokens_a: Sequence[str], tokens_b: Sequence[str]) -> float:
    """Compute multiset token F1 score in [0.0, 1.0]."""
    if not tokens_a and not tokens_b:
        return 1.0
    if not tokens_a or not tokens_b:
        return 0.0
    common = collections.Counter(tokens_a) & collections.Counter(tokens_b)
    overlap = sum(common.values())
    if overlap == 0:
        return 0.0
    precision = overlap / len(tokens_a)
    recall = overlap / len(tokens_b)
    return (2.0 * precision * recall) / (precision + recall)


def _org_tokens(text: str) -> tuple[list[str], list[str]]:
    """Return (all_tokens_without_articles, core_non_generic_tokens)."""
    norm = _fold_alnum(text)
    all_toks = [t for t in norm.split() if t not in {"the", "and", "of", "for"}]
    core = [t for t in all_toks if t not in _ORG_GENERIC_TOKENS]
    return all_toks, core


def _organizations_match(
    name_a: str, name_b: str, *, threshold: float = 0.75
) -> bool:
    """Compare two organization/consortium names via token-F1 and core check."""
    toks_a, core_a = _org_tokens(name_a)
    toks_b, core_b = _org_tokens(name_b)
    if not toks_a or not toks_b:
        return False
    if core_a and core_b:
        if core_a == core_b:
            return True
        if not (set(core_a) & set(core_b)):
            return False
        if _token_f1(core_a, core_b) >= threshold:
            return True
    return _token_f1(toks_a, toks_b) >= threshold


def _compound_surname_match(
    given_flat: str,
    surname_flat: str,
    other_given: str,
    other_surname: str,
) -> bool:
    """Re-split an un-comma'd name to match a multi-part surname."""
    if not given_flat or not surname_flat or not other_surname:
        return False
    tokens = f"{given_flat} {surname_flat}".split()
    other_hyphen_parts = [
        part
        for part in re.split(r"[\s\-]+", normalize_hyphens(other_surname))
        if part
    ]
    k_candidates = {len(other_surname.split()), len(other_hyphen_parts)}
    for k in sorted(k_candidates):
        if k < 2 or len(tokens) < k + 1:
            continue
        cand_surname = " ".join(tokens[-k:])
        cand_given = " ".join(tokens[:-k])
        if _surnames_match(cand_surname, other_surname) and _givens_match(
            cand_given, other_given
        ):
            return True
    return False


def _parsed_authors_match(
    a: dict[str, str], b: dict[str, str]
) -> bool:
    """Compare two parsed author records."""
    if a["kind"] == "etal" or b["kind"] == "etal":
        return False
    if not a["surname"] or not b["surname"]:
        return False

    if a["kind"] == "organization" or b["kind"] == "organization":
        if a["kind"] == "organization" and b["kind"] == "organization":
            return _organizations_match(a["surname"], b["surname"])
        # Allow a single-token consortium hint (e.g. "Planck") to match
        # "Planck Collaboration" when the core token matches exactly.
        org = a if a["kind"] == "organization" else b
        other = b if a["kind"] == "organization" else a
        if other["given"]:
            return False
        _, org_core = _org_tokens(org["surname"])
        other_core = _fold_alnum(other["surname"]).split()
        return bool(org_core) and org_core == other_core

    sa, ga = a["surname"], a["given"]
    sb, gb = b["surname"], b["given"]

    # Standard person comparison.
    if _surnames_match(sa, sb) and _givens_match(ga, gb):
        return True

    # East-Asian surname/given-name swap tolerance ("He Kaiming" <->
    # "Kaiming He" or "He, Kaiming" or "He, K."). Disallow nickname-prefix
    # matching in swapped mode so "John Smith" never matches "Smith Johnson".
    if sa and ga and sb and gb:
        if _surnames_match(ga, sb) and (
            _surnames_match(sa, gb)
            or _givens_match(sa, gb, allow_prefix=False)
        ):
            return True
        if _surnames_match(sa, gb) and (
            _surnames_match(ga, sb)
            or _givens_match(ga, sb, allow_prefix=False)
        ):
            return True

    # Compound-surname boundary re-split when one side has a multi-part
    # surname (e.g. "Mohammed Ali, Awrad E.") and the other side was parsed
    # without a comma ("Awrad Mohammed Ali").
    if _compound_surname_match(ga, sa, gb, sb) or _compound_surname_match(
        gb, sb, ga, sa
    ):
        return True

    # Display-name fallback for differing particle splits
    # (e.g. "Andreas" + "van Bommel" vs "Andreas van" + "Bommel").
    if ga and gb and _surnames_match(f"{ga} {sa}", f"{gb} {sb}"):
        return True

    return False


def authors_match(author_a: str, author_b: str) -> bool:
    """Determine whether two single author strings refer to the same author.

    Handles diacritics and umlauts (``Müller`` matches ``Muller`` and
    ``Mueller``), ``ø``/``ß``/``ł``/``æ``/``œ``, generational/academic
    suffixes, East-Asian surname/given-name swaps, hyphen-collapsed names
    (``Xue-Mei`` <-> ``Xuemei``), initial-to-name chunks (``J.K.`` <->
    ``Joanne K``), and consortium/organization token-F1.

    Args:
        author_a: First author name string.
        author_b: Second author name string.

    Returns:
        True if the two author strings match deterministically.
    """
    return _parsed_authors_match(
        parse_author_name(author_a), parse_author_name(author_b)
    )


def _expand_etal_list(authors: Sequence[str]) -> list[dict[str, str]]:
    """Parse an author sequence, splitting attached trailing 'et al.' tokens."""
    out: list[dict[str, str]] = []
    for raw in authors or []:
        text = (raw or "").strip()
        if not text:
            continue
        trailing = _ETAL_TRAILING_RE.match(text)
        if trailing:
            head = trailing.group(1).strip(" ,;")
            if head:
                out.append(parse_author_name(head))
            out.append(
                {"surname": "et al.", "given": "", "kind": "etal", "raw": raw}
            )
            continue
        parsed = parse_author_name(text)
        if parsed["surname"]:
            out.append(parsed)
    return out


def _match_author_sequence(
    parsed_a: list[dict[str, str]],
    parsed_b: list[dict[str, str]],
    *,
    reg_truncated: bool = False,
) -> tuple[int, int, bool]:
    """Compare two parsed person sequences, supporting trailing & middle et al.

    Returns:
        Tuple of ``(matched_count, compared_count, has_etal)``.
    """
    etal_a = [i for i, item in enumerate(parsed_a) if item["kind"] == "etal"]
    etal_b = [i for i, item in enumerate(parsed_b) if item["kind"] == "etal"]
    has_etal = bool(etal_a or etal_b)

    # Normalize so the list with et al. (if only one has it) is `pattern`.
    if etal_b and not etal_a:
        parsed_a, parsed_b = parsed_b, parsed_a
        etal_a, etal_b = etal_b, etal_a
        reg_truncated = False

    if not has_etal:
        overlap = [
            _parsed_authors_match(a, b)
            for a, b in zip(parsed_a, parsed_b, strict=False)
        ]
        matched = sum(overlap)
        if reg_truncated and len(parsed_a) > len(parsed_b):
            total = len(parsed_b)
        else:
            total = max(len(parsed_a), len(parsed_b))
        return matched, total, False

    # Abbreviated list with et al. wildcard(s) in parsed_a.
    first_etal = etal_a[0]
    last_etal = etal_a[-1]
    head_a = [item for item in parsed_a[:first_etal] if item["kind"] != "etal"]
    tail_a = [
        item for item in parsed_a[last_etal + 1 :] if item["kind"] != "etal"
    ]
    target_b = [item for item in parsed_b if item["kind"] != "etal"]

    if not head_a and not tail_a:
        return 0, 0, True

    matched = 0
    total = 0

    # Compare head authors aligned from the start.
    for idx, author_a in enumerate(head_a):
        total += 1
        if idx < len(target_b) and _parsed_authors_match(
            author_a, target_b[idx]
        ):
            matched += 1

    # Compare tail authors aligned from the end (middle et al. wildcard).
    if tail_a and not reg_truncated:
        remaining_b = target_b[len(head_a) :]
        for idx, author_a in enumerate(reversed(tail_a)):
            total += 1
            b_idx = len(remaining_b) - 1 - idx
            if b_idx >= 0 and _parsed_authors_match(
                author_a, remaining_b[b_idx]
            ):
                matched += 1

    return matched, total, True


def author_lists_match(
    bib_authors: Sequence[str],
    reg_authors: Sequence[str],
    *,
    threshold: float = 0.9,
    reg_truncated: bool = False,
) -> dict[str, Any]:
    """Compare two full author lists deterministically.

    Supports trailing and middle ``et al.`` / ``others`` wildcards,
    organization/consortium token-F1 matching, and rich person-name matching.

    Args:
        bib_authors: Author list from the bibliography entry.
        reg_authors: Author list from the registry record.
        threshold: Minimum matched fraction (in ``[0, 1]``) for ``match=True``.
        reg_truncated: True when ``reg_authors`` is a truncated prefix of the
            registry's full author list (e.g., capped at 12 authors).

    Returns:
        Dict with keys ``match``, ``first``, ``any``, ``mismatch_fraction``,
        ``matched_count``, ``compared_count``, ``has_etal``, and
        ``has_organization``.
    """
    parsed_a = _expand_etal_list(bib_authors)
    parsed_b = _expand_etal_list(reg_authors)
    named_a = [a for a in parsed_a if a["kind"] != "etal"]
    named_b = [b for b in parsed_b if b["kind"] != "etal"]

    if not named_a or not named_b:
        return {
            "match": None,
            "first": None,
            "any": None,
            "mismatch_fraction": 0.0,
            "matched_count": 0,
            "compared_count": 0,
            "has_etal": bool(parsed_a or parsed_b),
            "has_organization": False,
        }

    orgs_a = [a for a in named_a if a["kind"] == "organization"]
    orgs_b = [b for b in named_b if b["kind"] == "organization"]
    has_org = bool(orgs_a or orgs_b)

    any_match = False
    for author_a in named_a:
        if any(_parsed_authors_match(author_a, b) for b in named_b):
            any_match = True
            break
    first_match = _parsed_authors_match(named_a[0], named_b[0])

    if orgs_a and orgs_b:
        org_ok = False
        for oa in orgs_a:
            if any(
                _organizations_match(oa["surname"], ob["surname"])
                for ob in orgs_b
            ):
                org_ok = True
                break
        persons_a = [a for a in parsed_a if a["kind"] != "organization"]
        persons_b = [b for b in parsed_b if b["kind"] != "organization"]
        named_pa = [a for a in persons_a if a["kind"] != "etal"]
        named_pb = [b for b in persons_b if b["kind"] != "etal"]
        if not named_pa or not named_pb:
            return {
                "match": org_ok,
                "first": first_match or org_ok,
                "any": any_match or org_ok,
                "mismatch_fraction": 0.0 if org_ok else 1.0,
                "matched_count": 1 if org_ok else 0,
                "compared_count": 1,
                "has_etal": len(parsed_a) != len(named_a)
                or len(parsed_b) != len(named_b),
                "has_organization": True,
            }
        matched, total, has_etal = _match_author_sequence(
            persons_a, persons_b, reg_truncated=reg_truncated
        )
        total += 1
        matched += 1 if org_ok else 0
        frac = 1.0 - (matched / total) if total else 0.0
        list_ok = org_ok and (matched >= threshold * total)
        return {
            "match": list_ok,
            "first": first_match or org_ok,
            "any": any_match or org_ok,
            "mismatch_fraction": round(frac, 4),
            "matched_count": matched,
            "compared_count": total,
            "has_etal": has_etal,
            "has_organization": True,
        }

    matched, total, has_etal = _match_author_sequence(
        parsed_a, parsed_b, reg_truncated=reg_truncated
    )
    if total == 0:
        return {
            "match": True,
            "first": first_match,
            "any": any_match,
            "mismatch_fraction": 0.0,
            "matched_count": 0,
            "compared_count": 0,
            "has_etal": has_etal,
            "has_organization": has_org,
        }
    frac = 1.0 - (matched / total)
    return {
        "match": matched >= threshold * total,
        "first": first_match,
        "any": any_match,
        "mismatch_fraction": round(frac, 4),
        "matched_count": matched,
        "compared_count": total,
        "has_etal": has_etal,
        "has_organization": has_org,
    }


def _author_match(
    a: list[str], b: list[str]
) -> dict[str, bool | None]:
    """Compare two author lists in any name format.

    Args:
        a: First author list.
        b: Second author list.

    Returns:
        Dict with ``first`` (first authors agree) and ``any`` (some author of
        ``a`` matches an author of ``b``), or ``None`` when either list is
        empty.
    """
    result = author_lists_match(a or [], b or [])
    return {"first": result["first"], "any": result["any"]}


# %%
_ADS_VENUE_MACROS: dict[str, str] = {
    "\\apj": "the astrophysical journal",
    "\\apjs": "the astrophysical journal supplement series",
    "\\apjl": "the astrophysical journal letters",
    "\\apjlett": "the astrophysical journal letters",
    "\\mnras": "monthly notices of the royal astronomical society",
    "\\aap": "astronomy and astrophysics",
    "\\aaps": "astronomy and astrophysics supplement series",
    "\\aj": "the astronomical journal",
    "\\araa": "annual review of astronomy and astrophysics",
    "\\pasp": "publications of the astronomical society of the pacific",
    "\\pasj": "publications of the astronomical society of japan",
    "\\jcap": "journal of cosmology and astroparticle physics",
    "\\prd": "physical review d",
    "\\prl": "physical review letters",
    "\\pra": "physical review a",
    "\\prb": "physical review b",
    "\\prc": "physical review c",
    "\\pre": "physical review e",
    "\\prx": "physical review x",
    "\\rmp": "reviews of modern physics",
    "\\nat": "nature",
    "\\physrep": "physics reports",
    "\\ssr": "space science reviews",
    "\\icarus": "icarus",
    "\\baas": "bulletin of the american astronomical society",
}

_VENUE_ALIASES: dict[str, tuple[str, ...]] = {
    # ML / AI / Computer Science
    "neurips": (
        "neurips",
        "nips",
        "advances in neural information processing systems",
        "neural information processing systems",
        "conference on neural information processing systems",
    ),
    "icml": (
        "icml",
        "international conference on machine learning",
    ),
    "iclr": (
        "iclr",
        "international conference on learning representations",
    ),
    "cvpr": (
        "cvpr",
        "ieee cvf conference on computer vision and pattern recognition",
        "ieee conference on computer vision and pattern recognition",
        "conference on computer vision and pattern recognition",
        "computer vision and pattern recognition",
    ),
    "iccv": (
        "iccv",
        "ieee cvf international conference on computer vision",
        "ieee international conference on computer vision",
        "international conference on computer vision",
    ),
    "eccv": (
        "eccv",
        "european conference on computer vision",
    ),
    "aaai": (
        "aaai",
        "aaai conference on artificial intelligence",
    ),
    "ijcai": (
        "ijcai",
        "international joint conference on artificial intelligence",
    ),
    "acl": (
        "acl",
        "annual meeting of the association for computational linguistics",
        "association for computational linguistics",
    ),
    "emnlp": (
        "emnlp",
        "conference on empirical methods in natural language processing",
        "empirical methods in natural language processing",
    ),
    "naacl": (
        "naacl",
        "naacl hlt",
        "conference of the north american chapter of the association for "
        "computational linguistics",
        "north american chapter of the association for computational "
        "linguistics",
    ),
    "jmlr": (
        "jmlr",
        "journal of machine learning research",
        "j mach learn res",
    ),
    "tmlr": (
        "tmlr",
        "transactions on machine learning research",
        "trans mach learn res",
    ),
    "tpami": (
        "tpami",
        "pami",
        "ieee transactions on pattern analysis and machine intelligence",
        "ieee trans pattern anal mach intell",
    ),
    "kdd": (
        "kdd",
        "sigkdd",
        "acm sigkdd international conference on knowledge discovery and data "
        "mining",
        "acm sigkdd conference on knowledge discovery and data mining",
    ),
    "aistats": (
        "aistats",
        "international conference on artificial intelligence and statistics",
    ),
    "uai": (
        "uai",
        "conference on uncertainty in artificial intelligence",
    ),
    "colt": (
        "colt",
        "conference on learning theory",
    ),
    "corl": (
        "corl",
        "conference on robot learning",
    ),
    "pmlr": (
        "pmlr",
        "proceedings of machine learning research",
        "proc mach learn res",
    ),
    "lncs": (
        "lncs",
        "lecture notes in computer science",
        "lect notes comput sci",
    ),
    "mach_learn": (
        "machine learning",
        "mach learn",
    ),
    "www": (
        "www",
        "the web conference",
        "acm web conference",
        "world wide web conference",
        "international world wide web conference",
        "international conference on world wide web",
    ),
    "mlsys": (
        "mlsys",
        "sysml",
        "conference on machine learning and systems",
        "machine learning and systems",
    ),
    "coling": (
        "coling",
        "international conference on computational linguistics",
    ),
    "sigir": (
        "sigir",
        "acm sigir",
        "acm sigir conference on research and development in information "
        "retrieval",
        "international acm sigir conference on research and development in "
        "information retrieval",
    ),
    "sigmod": (
        "sigmod",
        "acm sigmod",
        "acm sigmod international conference on management of data",
        "sigmod international conference on management of data",
    ),
    "vldb": (
        "vldb",
        "pvldb",
        "proceedings of the vldb endowment",
        "proc vldb endow",
        "international conference on very large data bases",
        "very large data bases",
    ),
    "wacv": (
        "wacv",
        "ieee cvf winter conference on applications of computer vision",
        "ieee winter conference on applications of computer vision",
        "winter conference on applications of computer vision",
    ),
    "bmvc": (
        "bmvc",
        "british machine vision conference",
    ),
    "icra": (
        "icra",
        "ieee international conference on robotics and automation",
    ),
    "iros": (
        "iros",
        "ieee rsj international conference on intelligent robots and systems",
    ),
    "rss": (
        "rss",
        "robotics science and systems",
    ),
    "icassp": (
        "icassp",
        "ieee international conference on acoustics speech and signal "
        "processing",
    ),
    "miccai": (
        "miccai",
        "international conference on medical image computing and computer "
        "assisted intervention",
        "medical image computing and computer assisted intervention",
    ),
    # Astronomy & Astrophysics
    "apj": (
        "apj",
        "the astrophysical journal",
        "astrophysical journal",
        "astrophys j",
    ),
    "apjs": (
        "apjs",
        "the astrophysical journal supplement series",
        "astrophysical journal supplement series",
        "astrophysical journal supplement",
        "astrophys j suppl ser",
        "astrophys j suppl",
    ),
    "apjl": (
        "apjl",
        "the astrophysical journal letters",
        "astrophysical journal letters",
        "astrophys j lett",
    ),
    "mnras": (
        "mnras",
        "monthly notices of the royal astronomical society",
        "mon not r astron soc",
    ),
    "mnrasl": (
        "mnrasl",
        "monthly notices of the royal astronomical society letters",
        "mon not r astron soc lett",
    ),
    "aa": (
        "a and a",
        "aanda",
        "aap",
        "astronomy and astrophysics",
        "astron astrophys",
    ),
    "aas": (
        "a and as",
        "aaps",
        "astronomy and astrophysics supplement series",
        "astron astrophys suppl ser",
    ),
    "aj": (
        "aj",
        "the astronomical journal",
        "astronomical journal",
        "astron j",
    ),
    "araa": (
        "ara and a",
        "araa",
        "annual review of astronomy and astrophysics",
        "annu rev astron astrophys",
    ),
    "pasp": (
        "pasp",
        "publications of the astronomical society of the pacific",
        "publ astron soc pac",
    ),
    "pasj": (
        "pasj",
        "publications of the astronomical society of japan",
        "publ astron soc jpn",
    ),
    "jcap": (
        "jcap",
        "journal of cosmology and astroparticle physics",
        "j cosmol astropart phys",
    ),
    # Physics
    "jhep": (
        "jhep",
        "journal of high energy physics",
        "j high energy phys",
    ),
    "prd": (
        "prd",
        "phys rev d",
        "physical review d",
    ),
    "prl": (
        "prl",
        "phys rev lett",
        "physical review letters",
    ),
    "pra": (
        "pra",
        "phys rev a",
        "physical review a",
    ),
    "prb": (
        "prb",
        "phys rev b",
        "physical review b",
    ),
    "prc": (
        "prc",
        "phys rev c",
        "physical review c",
    ),
    "pre": (
        "pre",
        "phys rev e",
        "physical review e",
    ),
    "prx": (
        "prx",
        "phys rev x",
        "physical review x",
    ),
    "rmp": (
        "rmp",
        "rev mod phys",
        "reviews of modern physics",
    ),
    "plb": (
        "plb",
        "phys lett b",
        "physics letters b",
    ),
    "cqg": (
        "cqg",
        "class quant grav",
        "class quantum grav",
        "classical and quantum gravity",
    ),
    # General Science & Preprints
    "nature": (
        "nature",
        "nat",
    ),
    "science": (
        "science",
        "sci",
    ),
    "pnas": (
        "pnas",
        "proc natl acad sci",
        "proc natl acad sci u s a",
        "proc natl acad sci usa",
        "proceedings of the national academy of sciences",
        "proceedings of the national academy of sciences of the united states "
        "of america",
    ),
    "nat_comm": (
        "nature communications",
        "nat commun",
    ),
    "nat_methods": (
        "nature methods",
        "nat methods",
    ),
    "nat_mach_intell": (
        "nature machine intelligence",
        "nat mach intell",
    ),
    "nat_astron": (
        "nature astronomy",
        "nat astron",
    ),
    "nat_phys": (
        "nature physics",
        "nat phys",
    ),
    "sci_adv": (
        "science advances",
        "sci adv",
    ),
    "cell": ("cell",),
    "arxiv": (
        "arxiv",
        "arxiv e prints",
        "arxiv preprint",
        "corr",
        "computing research repository",
    ),
}

# Umbrella proceedings series compatible with the conferences they publish.
_UMBRELLA_VENUES: dict[str, frozenset[str]] = {
    "pmlr": frozenset({"icml", "aistats", "colt", "uai", "corl"}),
    "lncs": frozenset({"eccv"}),
}

_VENUE_LOOKUP: dict[str, str] = {}
for _canonical_key, _venue_aliases in _VENUE_ALIASES.items():
    for _venue_alias in _venue_aliases:
        _VENUE_LOOKUP[_venue_alias] = _canonical_key

_VENUE_PREFIX_RE = re.compile(
    r"^(?:(?:proceedings|proc\.?)\s+of\s+(?:the\s+)?|"
    r"(?:\d{1,2}(?:st|nd|rd|th)\s+)|"
    r"(?:(?:19|20)\d{2}\s+))+",
    re.IGNORECASE,
)

_VENUE_PART_MARKERS = frozenset(
    {
        "book",
        "issue",
        "no",
        "part",
        "pt",
        "sec",
        "sect",
        "section",
        "ser",
        "series",
        "track",
    }
)

_VENUE_STOPWORDS = frozenset(
    {"and", "at", "by", "for", "in", "of", "on", "the", "to"}
)

# Curated ISO-4 / LTWA journal word-abbreviation expansions.
_ISO4_LTWA_MAP: dict[str, frozenset[str]] = {
    "acad": frozenset({"academic", "academy"}),
    "adv": frozenset({"advanced", "advances"}),
    "am": frozenset({"american"}),
    "anal": frozenset({"analysis", "analytical"}),
    "ann": frozenset({"annals", "annual"}),
    "annu": frozenset({"annals", "annual"}),
    "appl": frozenset({"application", "applications", "applied"}),
    "artif": frozenset({"artificial"}),
    "assoc": frozenset({"association"}),
    "astron": frozenset({"astronomical", "astronomy"}),
    "astrophys": frozenset({"astrophysical", "astrophysics"}),
    "atmos": frozenset({"atmosphere", "atmospheric"}),
    "behav": frozenset(
        {"behavior", "behavioral", "behaviour", "behavioural"}
    ),
    "biochem": frozenset({"biochemical", "biochemistry"}),
    "biol": frozenset({"biological", "biology"}),
    "biophys": frozenset({"biophysical", "biophysics"}),
    "br": frozenset({"british"}),
    "bull": frozenset({"bulletin", "bulletins"}),
    "can": frozenset({"canadian"}),
    "cent": frozenset({"center", "centre"}),
    "chem": frozenset({"chemical", "chemistry"}),
    "clin": frozenset({"clinical"}),
    "comm": frozenset({"communication", "communications"}),
    "commun": frozenset({"communication", "communications"}),
    "comput": frozenset(
        {"computational", "computer", "computers", "computing"}
    ),
    "conf": frozenset({"conference", "conferences"}),
    "cosmol": frozenset({"cosmological", "cosmology"}),
    "dept": frozenset({"department", "departments"}),
    "distrib": frozenset({"distributed"}),
    "econom": frozenset({"econometrics", "economic", "economics"}),
    "electr": frozenset({"electrical", "electronic", "electronics"}),
    "eng": frozenset({"engineer", "engineering", "engineers"}),
    "environ": frozenset({"environment", "environmental"}),
    "eur": frozenset({"european"}),
    "exp": frozenset({"experimental"}),
    "fed": frozenset({"federation"}),
    "gen": frozenset({"general", "genetic", "genetics"}),
    "geophys": frozenset({"geophysical", "geophysics"}),
    "hum": frozenset({"human"}),
    "immunol": frozenset({"immunological", "immunology"}),
    "inf": frozenset({"information"}),
    "inst": frozenset({"institute", "institution"}),
    "int": frozenset({"international"}),
    "intell": frozenset({"intelligence", "intelligent"}),
    "internat": frozenset({"international"}),
    "intl": frozenset({"international"}),
    "j": frozenset({"journal"}),
    "jpn": frozenset({"japan", "japanese"}),
    "lab": frozenset({"laboratories", "laboratory"}),
    "lang": frozenset({"language", "languages"}),
    "learn": frozenset({"learning"}),
    "lett": frozenset({"letter", "letters"}),
    "mach": frozenset({"machine", "machines"}),
    "mag": frozenset({"magazine"}),
    "mater": frozenset({"material", "materials"}),
    "math": frozenset({"mathematical", "mathematics"}),
    "med": frozenset({"medical", "medicine"}),
    "microbiol": frozenset({"microbiological", "microbiology"}),
    "mod": frozenset({"modern"}),
    "mol": frozenset({"molecular"}),
    "mon": frozenset({"monthly"}),
    "nat": frozenset({"nature"}),
    "natl": frozenset({"national"}),
    "netw": frozenset({"network", "networking", "networks"}),
    "neurosci": frozenset({"neuroscience", "neurosciences"}),
    "not": frozenset({"notices"}),
    "nucl": frozenset({"nuclear"}),
    "opt": frozenset({"optical", "optics"}),
    "pharmacol": frozenset({"pharmacological", "pharmacology"}),
    "phys": frozenset({"physical", "physics"}),
    "proc": frozenset({"proceeding", "proceedings"}),
    "process": frozenset({"processing"}),
    "psychol": frozenset({"psychological", "psychology"}),
    "publ": frozenset({"publication", "publications"}),
    "q": frozenset({"quarterly"}),
    "quant": frozenset({"quantitative", "quantum"}),
    "r": frozenset({"royal"}),
    "recog": frozenset({"recognition"}),
    "recognit": frozenset({"recognition"}),
    "rep": frozenset({"report", "reports"}),
    "res": frozenset({"research"}),
    "rev": frozenset({"review", "reviews"}),
    "sci": frozenset({"science", "sciences", "scientific"}),
    "ser": frozenset({"series"}),
    "soc": frozenset({"societies", "society"}),
    "softw": frozenset({"software"}),
    "stat": frozenset({"statistical", "statistics"}),
    "suppl": frozenset({"supplement", "supplementary", "supplements"}),
    "symp": frozenset({"symposia", "symposium"}),
    "syst": frozenset({"system", "systems"}),
    "technol": frozenset({"technological", "technologies", "technology"}),
    "theor": frozenset({"theoretical", "theory"}),
    "trans": frozenset({"transaction", "transactions"}),
    "univ": frozenset({"university"}),
    "vis": frozenset({"vision", "visual"}),
}


def _strip_trailing_venue_volume(norm_text: str) -> str:
    """Strip trailing volume numbers when not part of a section/part label."""
    parts = norm_text.split()
    if len(parts) < 3:
        return norm_text
    if re.fullmatch(r"\d{1,3}", parts[-1]):
        if parts[-2] in {"vol", "volume"}:
            return " ".join(parts[:-2])
        if parts[-2] not in _VENUE_PART_MARKERS:
            return " ".join(parts[:-1])
    return norm_text


def normalize_venue(venue: str) -> str:
    r"""Normalize a journal or conference venue name to a comparable form.

    Expands ADS LaTeX journal macros (``\apj``, ``\mnras``, ``\aap``, etc.),
    normalizes ``&`` to ``and``, strips leading ``Proceedings of the`` /
    ordinal / year prefixes and trailing volume numbers, and collapses
    punctuation and whitespace.

    Args:
        venue: Raw journal or proceedings string.

    Returns:
        Normalized lowercase ASCII venue string.
    """
    raw = html.unescape(venue or "").strip()
    if not raw:
        return ""
    macro_key = raw.strip(" {}").lower()
    if macro_key in _ADS_VENUE_MACROS:
        raw = _ADS_VENUE_MACROS[macro_key]
    raw = raw.replace(r"\&", " and ").replace("&", " and ")
    raw = _strip_latex(raw)
    raw = transliterate_ascii(raw).lower()
    # Strip trailing/embedded year tags like "NeurIPS 2020" or "(2020)".
    raw = re.sub(r"\b(?:19|20)\d{2}\b", " ", raw)
    raw = re.sub(r"[^a-z0-9 ]+", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    raw = _strip_trailing_venue_volume(raw)
    if raw in _VENUE_LOOKUP:
        return raw
    stripped = _strip_trailing_venue_volume(
        _VENUE_PREFIX_RE.sub("", raw).strip()
    )
    if stripped.startswith("the ") and stripped[4:] in _VENUE_LOOKUP:
        return stripped[4:]
    return stripped or raw


def canonical_venue(venue: str) -> str | None:
    """Resolve a venue name to its canonical alias key if known.

    Also inspects parenthesized acronyms inside full conference names, e.g.
    ``"Proceedings of the IEEE/CVF Conference on Computer Vision (CVPR)"``.

    Args:
        venue: Raw venue string.

    Returns:
        Canonical venue identifier (e.g. ``"neurips"``, ``"apj"``) or ``None``.
    """
    raw = html.unescape(venue or "").strip()
    if not raw:
        return None
    norm = normalize_venue(raw)
    if norm in _VENUE_LOOKUP:
        return _VENUE_LOOKUP[norm]
    # Check parenthesized acronym(s) and strip them from the outer string.
    parens = re.findall(r"\(([^()]+)\)", raw)
    for inner in parens:
        inner_norm = normalize_venue(inner)
        if inner_norm in _VENUE_LOOKUP:
            return _VENUE_LOOKUP[inner_norm]
    if parens:
        without_parens = re.sub(r"\([^()]*\)", " ", raw)
        outer_norm = normalize_venue(without_parens)
        if outer_norm in _VENUE_LOOKUP:
            return _VENUE_LOOKUP[outer_norm]
    # Strip leading "the " as a fallback.
    if norm.startswith("the ") and norm[4:] in _VENUE_LOOKUP:
        return _VENUE_LOOKUP[norm[4:]]
    return None


def _iso4_tokens(venue: str) -> list[tuple[str, bool]]:
    """Extract ordered ``(token, has_period)`` content pairs for ISO-4 match."""
    raw = html.unescape(venue or "").strip()
    if not raw:
        return []
    macro_key = raw.strip(" {}").lower()
    if macro_key in _ADS_VENUE_MACROS:
        raw = _ADS_VENUE_MACROS[macro_key]
    raw = raw.replace(r"\&", " and ").replace("&", " and ")
    raw = _strip_latex(raw)
    raw = transliterate_ascii(raw).lower()
    raw = re.sub(r"\([^()]*\)", " ", raw)
    raw = re.sub(r"\b(?:19|20)\d{2}\b", " ", raw)
    raw_tokens = re.findall(r"[a-z0-9]+\.?", raw)
    if len(raw_tokens) >= 3 and re.fullmatch(
        r"\d{1,3}", raw_tokens[-1].rstrip(".")
    ):
        prev = raw_tokens[-2].rstrip(".")
        if prev in {"vol", "volume"}:
            raw_tokens = raw_tokens[:-2]
        elif prev not in _VENUE_PART_MARKERS:
            raw_tokens = raw_tokens[:-1]
    out: list[tuple[str, bool]] = []
    for tok in raw_tokens:
        has_dot = tok.endswith(".")
        word = tok.rstrip(".")
        if not word:
            continue
        if not has_dot and word in _VENUE_STOPWORDS:
            continue
        out.append((word, has_dot))
    return out


def _iso4_token_match(
    tok_a: str, dot_a: bool, tok_b: str, dot_b: bool
) -> tuple[bool, bool]:
    """Compare one aligned pair of venue tokens under ISO-4/LTWA rules.

    Returns:
        Tuple ``(matched, used_abbreviation)``.
    """
    if tok_a == tok_b:
        return True, False
    exp_a = _ISO4_LTWA_MAP.get(tok_a)
    exp_b = _ISO4_LTWA_MAP.get(tok_b)
    if exp_a and tok_b in exp_a:
        return True, True
    if exp_b and tok_a in exp_b:
        return True, True
    if exp_a and exp_b and (exp_a & exp_b):
        return True, True
    if (
        dot_a
        and len(tok_a) >= 3
        and len(tok_b) > len(tok_a)
        and tok_b.startswith(tok_a)
    ):
        return True, True
    if (
        dot_b
        and len(tok_b) >= 3
        and len(tok_a) > len(tok_b)
        and tok_a.startswith(tok_b)
    ):
        return True, True
    return False, False


def _iso4_venues_match(venue_a: str, venue_b: str) -> bool:
    """Strictly compare two multi-token venues via ordered ISO-4 matching."""
    toks_a = _iso4_tokens(venue_a)
    toks_b = _iso4_tokens(venue_b)
    if len(toks_a) < 2 or len(toks_a) != len(toks_b):
        return False
    used_abbrev = False
    for (ta, da), (tb, db) in zip(toks_a, toks_b, strict=True):
        matched, is_abbrev = _iso4_token_match(ta, da, tb, db)
        if not matched:
            return False
        if is_abbrev:
            used_abbrev = True
    return used_abbrev


def venues_equivalent(venue_a: str, venue_b: str) -> bool:
    r"""Return True if two journal or conference names refer to the same venue.

    Covers major ML/CS and physics/astronomy aliases (e.g., ``NeurIPS`` <->
    ``Advances in Neural Information Processing Systems``, ``ICML`` <->
    ``PMLR``, ``ECCV`` <-> ``LNCS``, ``ApJ`` / ``\apj`` <-> ``The
    Astrophysical Journal``, ``A&A`` / ``\aap`` <-> ``Astronomy &
    Astrophysics``, ``PRD`` <-> ``Physical Review D``) and ordered ISO-4/LTWA
    journal abbreviations (e.g., ``Mach. Learn.`` <-> ``Machine Learning``)
    without fuzzy false positives across distinct journals.

    Args:
        venue_a: First venue string.
        venue_b: Second venue string.

    Returns:
        True when both venues are non-empty and deterministically equivalent.
    """
    na = normalize_venue(venue_a)
    nb = normalize_venue(venue_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if na.removeprefix("the ") == nb.removeprefix("the "):
        return True
    ca = canonical_venue(venue_a)
    cb = canonical_venue(venue_b)
    if ca and cb:
        if ca == cb:
            return True
        if ca in _UMBRELLA_VENUES and cb in _UMBRELLA_VENUES[ca]:
            return True
        if cb in _UMBRELLA_VENUES and ca in _UMBRELLA_VENUES[cb]:
            return True
        return False
    if _iso4_venues_match(venue_a, venue_b):
        return True
    if ca:
        return any(
            _iso4_venues_match(alias, venue_b) for alias in _VENUE_ALIASES[ca]
        )
    if cb:
        return any(
            _iso4_venues_match(venue_a, alias) for alias in _VENUE_ALIASES[cb]
        )
    return False


def venue_matches_any(
    bib_venue: str, candidate_venues: Sequence[str]
) -> bool | None:
    """Check whether a bibliography venue matches any candidate registry venue.

    Args:
        bib_venue: Venue string from the bibliography entry.
        candidate_venues: Candidate venue strings from registry metadata.

    Returns:
        ``None`` when ``bib_venue`` or ``candidate_venues`` has no non-empty
        normalized venue; otherwise ``True`` if any candidate matches
        ``bib_venue`` via ``venues_equivalent``, else ``False``.
    """
    if not normalize_venue(bib_venue):
        return None
    non_empty = [
        cand for cand in (candidate_venues or ()) if normalize_venue(cand)
    ]
    if not non_empty:
        return None
    return any(venues_equivalent(bib_venue, cand) for cand in non_empty)


# %%
_UPPER_2CHAR_STOPWORDS = frozenset(
    {
        "AM",
        "AN",
        "AS",
        "AT",
        "BE",
        "BY",
        "DO",
        "HE",
        "IF",
        "IN",
        "IS",
        "IT",
        "ME",
        "MY",
        "OF",
        "ON",
        "OR",
        "SO",
        "TO",
        "UP",
        "WE",
    }
)

_CONTENT_TOKEN_RE = re.compile(r"\d+\.\d+|[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*")


def _emit_simple_content_token(tok: str) -> str | None:
    """Normalize one non-compound token for scientific passage retrieval."""
    if not tok:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", tok):
        return tok
    low = tok.lower()
    if len(tok) == 2:
        has_alpha = any(ch.isalpha() for ch in tok)
        has_digit = any(ch.isdigit() for ch in tok)
        if has_alpha and has_digit:
            return low
        if tok[0].islower() and tok[1].isupper():
            return low
        if (
            tok.isalpha()
            and tok.isupper()
            and tok not in _UPPER_2CHAR_STOPWORDS
        ):
            return low
        return None
    if len(tok) < 3 or low in _STOPWORDS:
        return None
    return _stem(_normalize_uk_us(low))


def _content_words(text: str) -> list[str]:
    """Extract stemmed lowercase scientific content words, excluding stopwords.

    Preserves 2-character uppercase and alphanumeric scientific symbols (e.g.,
    ``NO``, ``IL``, ``CD``, ``T2``), emits both split and joined forms for
    hyphen/slash compounds (e.g., ``BCL-2`` -> ``bcl``, ``bcl2``;
    ``error-prone`` -> ``error``, ``prone``, ``errorprone``), folds Greek
    letters (``α`` -> ``alpha``, ``PKCζ`` -> ``pkc``, ``zeta``, ``pkczeta``),
    and normalizes UK/US spelling variants.

    Args:
        text: Input scientific sentence, claim, or passage.

    Returns:
        Ordered list of normalized content-word tokens.
    """
    cleaned = re.sub(r"\u27e8[^\u27e9]*\u27e9", " ", text or "")
    cleaned = _fold_greek(html.unescape(cleaned))
    cleaned = _ascii(_strip_latex(cleaned))
    out: list[str] = []
    for raw_tok in _CONTENT_TOKEN_RE.findall(cleaned):
        if "-" in raw_tok or "/" in raw_tok:
            parts = [part for part in re.split(r"[-/]+", raw_tok) if part]
            if all(part.isdigit() for part in parts):
                out.extend(parts)
                continue
            part_emitted: list[str] = []
            for part in parts:
                if part.isdigit():
                    continue
                emitted = _emit_simple_content_token(part)
                if emitted is not None:
                    part_emitted.append(emitted)
                    out.append(emitted)
            joined_low = "".join(parts).lower()
            if len(joined_low) >= 3 and joined_low not in _STOPWORDS:
                joined_norm = _stem(_normalize_uk_us(joined_low))
                if len(part_emitted) != 1 or part_emitted[0] != joined_norm:
                    out.append(joined_norm)
            continue
        emitted = _emit_simple_content_token(raw_tok)
        if emitted is not None:
            out.append(emitted)
    return out


def _stem(w: str) -> str:
    """Apply conservative suffix stemming for passage retrieval."""
    for suf in ("ies", "sses", "ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len("ies")] + "y" if suf == "ies" else w[: -len(suf)]
    return w


_ABBREV = (
    "e.g",
    "i.e",
    "et al",
    "cf",
    "vs",
    "viz",
    "ca",
    "approx",
    "resp",
    "Fig",
    "Figs",
    "Eq",
    "Eqs",
    "Sec",
    "Secs",
    "Sect",
    "Ref",
    "Refs",
    "Tab",
    "Tabs",
    "Dr",
    "Prof",
    "Mr",
    "Ms",
    "Mrs",
    "No",
    "Nos",
    "Vol",
    "vol",
    "pp",
    "p",
    "Phys",
    "Rev",
    "Astrophys",
    "Astron",
    "Ann",
    "Proc",
    "J",
    "Ser",
    "Lett",
    "Suppl",
    "Chap",
    "Ch",
    "St",
    "Univ",
    "Inc",
    "Ltd",
    "approx",
    "min",
    "max",
)


def _split_sentences(paragraph: str) -> list[str]:
    """Split a scientific paragraph into sentences, guarding abbreviations."""
    prot = paragraph
    for ab in _ABBREV:
        prot = re.sub(
            r"\b" + re.escape(ab) + r"\.",
            ab.replace(".", "<DOT>") + "<DOT>",
            prot,
        )
    prot = re.sub(r"\b([A-Z])\.", r"\1<DOT>", prot)
    prot = re.sub(r"(\d)\.(\d)", r"\1<DOT>\2", prot)
    prot = _engine_parsing._TEX_MATH.sub(  # noqa: SLF001
        lambda match: match[0].replace(".", "<DOT>"), prot
    )
    parts = re.split(r"(?<=[.!?])\s+(?=[\"'(\[\u27e8$A-Z0-9\\])", prot)
    return [p.replace("<DOT>", ".").strip() for p in parts if p.strip()]
