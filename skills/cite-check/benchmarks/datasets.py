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
"""Dataset registry, SHA-256 verified cache, and benchmark record loaders.

Provides stdlib-only downloading, safe archive extraction, manifest tracking,
and normalization into frozen Track A (`RefBenchmarkItem`) and Track B
(`ClaimBenchmarkItem`) records for HALLMARK v1.2, CiteAudit, PaperAudit local
shards, RefChecker exports, SciFact, SciFact-Open, HealthVer, and offline CI
fixtures.
"""

from collections.abc import Collection, Iterator, Mapping, Sequence
import dataclasses
import datetime as dt
import gzip
import hashlib
import json
import os
import pathlib
import re
import tarfile
import tempfile
from typing import Any
import urllib.parse
import urllib.request

# %%
CACHE_ENV_VAR: str = "CITE_CHECK_BENCHMARK_CACHE"
CACHE_MANIFEST_FILENAME: str = "cache_manifest.json"
CACHE_MANIFEST_VERSION: int = 1
HTTP_USER_AGENT: str = "cite-check-benchmarks/1.0"
_HASH_CHUNK_BYTES: int = 65536
_WHITESPACE_RE = re.compile(r"\s+")

FIXTURES_DIR: pathlib.Path = pathlib.Path(__file__).resolve().parent / (
    "fixtures"
)
FIXTURE_DATASET_IDS: tuple[str, ...] = (
    "hallmark_mini",
    "citeaudit_mini",
    "scifact_mini",
)

CANONICAL_CLAIM_LABELS: frozenset[str] = frozenset(
    {"SUPPORTS", "CONTRADICTS", "UNSUPPORTED"}
)

_CLAIM_LABEL_MAP: dict[str, str] = {
    "SUPPORT": "SUPPORTS",
    "SUPPORTS": "SUPPORTS",
    "SUPPORTED": "SUPPORTS",
    "CONTRADICT": "CONTRADICTS",
    "CONTRADICTS": "CONTRADICTS",
    "CONTRADICTED": "CONTRADICTS",
    "REFUTE": "CONTRADICTS",
    "REFUTES": "CONTRADICTS",
    "REFUTED": "CONTRADICTS",
    "NEI": "UNSUPPORTED",
    "NOT_ENOUGH_INFO": "UNSUPPORTED",
    "NEUTRAL": "UNSUPPORTED",
    "UNSUPPORTED": "UNSUPPORTED",
}


# %%
@dataclasses.dataclass(frozen=True)
class DatasetSpec:
    """Metadata and download configuration for a benchmark dataset.

    Attributes:
        id: Canonical dataset identifier in `DATASET_REGISTRY`.
        name: Human-readable dataset name.
        track: Benchmark track (`"A"` or `"B"`).
        license: Dataset license summary.
        citation_arxiv: Primary arXiv identifier for the dataset paper.
        homepage: Upstream repository or dataset URL.
        urls: Ordered tuple of direct HTTPS download URLs.
        archive_format: Format of downloaded files (`"jsonl"`, `"json"`,
            `"tar.gz"`, or `"local"`).
        splits: Supported split names for this dataset.
        default_split: Split loaded when none is explicitly requested.
        expected_sha256: Optional mapping of filename to pinned SHA-256 hex
            digest for verification on download.
        description: Short description of the benchmark coverage.
    """

    id: str
    name: str
    track: str
    license: str
    citation_arxiv: str
    homepage: str
    urls: tuple[str, ...]
    archive_format: str
    splits: tuple[str, ...]
    default_split: str
    expected_sha256: dict[str, str] = dataclasses.field(default_factory=dict)
    description: str = ""


@dataclasses.dataclass(frozen=True)
class RefBenchmarkItem:
    """Normalized Track A reference-existence benchmark record.

    Attributes:
        item_id: Stable unique identifier (e.g., HALLMARK hex `bibtex_key` or
            CiteAudit index ID).
        dataset: Canonical dataset identifier.
        split: Split name within the dataset.
        is_hallucinated: True if the reference is fabricated or hallucinated,
            False if valid/real.
        category: Fine-grained hallucination type or source category (e.g.,
            `"hybrid_fabrication"`, `"valid"`, `"realworld"`).
        tier: Difficulty tier (`1`, `2`, `3` for HALLMARK) or None.
        bibtex_type: BibTeX entry type (e.g., `"inproceedings"`) or None for
            raw citation strings.
        fields: Structured BibTeX field mapping (empty for raw citations).
        raw_citation: Raw bibliographic reference string, or None when
            structured BibTeX fields are provided.
        subtests: Optional ground-truth atomic subtest flags.
    """

    item_id: str
    dataset: str
    split: str
    is_hallucinated: bool
    category: str
    tier: int | None
    bibtex_type: str | None
    fields: dict[str, str]
    raw_citation: str | None
    subtests: dict[str, bool | None]


@dataclasses.dataclass(frozen=True)
class ClaimBenchmarkItem:
    """Normalized Track B claim-support entailment benchmark record.

    Attributes:
        pair_id: Stable pair identifier formatted as `"{claim_id}:{doc_id}"`.
        claim_id: Source claim identifier as a string.
        doc_id: Source document identifier as a string.
        dataset: Canonical dataset identifier.
        split: Split name within the dataset.
        claim: Scientific claim text to verify.
        doc_title: Title of the cited document.
        doc_sentences: Ordered source sentences (abstract or full text).
        gold_label: Canonical 3-way label (`"SUPPORTS"`, `"CONTRADICTS"`, or
            `"UNSUPPORTED"`).
        gold_rationales: Tuple of alternative valid gold rationale sentence
            index tuples (0-based indices into `doc_sentences`).
        gold_fine_label: Optional fine-grained label (e.g., `"PARTIAL"`).
    """

    pair_id: str
    claim_id: str
    doc_id: str
    dataset: str
    split: str
    claim: str
    doc_title: str
    doc_sentences: tuple[str, ...]
    gold_label: str
    gold_rationales: tuple[tuple[int, ...], ...]
    gold_fine_label: str | None = None


