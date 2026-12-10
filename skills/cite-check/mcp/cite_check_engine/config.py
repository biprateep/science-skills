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
"""Process configuration and shared runtime state; no service imports."""

import os
import threading

# %%
VERSION = "0.14.0"

CACHE_DIR = os.environ.get("CITE_CHECK_CACHE") or os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
    "cite-check",
)

# Registry metadata TTL in seconds.
META_TTL = int(os.environ.get("CITE_CHECK_TTL_DAYS", "14")) * 86400

# Cached 404 TTL in seconds.
NEG_TTL = 86400

# Per-manuscript state directory name.
PROJECT_DIR = ".cite-check"

MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_SOURCE_TEXT_BYTES = 2 * 1024 * 1024
MAX_HTTP_BYTES = 8 * 1024 * 1024

_HOST_INTERVAL: dict[str, float] = {
    "export.arxiv.org": 3.0,
    "arxiv.org": 1.0,
    "api.crossref.org": 0.15,
    "api.openalex.org": 0.15,
    "content.openalex.org": 0.25,
    "api.adsabs.harvard.edu": 0.25,
    "inspirehep.net": 0.5,
    "api.datacite.org": 0.25,
    "api.github.com": 0.25,
    "raw.githubusercontent.com": 0.1,
    "api.semanticscholar.org": 1.0,
    "eutils.ncbi.nlm.nih.gov": 0.35,
    "pmc.ncbi.nlm.nih.gov": 0.35,
    "pmc-oa-opendata.s3.amazonaws.com": 0.15,
    "api.unpaywall.org": 0.2,
    "storage.googleapis.com": 0.15,
    "dblp.org": 1.0,
}

_HOST_429_CIRCUIT_THRESHOLD = 3
_HOST_429_CIRCUIT_OPEN_SECONDS = 60.0

_host_last: dict[str, float] = {}

_host_429_streak: dict[str, int] = {}

_host_circuit_until: dict[str, float] = {}

_host_lock = threading.Lock()
_host_locks: dict[str, threading.Lock] = {}

EVIDENCE_POLICY = "exact-span-v1"

TEXT_EXTRACTION_VERSION = "text-v2"

ENTRYPOINT = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "server.py"
)