# %%
DATASET_REGISTRY: dict[str, DatasetSpec] = {
    "hallmark_v1.2": DatasetSpec(
        id="hallmark_v1.2",
        name="HALLMARK v1.2",
        track="A",
        license="MIT",
        citation_arxiv="arXiv:2607.18360",
        homepage="https://github.com/rpatrik96/hallmark",
        urls=(
            "https://raw.githubusercontent.com/rpatrik96/hallmark/main/"
            "data/v1.2/dev_public.jsonl",
            "https://raw.githubusercontent.com/rpatrik96/hallmark/main/"
            "data/v1.2/test_public.jsonl",
            "https://raw.githubusercontent.com/rpatrik96/hallmark/main/"
            "data/v1.2/stress_test.jsonl",
        ),
        archive_format="jsonl",
        splits=("dev_public", "test_public", "stress_test"),
        default_split="dev_public",
        description=(
            "2,066 public BibTeX entries across 14 hallucination types "
            "and 3 difficulty tiers."
        ),
    ),
    "citeaudit": DatasetSpec(
        id="citeaudit",
        name="CiteAudit",
        track="A",
        license="Academic Research (see shiiiikw/CiteAudit)",
        citation_arxiv="arXiv:2602.23452",
        homepage="https://github.com/shiiiikw/CiteAudit",
        urls=(
            "https://raw.githubusercontent.com/shiiiikw/CiteAudit/main/"
            "data/benchmark.json",
        ),
        archive_format="json",
        splits=("all", "realworld", "generated"),
        default_split="all",
        description=(
            "9,442 real-world and LLM-generated raw citation strings."
        ),
    ),
    "scifact": DatasetSpec(
        id="scifact",
        name="SciFact",
        track="B",
        license="CC BY-NC 2.0 (claims) / ODC-By 1.0 (S2ORC corpus)",
        citation_arxiv="arXiv:2004.14974",
        homepage="https://github.com/allenai/scifact",
        urls=(
            "https://scifact.s3-us-west-2.amazonaws.com/release/latest/"
            "data.tar.gz",
        ),
        archive_format="tar.gz",
        splits=("dev", "train"),
        default_split="dev",
        description=(
            "5,183 scientific abstracts with 300 labeled dev claims and "
            "809 labeled train claims with sentence-level rationales."
        ),
    ),
    "scifact_open": DatasetSpec(
        id="scifact_open",
        name="SciFact-Open",
        track="B",
        license="CC BY-NC 2.0 / ODC-By 1.0",
        citation_arxiv="arXiv:2210.13777",
        homepage="https://github.com/dwadden/scifact-open",
        urls=(
            "https://scifact.s3-us-west-2.amazonaws.com/release/"
            "scifact-open/scifact_open.tar.gz",
        ),
        archive_format="tar.gz",
        splits=("all",),
        default_split="all",
        description=(
            "279 expert-verified scientific claims against a 500K-abstract "
            "open-domain corpus (streamed via corpus index)."
        ),
    ),
    "healthver": DatasetSpec(
        id="healthver",
        name="HealthVer Entailment",
        track="B",
        license="Research / Apache-2.0 (see sarrouti/healthver)",
        citation_arxiv="arXiv:2109.10599",
        homepage=(
            "https://huggingface.co/datasets/dwadden/healthver_entailment"
        ),
        urls=(
            "https://huggingface.co/datasets/dwadden/healthver_entailment/"
            "resolve/main/train.jsonl",
            "https://huggingface.co/datasets/dwadden/healthver_entailment/"
            "resolve/main/dev.jsonl",
            "https://huggingface.co/datasets/dwadden/healthver_entailment/"
            "resolve/main/test.jsonl",
        ),
        archive_format="jsonl",
        splits=("val", "dev", "test", "train"),
        default_split="val",
        description=(
            "14,330 real-world health claim-evidence pairs with sentence "
            "rationales."
        ),
    ),
    "paperaudit_local": DatasetSpec(
        id="paperaudit_local",
        name="PaperAudit-Bench (Local Adapter)",
        track="A",
        license="See TU2021/PaperAudit repository",
        citation_arxiv="arXiv:2601.19916",
        homepage="https://github.com/TU2021/PaperAudit",
        urls=(),
        archive_format="local",
        splits=("local",),
        default_split="local",
        description=(
            "Local-shard adapter for PaperAudit JSON/JSONL exports "
            "(reference_background_fabrication and claim_distortion)."
        ),
    ),
}


# %%
def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return (
        dt.datetime.now(dt.timezone.utc)  # noqa: UP017 - Python 3.10 compat.
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def default_cache_dir(
    repo_root: pathlib.Path | None = None,
) -> pathlib.Path:
    """Resolve the default local cache directory for downloaded datasets.

    Respects `CITE_CHECK_BENCHMARK_CACHE` when set; otherwise defaults to
    `<repo_root>/.benchmark-cache`.

    Args:
        repo_root: Optional repository root directory override.

    Returns:
        Absolute path to the benchmark cache directory.
    """
    env_override = os.environ.get(CACHE_ENV_VAR, "").strip()
    if env_override:
        return pathlib.Path(env_override).expanduser().resolve()
    root = (
        repo_root.resolve()
        if repo_root is not None
        else pathlib.Path(__file__).resolve().parents[3]
    )
    return root / ".benchmark-cache"


def resolve_cache_dir(
    cache_dir: pathlib.Path | str | None = None,
) -> pathlib.Path:
    """Normalize an optional cache directory argument to an absolute Path.

    Args:
        cache_dir: Explicit cache directory path, or None to use
            `default_cache_dir()`.

    Returns:
        Resolved `pathlib.Path` for the cache directory.
    """
    if cache_dir is None:
        return default_cache_dir()
    return pathlib.Path(cache_dir).expanduser().resolve()


def sha256_file(path: pathlib.Path) -> str:
    """Compute the lowercase hexadecimal SHA-256 digest of a file.

    Args:
        path: Path to an existing file.

    Returns:
        64-character lowercase hex SHA-256 digest.

    Raises:
        OSError: If the file cannot be read.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def compute_aggregate_sha256(file_digests: Mapping[str, str]) -> str:
    """Compute a deterministic SHA-256 digest over a mapping of file digests.

    Args:
        file_digests: Mapping of relative file path to SHA-256 hex digest.

    Returns:
        64-character lowercase hex SHA-256 digest over sorted `(path, digest)`
        pairs.
    """
    digest = hashlib.sha256()
    for rel_path in sorted(file_digests):
        line = f"{rel_path}:{file_digests[rel_path]}\n"
        digest.update(line.encode("utf-8"))
    return digest.hexdigest()


def load_cache_manifest(cache_dir: pathlib.Path | str) -> dict[str, Any]:
    """Load `<cache_dir>/cache_manifest.json`, or return an empty manifest.

    Args:
        cache_dir: Path to the benchmark cache directory.

    Returns:
        Parsed manifest dict with `schema_version` and `datasets` keys.

    Raises:
        ValueError: If the manifest file exists but contains malformed JSON.
    """
    manifest_path = resolve_cache_dir(cache_dir) / CACHE_MANIFEST_FILENAME
    if not manifest_path.exists():
        return {
            "schema_version": CACHE_MANIFEST_VERSION,
            "datasets": {},
        }
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Malformed cache manifest at {manifest_path}: {error}"
        ) from error
    if not isinstance(raw, dict) or not isinstance(raw.get("datasets"), dict):
        raise ValueError(f"Invalid cache manifest structure at {manifest_path}")
    return raw


def save_cache_manifest(
    cache_dir: pathlib.Path | str,
    manifest: Mapping[str, Any],
) -> pathlib.Path:
    """Atomically write `<cache_dir>/cache_manifest.json`.

    Args:
        cache_dir: Path to the benchmark cache directory.
        manifest: Manifest dictionary to serialize as JSON.

    Returns:
        Path to the written `cache_manifest.json` file.

    Raises:
        OSError: If the directory or file cannot be written.
    """
    base_dir = resolve_cache_dir(cache_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = base_dir / CACHE_MANIFEST_FILENAME
    payload = json.dumps(dict(manifest), indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".cache_manifest_", suffix=".tmp", dir=str(base_dir)
    )
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, manifest_path)
    except OSError:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return manifest_path


# %%
def _validate_tar_member(
    member: tarfile.TarInfo,
    target_root: pathlib.Path,
) -> pathlib.Path:
    """Validate one tar archive member against path traversal and unsafe types.

    Args:
        member: Tar archive member header.
        target_root: Resolved destination directory.

    Returns:
        Resolved safe destination path inside `target_root`.

    Raises:
        ValueError: If the member escapes `target_root` or is a link/device.
    """
    if member.issym() or member.islnk():
        raise ValueError(f"Refusing link member in archive: {member.name!r}")
    if member.isdev() or member.isfifo():
        raise ValueError(
            f"Refusing special device member in archive: {member.name!r}"
        )
    if not (member.isdir() or member.isreg()):
        raise ValueError(
            f"Refusing unsupported member type in archive: {member.name!r}"
        )
    member_path = pathlib.PurePosixPath(member.name)
    if member_path.is_absolute() or ".." in member_path.parts:
        raise ValueError(
            f"Refusing unsafe path traversal in archive: {member.name!r}"
        )
    dest_path = (target_root / pathlib.Path(*member_path.parts)).resolve()
    if dest_path != target_root and not dest_path.is_relative_to(target_root):
        raise ValueError(
            f"Archive member escapes target directory: {member.name!r}"
        )
    return dest_path


def safe_extract_tar(
    archive_path: pathlib.Path,
    target_dir: pathlib.Path,
) -> list[pathlib.Path]:
    """Safely extract a `.tar` / `.tar.gz` archive guarding against traversal.

    Validates every archive member before extracting any bytes. Rejects
    absolute paths, `..` components, symlinks, hardlinks, and device nodes.

    Args:
        archive_path: Path to the tar or gzip-compressed tar archive.
        target_dir: Directory into which files will be extracted.

    Returns:
        Sorted list of extracted regular file paths.

    Raises:
        ValueError: If any archive member fails safety validation.
        tarfile.TarError: If the archive is corrupt or unreadable.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    target_root = target_dir.resolve()
    extracted_files: list[pathlib.Path] = []
    with tarfile.open(archive_path, mode="r:*") as archive:
        members = archive.getmembers()
        validated: list[tuple[tarfile.TarInfo, pathlib.Path]] = [
            (member, _validate_tar_member(member, target_root))
            for member in members
        ]
        for member, dest_path in validated:
            if member.isdir():
                dest_path.mkdir(parents=True, exist_ok=True)
                continue
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            src = archive.extractfile(member)
            if src is None:
                continue
            with src, dest_path.open("wb") as dst:
                while True:
                    chunk = src.read(_HASH_CHUNK_BYTES)
                    if not chunk:
                        break
                    dst.write(chunk)
            extracted_files.append(dest_path)
    return sorted(extracted_files)


def _filename_from_url(url: str) -> str:
    """Derive a clean local filename from an HTTPS download URL."""
    parsed = urllib.parse.urlparse(url)
    name = pathlib.PurePosixPath(parsed.path).name
    if not name or name in {".", ".."}:
        raise ValueError(f"Cannot derive filename from URL: {url!r}")
    return name


def _download_url_to_file(
    url: str,
    dest_path: pathlib.Path,
    *,
    timeout_seconds: float,
    expected_sha256: str | None = None,
) -> str:
    """Download one HTTPS URL atomically and verify optional SHA-256."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"https", "http"}:
        raise ValueError(f"Unsupported URL scheme for download: {url!r}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": HTTP_USER_AGENT},
    )
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest_path.name}.", suffix=".part", dir=str(dest_path.parent)
    )
    tmp_path = pathlib.Path(tmp_name)
    digest = hashlib.sha256()
    try:
        with (
            urllib.request.urlopen(request, timeout=timeout_seconds) as resp,
            os.fdopen(fd, "wb") as out_handle,
        ):
            while True:
                chunk = resp.read(_HASH_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
                out_handle.write(chunk)
        actual_sha256 = digest.hexdigest()
        if (
            expected_sha256 is not None
            and actual_sha256.lower() != expected_sha256.lower()
        ):
            raise ValueError(
                f"SHA-256 mismatch for {dest_path.name}: "
                f"expected={expected_sha256}, actual={actual_sha256}"
            )
        os.replace(tmp_path, dest_path)
        return actual_sha256
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def fetch_dataset(
    dataset_id: str,
    cache_dir: pathlib.Path | str | None = None,
    *,
    force: bool = False,
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Download a public dataset into the local cache and record its SHA-256s.

    Skips re-downloading files that are already cached and verified in
    `cache_manifest.json` unless `force=True`. Extracts `.tar.gz` archives
    safely into `<cache_dir>/<dataset_id>/extracted/`.

    Args:
        dataset_id: Key in `DATASET_REGISTRY` (e.g., `"hallmark_v1.2"`,
            `"citeaudit"`, `"scifact"`, `"scifact_open"`, `"healthver"`).
        cache_dir: Optional local cache directory override.
        force: If True, re-download and re-extract even when cached.
        timeout_seconds: Network read timeout in seconds per URL.

    Returns:
        Manifest entry dictionary containing `dataset_id`, `dataset_sha256`,
        `files`, `extracted_files`, `cached`, `fetched_at_utc`, `license`, and
        `citation_arxiv`.

    Raises:
        ValueError: If `dataset_id` is unknown, local-only, or fails SHA-256
            or archive safety validation.
        OSError: If a network or filesystem error occurs during download.
    """
    if dataset_id not in DATASET_REGISTRY:
        known = ", ".join(sorted(DATASET_REGISTRY))
        raise ValueError(
            f"Unknown dataset_id={dataset_id!r}; expected one of: {known}"
        )
    spec = DATASET_REGISTRY[dataset_id]
    if spec.archive_format == "local" or not spec.urls:
        raise ValueError(
            f"Dataset {dataset_id!r} is a local-only adapter; "
            "pass --input-dir instead of fetching."
        )

    base_cache = resolve_cache_dir(cache_dir)
    dataset_dir = base_cache / dataset_id
    dataset_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_cache_manifest(base_cache)
    prev_entry = manifest.get("datasets", {}).get(dataset_id, {})
    prev_files: dict[str, str] = (
        dict(prev_entry.get("files", {}))
        if isinstance(prev_entry, dict)
        else {}
    )

    file_digests: dict[str, str] = {}
    extracted_digests: dict[str, str] = {}
    all_cached = True

    for url in spec.urls:
        filename = _filename_from_url(url)
        dest_path = dataset_dir / filename
        expected = spec.expected_sha256.get(filename)
        can_reuse = (
            not force
            and dest_path.is_file()
            and filename in prev_files
            and sha256_file(dest_path) == prev_files[filename]
            and (expected is None or prev_files[filename] == expected.lower())
        )
        if can_reuse:
            digest = prev_files[filename]
        else:
            all_cached = False
            digest = _download_url_to_file(
                url,
                dest_path,
                timeout_seconds=timeout_seconds,
                expected_sha256=expected,
            )
        file_digests[filename] = digest

        if spec.archive_format == "tar.gz":
            extract_dir = dataset_dir / "extracted"
            if force or not extract_dir.exists() or not can_reuse:
                extracted = safe_extract_tar(dest_path, extract_dir)
            else:
                extracted = sorted(
                    p for p in extract_dir.rglob("*") if p.is_file()
                )
            for ext_path in extracted:
                rel = ext_path.relative_to(dataset_dir).as_posix()
                extracted_digests[rel] = sha256_file(ext_path)

    all_digests = dict(file_digests)
    all_digests.update(extracted_digests)
    entry: dict[str, Any] = {
        "dataset_id": dataset_id,
        "track": spec.track,
        "license": spec.license,
        "citation_arxiv": spec.citation_arxiv,
        "archive_format": spec.archive_format,
        "fetched_at_utc": _utc_now_iso(),
        "cached": all_cached,
        "files": file_digests,
        "extracted_files": extracted_digests,
        "dataset_sha256": compute_aggregate_sha256(all_digests),
    }
    manifest.setdefault("datasets", {})[dataset_id] = entry
    manifest["schema_version"] = CACHE_MANIFEST_VERSION
    save_cache_manifest(base_cache, manifest)
    return entry


def get_dataset_cache_status(
    dataset_id: str,
    cache_dir: pathlib.Path | str | None = None,
) -> dict[str, Any]:
    """Inspect whether a dataset is present in the local benchmark cache.

    Args:
        dataset_id: Key in `DATASET_REGISTRY` or `FIXTURE_DATASET_IDS`.
        cache_dir: Optional local cache directory override.

    Returns:
        Dictionary with `dataset_id`, `cached`, `dataset_sha256`, and
        `cache_path`.
    """
    if dataset_id in FIXTURE_DATASET_IDS:
        return {
            "dataset_id": dataset_id,
            "cached": True,
            "dataset_sha256": get_dataset_sha256(dataset_id),
            "cache_path": str(FIXTURES_DIR),
        }
    base_cache = resolve_cache_dir(cache_dir)
    manifest = load_cache_manifest(base_cache)
    entry = manifest.get("datasets", {}).get(dataset_id)
    dataset_dir = base_cache / dataset_id
    if not isinstance(entry, dict) or not dataset_dir.exists():
        return {
            "dataset_id": dataset_id,
            "cached": False,
            "dataset_sha256": None,
            "cache_path": str(dataset_dir),
        }
    files = entry.get("files", {})
    present = bool(files) and all(
        (dataset_dir / name).is_file() for name in files
    )
    return {
        "dataset_id": dataset_id,
        "cached": present,
        "dataset_sha256": entry.get("dataset_sha256") if present else None,
        "cache_path": str(dataset_dir),
    }


# %%
def _iter_jsonl(path: pathlib.Path) -> Iterator[dict[str, Any]]:
    """Stream JSON objects from a `.jsonl` or `.jsonl.gz` file."""
    opener: Any = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line_num, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"Malformed JSONL at {path}:{line_num}: {error}"
                ) from error
            if not isinstance(record, dict):
                raise ValueError(
                    f"Expected JSON object at {path}:{line_num}, "
                    f"got {type(record).__name__}"
                )
            yield record


def normalize_claim_label(label: str) -> str:
    """Normalize a Track B dataset label to the canonical 3-way vocabulary.

    Args:
        label: Raw dataset stance label (e.g., `"SUPPORT"`, `"REFUTES"`,
            `"NEUTRAL"`, `"NEI"`).

    Returns:
        One of `"SUPPORTS"`, `"CONTRADICTS"`, or `"UNSUPPORTED"`.

    Raises:
        ValueError: If `label` does not map to a known canonical class.
    """
    key = label.strip().upper().replace(" ", "_")
    canonical = _CLAIM_LABEL_MAP.get(key)
    if canonical is None:
        raise ValueError(f"Unknown Track B claim label: {label!r}")
    return canonical


# %%
def load_hallmark_jsonl(
    path: pathlib.Path | str,
    *,
    dataset: str = "hallmark_v1.2",
    split: str = "dev_public",
) -> list[RefBenchmarkItem]:
    """Load HALLMARK v1.2 JSONL records into `RefBenchmarkItem` instances.

    Preserves `bibtex_key` verbatim as `item_id` so hex hash keys are never
    modified.

    Args:
        path: Path to a HALLMARK `.jsonl` file.
        dataset: Dataset identifier stored on each item.
        split: Split name stored on each item.

    Returns:
        List of normalized `RefBenchmarkItem` objects in file order.

    Raises:
        FileNotFoundError: If `path` does not exist.
        ValueError: If a record is missing required fields or has an invalid
            label.
    """
    file_path = pathlib.Path(path)
    items: list[RefBenchmarkItem] = []
    for idx, rec in enumerate(_iter_jsonl(file_path)):
        label_raw = str(rec.get("label", "")).strip().upper()
        if label_raw == "HALLUCINATED":
            is_hallucinated = True
        elif label_raw == "VALID":
            is_hallucinated = False
        else:
            raise ValueError(
                f"Invalid HALLMARK label at {file_path} row {idx}: "
                f"{label_raw!r}"
            )
        bibtex_key = str(rec.get("bibtex_key") or "").strip()
        if not bibtex_key:
            raise ValueError(f"Missing bibtex_key at {file_path} row {idx}")
        raw_fields = rec.get("fields") or {}
        fields = {
            str(k): str(v) for k, v in raw_fields.items() if v is not None
        }
        raw_subtests = rec.get("subtests") or {}
        subtests: dict[str, bool | None] = {
            str(k): (bool(v) if v is not None else None)
            for k, v in raw_subtests.items()
        }
        raw_tier = rec.get("tier")
        tier = int(raw_tier) if raw_tier is not None else None
        category = (
            "valid"
            if not is_hallucinated
            else str(rec.get("hallucination_type") or "unknown").strip()
        )
        bibtex_type_raw = rec.get("bibtex_type")
        bibtex_type = (
            str(bibtex_type_raw).strip()
            if bibtex_type_raw is not None
            else None
        )
        items.append(
            RefBenchmarkItem(
                item_id=bibtex_key,
                dataset=dataset,
                split=split,
                is_hallucinated=is_hallucinated,
                category=category,
                tier=tier,
                bibtex_type=bibtex_type,
                fields=fields,
                raw_citation=None,
                subtests=subtests,
            )
        )
    return items


def load_citeaudit_json(
    path: pathlib.Path | str,
    *,
    dataset: str = "citeaudit",
    split: str = "all",
) -> list[RefBenchmarkItem]:
    """Load CiteAudit raw-citation JSON records into `RefBenchmarkItem` objects.

    Args:
        path: Path to CiteAudit `benchmark.json` (either `{"data": [...]}` or a
            JSON list).
        dataset: Dataset identifier stored on each item.
        split: One of `"all"`, `"realworld"`, or `"generated"`.

    Returns:
        List of normalized `RefBenchmarkItem` objects.

    Raises:
        FileNotFoundError: If `path` does not exist.
        ValueError: If the JSON structure or `split` is invalid.
    """
    if split not in {"all", "realworld", "generated"}:
        raise ValueError(
            f"Unsupported CiteAudit split={split!r}; "
            "expected 'all', 'realworld', or 'generated'"
        )
    file_path = pathlib.Path(path)
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    records = raw.get("data") if isinstance(raw, dict) else raw
    if not isinstance(records, list):
        raise ValueError(
            f"Expected list or {{'data': [...]}} in CiteAudit file {file_path}"
        )

    items: list[RefBenchmarkItem] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(
                f"Expected object in CiteAudit file {file_path} at index {idx}"
            )
        source_type = str(rec.get("source_type") or "unknown").strip()
        if split != "all" and source_type != split:
            continue
        if "GT" not in rec or not isinstance(rec["GT"], bool):
            raise ValueError(
                f"Missing boolean GT in CiteAudit file {file_path} index {idx}"
            )
        item_id = (
            str(rec["id"]).strip()
            if rec.get("id") is not None
            else f"{dataset}:{idx:05d}"
        )
        citation = str(rec.get("citation") or "").strip()
        items.append(
            RefBenchmarkItem(
                item_id=item_id,
                dataset=dataset,
                split=split,
                is_hallucinated=not rec["GT"],
                category=source_type,
                tier=None,
                bibtex_type=None,
                fields={},
                raw_citation=citation,
                subtests={},
            )
        )
    return items


def _iter_paperaudit_records(
    input_path: pathlib.Path,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield `(source_stem, error_record)` pairs from PaperAudit JSON files."""
    if input_path.is_file():
        files = [input_path]
    elif input_path.is_dir():
        files = sorted(
            p
            for p in input_path.rglob("*")
            if p.is_file() and p.suffix in {".json", ".jsonl"}
        )
    else:
        raise FileNotFoundError(
            f"PaperAudit input path not found: {input_path}"
        )

    for file_path in files:
        if file_path.suffix == ".jsonl":
            for rec in _iter_jsonl(file_path):
                yield file_path.stem, rec
            continue
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict):
                    yield file_path.stem, entry
        elif isinstance(raw, dict):
            nested = None
            for key in ("errors", "findings", "annotations", "data"):
                if isinstance(raw.get(key), list):
                    nested = raw[key]
                    break
            if nested is not None:
                for entry in nested:
                    if isinstance(entry, dict):
                        yield file_path.stem, entry
            else:
                yield file_path.stem, raw


def load_paperaudit_local(
    input_dir: pathlib.Path | str,
    *,
    error_types: Sequence[str] | None = None,
    split: str = "local",
) -> list[RefBenchmarkItem]:
    """Load local PaperAudit-Bench shards for Track A citation fabrication.

    Args:
        input_dir: Directory (or single JSON/JSONL file) containing PaperAudit
            annotation shards.
        error_types: Optional allowed `error_type` values. Defaults to
            `("reference_background_fabrication",)`.
        split: Split label stored on returned items.

    Returns:
        List of `RefBenchmarkItem` instances extracted from matching shards.

    Raises:
        FileNotFoundError: If `input_dir` does not exist.
    """
    allowed = (
        frozenset(error_types)
        if error_types is not None
        else frozenset({"reference_background_fabrication"})
    )
    items: list[RefBenchmarkItem] = []
    for idx, (stem, rec) in enumerate(
        _iter_paperaudit_records(pathlib.Path(input_dir))
    ):
        err_type = str(rec.get("error_type") or "").strip()
        if allowed and err_type not in allowed:
            continue
        raw_is_error = rec.get("is_error")
        if isinstance(raw_is_error, bool):
            is_hallucinated = raw_is_error
        else:
            label_str = str(rec.get("label") or "").strip().upper()
            is_hallucinated = label_str != "VALID"
        raw_citation = str(
            rec.get("error_location") or rec.get("citation") or ""
        ).strip()
        item_id = (
            str(rec["id"]).strip()
            if rec.get("id") is not None
            else f"paperaudit:{stem}:{idx:05d}"
        )
        items.append(
            RefBenchmarkItem(
                item_id=item_id,
                dataset="paperaudit_local",
                split=split,
                is_hallucinated=is_hallucinated,
                category=err_type or "reference_background_fabrication",
                tier=None,
                bibtex_type=None,
                fields={},
                raw_citation=raw_citation,
                subtests={},
            )
        )
    return items


def load_refchecker_export(
    path: pathlib.Path | str,
    *,
    split: str = "export",
) -> list[RefBenchmarkItem]:
    """Load a RefChecker JSON or JSONL export into `RefBenchmarkItem` records.

    Skips entries whose verdict is `UNCERTAIN` when no explicit boolean
    ground truth is present; maps `LIKELY` to `is_hallucinated=True` and
    `UNLIKELY` to `is_hallucinated=False`.

    Args:
        path: Path to a RefChecker JSON or JSONL export file.
        split: Split label stored on returned items.

    Returns:
        List of normalized `RefBenchmarkItem` records.

    Raises:
        FileNotFoundError: If `path` does not exist.
        ValueError: If the file format is invalid.
    """
    file_path = pathlib.Path(path)
    if file_path.suffix == ".jsonl":
        records: list[dict[str, Any]] = list(_iter_jsonl(file_path))
    else:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            nested = (
                raw.get("references") or raw.get("results") or raw.get("data")
            )
            if not isinstance(nested, list):
                raise ValueError(
                    f"Unsupported RefChecker JSON structure in {file_path}"
                )
            records = [r for r in nested if isinstance(r, dict)]
        elif isinstance(raw, list):
            records = [r for r in raw if isinstance(r, dict)]
        else:
            raise ValueError(f"Unsupported RefChecker JSON root in {file_path}")

    items: list[RefBenchmarkItem] = []
    for idx, rec in enumerate(records):
        verdict = (
            str(rec.get("verdict") or rec.get("status") or "").strip().upper()
        )
        if isinstance(rec.get("is_hallucinated"), bool):
            is_hallucinated = rec["is_hallucinated"]
        elif verdict == "LIKELY":
            is_hallucinated = True
        elif verdict == "UNLIKELY":
            is_hallucinated = False
        else:
            continue
        raw_citation = str(
            rec.get("raw_citation")
            or rec.get("citation")
            or rec.get("reference")
            or ""
        ).strip()
        item_id = (
            str(rec["id"]).strip()
            if rec.get("id") is not None
            else f"refchecker:{idx:05d}"
        )
        category = str(
            rec.get("category") or rec.get("error_type") or verdict.lower()
        )
        items.append(
            RefBenchmarkItem(
                item_id=item_id,
                dataset="refchecker_export",
                split=split,
                is_hallucinated=is_hallucinated,
                category=category,
                tier=None,
                bibtex_type=None,
                fields={},
                raw_citation=raw_citation,
                subtests={},
            )
        )
    return items


# %%
def build_corpus_byte_index(corpus_path: pathlib.Path | str) -> dict[str, int]:
    """Build a `{doc_id: byte_offset}` index for a plain JSONL corpus file.

    Enables O(1) random access over large corpora such as SciFact-Open (500K
    abstracts) without loading all document texts into memory.

    Args:
        corpus_path: Path to an uncompressed `.jsonl` corpus file.

    Returns:
        Dictionary mapping string `doc_id` to starting byte offset in the file.

    Raises:
        FileNotFoundError: If `corpus_path` does not exist.
        ValueError: If a line is malformed JSON or missing `doc_id`.
    """
    path = pathlib.Path(corpus_path)
    offsets: dict[str, int] = {}
    with path.open("rb") as handle:
        while True:
            offset = handle.tell()
            raw_line = handle.readline()
            if not raw_line:
                break
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                rec = json.loads(stripped.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ValueError(
                    f"Malformed corpus line at {path} offset {offset}: {error}"
                ) from error
            doc_id = rec.get("doc_id")
            if doc_id is None:
                raise ValueError(f"Missing doc_id at {path} offset {offset}")
            offsets[str(doc_id)] = offset
    return offsets


def read_corpus_doc_at_offset(
    corpus_path: pathlib.Path | str,
    offset: int,
) -> dict[str, Any]:
    """Read and parse a single corpus JSONL document at a known byte offset.

    Args:
        corpus_path: Path to an uncompressed `.jsonl` corpus file.
        offset: Starting byte offset returned by `build_corpus_byte_index`.

    Returns:
        Parsed corpus document dictionary.

    Raises:
        FileNotFoundError: If `corpus_path` does not exist.
        ValueError: If the line at `offset` is empty or invalid JSON.
    """
    path = pathlib.Path(corpus_path)
    with path.open("rb") as handle:
        handle.seek(offset)
        raw_line = handle.readline()
    if not raw_line.strip():
        raise ValueError(f"Empty line at {path} offset {offset}")
    rec = json.loads(raw_line.decode("utf-8"))
    if not isinstance(rec, dict):
        raise ValueError(f"Expected JSON object at {path} offset {offset}")
    return rec


def stream_corpus_for_doc_ids(
    corpus_path: pathlib.Path | str,
    needed_doc_ids: Collection[str],
) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Stream a SciFact/SciFact-Open corpus and retain only requested doc IDs.

    Supports both plain `.jsonl` and `.jsonl.gz` files in a single streaming
    pass so 500K-abstract corpora never need to be loaded wholly into memory.

    Args:
        corpus_path: Path to `corpus.jsonl` or `corpus.jsonl.gz`.
        needed_doc_ids: Set of string document IDs to retain.

    Returns:
        Mapping of `doc_id` to `(title, tuple_of_sentences)`.
    """
    if not needed_doc_ids:
        return {}
    path = pathlib.Path(corpus_path)
    remaining = set(needed_doc_ids)
    docs: dict[str, tuple[str, tuple[str, ...]]] = {}
    for rec in _iter_jsonl(path):
        doc_id = str(rec.get("doc_id", ""))
        if doc_id not in remaining:
            continue
        title = str(rec.get("title") or "").strip()
        raw_abstract = rec.get("abstract") or []
        sentences = tuple(str(sent) for sent in raw_abstract)
        docs[doc_id] = (title, sentences)
        remaining.discard(doc_id)
        if not remaining:
            break
    return docs


def _collect_scifact_claim_doc_ids(
    claim_rec: Mapping[str, Any],
) -> list[str]:
    """Return ordered unique document IDs paired with one SciFact claim."""
    seen: set[str] = set()
    ordered: list[str] = []
    for raw_id in claim_rec.get("cited_doc_ids") or []:
        doc_id = str(raw_id)
        if doc_id not in seen:
            seen.add(doc_id)
            ordered.append(doc_id)
    evidence = claim_rec.get("evidence") or {}
    if isinstance(evidence, Mapping):
        for raw_key in sorted(evidence, key=str):
            doc_id = str(raw_key)
            if doc_id not in seen:
                seen.add(doc_id)
                ordered.append(doc_id)
    return ordered


def _parse_scifact_evidence_entry(
    entries: Sequence[Mapping[str, Any]],
) -> tuple[str, tuple[tuple[int, ...], ...]]:
    """Extract canonical label and rationale sentence tuples for one doc."""
    if not entries:
        return "UNSUPPORTED", ()
    first_label = str(entries[0].get("label") or "").strip()
    gold_label = normalize_claim_label(first_label)
    rationales: list[tuple[int, ...]] = []
    for entry in entries:
        sents = entry.get("sentences") or []
        if sents:
            rationales.append(tuple(int(idx) for idx in sents))
    return gold_label, tuple(rationales)


def load_scifact(
    corpus_path: pathlib.Path | str,
    claims_path: pathlib.Path | str,
    *,
    dataset: str = "scifact",
    split: str = "dev",
) -> list[ClaimBenchmarkItem]:
    """Load SciFact or SciFact-Open JSONL files into `ClaimBenchmarkItem` pairs.

    Streams `corpus_path` to keep only documents referenced by `claims_path`,
    making this safe for both SciFact (5K abstracts) and SciFact-Open (500K
    abstracts). Expands each claim over its `cited_doc_ids` and `evidence`
    keys; claims with neither are skipped in cited-pair mode.

    Args:
        corpus_path: Path to `corpus.jsonl` (or `.jsonl.gz`).
        claims_path: Path to `claims_<split>.jsonl` (or `claims.jsonl`).
        dataset: Dataset identifier stored on each item.
        split: Split name stored on each item.

    Returns:
        List of normalized `ClaimBenchmarkItem` records.

    Raises:
        FileNotFoundError: If `corpus_path` or `claims_path` does not exist.
        ValueError: If JSONL records are malformed or contain unknown labels.
    """
    claims = list(_iter_jsonl(pathlib.Path(claims_path)))
    needed_doc_ids: set[str] = set()
    claim_doc_lists: list[tuple[dict[str, Any], list[str]]] = []
    for rec in claims:
        doc_ids = _collect_scifact_claim_doc_ids(rec)
        if not doc_ids:
            continue
        needed_doc_ids.update(doc_ids)
        claim_doc_lists.append((rec, doc_ids))

    corpus = stream_corpus_for_doc_ids(corpus_path, needed_doc_ids)
    items: list[ClaimBenchmarkItem] = []
    for rec, doc_ids in claim_doc_lists:
        claim_id = str(rec["id"])
        claim_text = str(rec.get("claim") or "").strip()
        evidence = rec.get("evidence") or {}
        for doc_id in doc_ids:
            doc_entry = corpus.get(doc_id)
            if doc_entry is None:
                continue
            doc_title, doc_sentences = doc_entry
            doc_evidence = (
                evidence.get(doc_id) if isinstance(evidence, Mapping) else None
            )
            if doc_evidence:
                gold_label, gold_rationales = _parse_scifact_evidence_entry(
                    doc_evidence
                )
            else:
                gold_label = "UNSUPPORTED"
                gold_rationales = ()
            items.append(
                ClaimBenchmarkItem(
                    pair_id=f"{claim_id}:{doc_id}",
                    claim_id=claim_id,
                    doc_id=doc_id,
                    dataset=dataset,
                    split=split,
                    claim=claim_text,
                    doc_title=doc_title,
                    doc_sentences=doc_sentences,
                    gold_label=gold_label,
                    gold_rationales=gold_rationales,
                    gold_fine_label=None,
                )
            )
    return items


def load_scifact_open(
    corpus_path: pathlib.Path | str,
    claims_path: pathlib.Path | str,
    *,
    split: str = "all",
) -> list[ClaimBenchmarkItem]:
    """Load SciFact-Open via single-pass streaming corpus lookup.

    Args:
        corpus_path: Path to SciFact-Open `corpus.jsonl` (or `.jsonl.gz`).
        claims_path: Path to SciFact-Open `claims.jsonl`.
        split: Split label stored on returned items.

    Returns:
        List of normalized `ClaimBenchmarkItem` records.
    """
    return load_scifact(
        corpus_path,
        claims_path,
        dataset="scifact_open",
        split=split,
    )


def _match_evidence_sentences(
    abstract_sentences: Sequence[str],
    evidence_items: Sequence[Any],
) -> tuple[int, ...]:
    """Match HealthVer evidence strings/indices to 0-based abstract indices."""
    exact_map: dict[str, int] = {}
    norm_map: dict[str, int] = {}
    for idx, sent in enumerate(abstract_sentences):
        exact_map.setdefault(sent, idx)
        norm = _WHITESPACE_RE.sub(" ", sent).strip()
        norm_map.setdefault(norm, idx)

    matched: list[int] = []
    for ev in evidence_items:
        if isinstance(ev, int) and 0 <= ev < len(abstract_sentences):
            matched.append(ev)
            continue
        ev_str = str(ev)
        idx_found = exact_map.get(ev_str)
        if idx_found is None:
            norm_ev = _WHITESPACE_RE.sub(" ", ev_str).strip()
            idx_found = norm_map.get(norm_ev)
        if idx_found is not None:
            matched.append(idx_found)
    return tuple(sorted(set(matched)))


def load_healthver_jsonl(
    path: pathlib.Path | str,
    *,
    dataset: str = "healthver",
    split: str = "val",
) -> list[ClaimBenchmarkItem]:
    """Load HealthVer entailment JSONL records into `ClaimBenchmarkItem` pairs.

    Normalizes `SUPPORTS`, `REFUTES`, and `NEUTRAL`/`NEI` to canonical 3-way
    labels and maps evidence strings back to exact 0-based indices in
    `doc_sentences`.

    Args:
        path: Path to a HealthVer JSONL split file.
        dataset: Dataset identifier stored on each item.
        split: Split name stored on each item.

    Returns:
        List of normalized `ClaimBenchmarkItem` records.

    Raises:
        FileNotFoundError: If `path` does not exist.
        ValueError: If records are malformed or have unknown verdict labels.
    """
    items: list[ClaimBenchmarkItem] = []
    for idx, rec in enumerate(_iter_jsonl(pathlib.Path(path))):
        claim_id = str(rec.get("claim_id", idx))
        doc_id = str(rec.get("abstract_id", rec.get("doc_id", idx)))
        claim_text = str(rec.get("claim") or "").strip()
        doc_title = str(rec.get("title") or "").strip()
        raw_abstract = rec.get("abstract") or []
        doc_sentences = tuple(str(sent) for sent in raw_abstract)
        verdict_raw = str(rec.get("verdict") or rec.get("label") or "").strip()
        gold_label = normalize_claim_label(verdict_raw)
        raw_evidence = rec.get("evidence") or []
        if gold_label != "UNSUPPORTED" and raw_evidence:
            matched = _match_evidence_sentences(doc_sentences, raw_evidence)
            gold_rationales: tuple[tuple[int, ...], ...] = (
                (matched,) if matched else ()
            )
        else:
            gold_rationales = ()
        items.append(
            ClaimBenchmarkItem(
                pair_id=f"{claim_id}:{doc_id}",
                claim_id=claim_id,
                doc_id=doc_id,
                dataset=dataset,
                split=split,
                claim=claim_text,
                doc_title=doc_title,
                doc_sentences=doc_sentences,
                gold_label=gold_label,
                gold_rationales=gold_rationales,
                gold_fine_label=None,
            )
        )
    return items


def load_paperaudit_claims_local(
    input_dir: pathlib.Path | str,
    *,
    error_types: Sequence[str] | None = None,
    split: str = "local",
) -> list[ClaimBenchmarkItem]:
    """Load local PaperAudit shards as Track B `ClaimBenchmarkItem` records.

    Args:
        input_dir: Directory or JSON/JSONL file with PaperAudit annotations.
        error_types: Allowed `error_type` values; defaults to
            `("claim_distortion", "reference_background_fabrication")`.
        split: Split label stored on returned items.

    Returns:
        List of `ClaimBenchmarkItem` records with evidence quote sentences.
    """
    allowed = (
        frozenset(error_types)
        if error_types is not None
        else frozenset({"claim_distortion", "reference_background_fabrication"})
    )
    items: list[ClaimBenchmarkItem] = []
    for idx, (stem, rec) in enumerate(
        _iter_paperaudit_records(pathlib.Path(input_dir))
    ):
        err_type = str(rec.get("error_type") or "").strip()
        if allowed and err_type not in allowed:
            continue
        claim_text = str(rec.get("error_location") or "").strip()
        ev_blocks = rec.get("evidence") or []
        sentences = tuple(
            str(block.get("quote") or "").strip()
            for block in ev_blocks
            if isinstance(block, Mapping) and block.get("quote")
        )
        if not claim_text or not sentences:
            continue
        claim_id = f"{stem}_{idx}"
        doc_id = str(rec.get("section_location") or "section")
        gold_label = (
            "CONTRADICTS" if err_type == "claim_distortion" else "UNSUPPORTED"
        )
        rationale = tuple(range(len(sentences)))
        gold_rationales: tuple[tuple[int, ...], ...] = (
            (rationale,) if gold_label != "UNSUPPORTED" else ()
        )
        items.append(
            ClaimBenchmarkItem(
                pair_id=f"{claim_id}:{doc_id}",
                claim_id=claim_id,
                doc_id=doc_id,
                dataset="paperaudit_local",
                split=split,
                claim=claim_text,
                doc_title=doc_id,
                doc_sentences=sentences,
                gold_label=gold_label,
                gold_rationales=gold_rationales,
                gold_fine_label=err_type,
            )
        )
    return items


# %%
def _find_extracted_file(
    dataset_dir: pathlib.Path,
    candidates: Sequence[str],
) -> pathlib.Path:
    """Find the first matching file inside a dataset cache directory."""
    for name in candidates:
        direct = dataset_dir / name
        if direct.is_file():
            return direct
    for name in candidates:
        matches = sorted(dataset_dir.rglob(name))
        if matches:
            return matches[0]
    joined = ", ".join(candidates)
    raise FileNotFoundError(
        f"Expected one of [{joined}] under {dataset_dir}; "
        "run fetch_dataset() first."
    )


def load_track_a_dataset(
    dataset_id: str,
    *,
    split: str | None = None,
    cache_dir: pathlib.Path | str | None = None,
    input_dir: pathlib.Path | str | None = None,
) -> list[RefBenchmarkItem]:
    """Load any supported Track A dataset or offline fixture.

    Args:
        dataset_id: One of `"hallmark_v1.2"`, `"citeaudit"`,
            `"paperaudit_local"`, `"hallmark_mini"`, or `"citeaudit_mini"`.
        split: Optional split name; defaults to the dataset's `default_split`.
        cache_dir: Optional local cache directory override.
        input_dir: Required when `dataset_id == "paperaudit_local"`.

    Returns:
        List of normalized `RefBenchmarkItem` records.

    Raises:
        ValueError: If `dataset_id` is unsupported for Track A or `input_dir`
            is omitted for `"paperaudit_local"`.
        FileNotFoundError: If cached dataset files have not been fetched.
    """
    if dataset_id == "hallmark_mini":
        return load_hallmark_jsonl(
            FIXTURES_DIR / "hallmark_mini.jsonl",
            dataset="hallmark_mini",
            split=split or "mini",
        )
    if dataset_id == "citeaudit_mini":
        return load_citeaudit_json(
            FIXTURES_DIR / "citeaudit_mini.json",
            dataset="citeaudit_mini",
            split=split or "all",
        )
    if dataset_id == "paperaudit_local":
        if input_dir is None:
            raise ValueError(
                "paperaudit_local requires input_dir pointing to local shards"
            )
        return load_paperaudit_local(input_dir, split=split or "local")

    base_cache = resolve_cache_dir(cache_dir)
    if dataset_id == "hallmark_v1.2":
        chosen_split = split or DATASET_REGISTRY[dataset_id].default_split
        path = base_cache / dataset_id / f"{chosen_split}.jsonl"
        return load_hallmark_jsonl(path, dataset=dataset_id, split=chosen_split)
    if dataset_id == "citeaudit":
        chosen_split = split or DATASET_REGISTRY[dataset_id].default_split
        path = base_cache / dataset_id / "benchmark.json"
        return load_citeaudit_json(path, dataset=dataset_id, split=chosen_split)
    raise ValueError(f"Unsupported Track A dataset_id={dataset_id!r}")


def load_track_b_dataset(
    dataset_id: str,
    *,
    split: str | None = None,
    cache_dir: pathlib.Path | str | None = None,
    input_dir: pathlib.Path | str | None = None,
) -> list[ClaimBenchmarkItem]:
    """Load any supported Track B dataset or offline fixture.

    Args:
        dataset_id: One of `"scifact"`, `"scifact_open"`, `"healthver"`,
            `"scifact_mini"`, or `"paperaudit_local"`.
        split: Optional split name; defaults to the dataset's `default_split`.
        cache_dir: Optional local cache directory override.
        input_dir: Required when `dataset_id == "paperaudit_local"`.

    Returns:
        List of normalized `ClaimBenchmarkItem` records.

    Raises:
        ValueError: If `dataset_id` is unsupported for Track B or `input_dir`
            is omitted for `"paperaudit_local"`.
        FileNotFoundError: If cached dataset files have not been fetched.
    """
    if dataset_id == "scifact_mini":
        return load_scifact(
            FIXTURES_DIR / "scifact_mini_corpus.jsonl",
            FIXTURES_DIR / "scifact_mini_claims.jsonl",
            dataset="scifact_mini",
            split=split or "mini",
        )
    if dataset_id == "paperaudit_local":
        if input_dir is None:
            raise ValueError(
                "paperaudit_local requires input_dir pointing to local shards"
            )
        return load_paperaudit_claims_local(input_dir, split=split or "local")

    base_cache = resolve_cache_dir(cache_dir)
    dataset_dir = base_cache / dataset_id
    if dataset_id == "scifact":
        chosen_split = split or DATASET_REGISTRY[dataset_id].default_split
        corpus = _find_extracted_file(
            dataset_dir, ("corpus.jsonl", "corpus.jsonl.gz")
        )
        claims = _find_extracted_file(
            dataset_dir, (f"claims_{chosen_split}.jsonl",)
        )
        return load_scifact(
            corpus, claims, dataset=dataset_id, split=chosen_split
        )
    if dataset_id == "scifact_open":
        chosen_split = split or DATASET_REGISTRY[dataset_id].default_split
        corpus = _find_extracted_file(
            dataset_dir, ("corpus.jsonl", "corpus.jsonl.gz")
        )
        claims = _find_extracted_file(
            dataset_dir, ("claims.jsonl", "claims_test.jsonl")
        )
        return load_scifact_open(corpus, claims, split=chosen_split)
    if dataset_id == "healthver":
        chosen_split = split or DATASET_REGISTRY[dataset_id].default_split
        filename_candidates = (
            ("dev.jsonl", "val.jsonl")
            if chosen_split in {"val", "dev"}
            else (f"{chosen_split}.jsonl",)
        )
        path = _find_extracted_file(dataset_dir, filename_candidates)
        return load_healthver_jsonl(
            path, dataset=dataset_id, split=chosen_split
        )
    raise ValueError(f"Unsupported Track B dataset_id={dataset_id!r}")


def get_dataset_sha256(
    dataset_id: str,
    *,
    split: str | None = None,
    cache_dir: pathlib.Path | str | None = None,
) -> str:
    """Compute or retrieve the SHA-256 provenance digest for a dataset.

    Args:
        dataset_id: Dataset or offline fixture identifier.
        split: Optional split name (used for single-file splits).
        cache_dir: Optional local cache directory override.

    Returns:
        64-character lowercase hex SHA-256 digest.

    Raises:
        FileNotFoundError: If the underlying files are not present locally.
        ValueError: If `dataset_id` is unknown.
    """
    del split  # Unused; digest covers the dataset files or manifest entry.
    if dataset_id == "hallmark_mini":
        return sha256_file(FIXTURES_DIR / "hallmark_mini.jsonl")
    if dataset_id == "citeaudit_mini":
        return sha256_file(FIXTURES_DIR / "citeaudit_mini.json")
    if dataset_id == "scifact_mini":
        return compute_aggregate_sha256(
            {
                "scifact_mini_corpus.jsonl": sha256_file(
                    FIXTURES_DIR / "scifact_mini_corpus.jsonl"
                ),
                "scifact_mini_claims.jsonl": sha256_file(
                    FIXTURES_DIR / "scifact_mini_claims.jsonl"
                ),
            }
        )
    if dataset_id not in DATASET_REGISTRY:
        raise ValueError(f"Unknown dataset_id={dataset_id!r}")
    base_cache = resolve_cache_dir(cache_dir)
    manifest = load_cache_manifest(base_cache)
    entry = manifest.get("datasets", {}).get(dataset_id)
    if isinstance(entry, dict) and isinstance(entry.get("dataset_sha256"), str):
        return str(entry["dataset_sha256"])
    dataset_dir = base_cache / dataset_id
    if not dataset_dir.exists():
        raise FileNotFoundError(
            f"Dataset {dataset_id!r} not found in cache {base_cache}"
        )
    digests = {
        p.relative_to(dataset_dir).as_posix(): sha256_file(p)
        for p in sorted(dataset_dir.rglob("*"))
        if p.is_file()
    }
    return compute_aggregate_sha256(digests)
