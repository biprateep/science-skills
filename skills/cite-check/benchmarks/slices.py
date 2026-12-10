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
"""Deterministic stratified sampling and pinned slice manifest management.

Supports `smoke`, `dev`, `full`, custom-size slices, and checked-in JSON
slice manifests (`slices/*.json`), computing a canonical `slice_sha256` over
the exact ordered list of evaluated item or pair IDs so baseline/candidate
comparisons are guaranteed apples-to-apples.
"""

from collections.abc import Callable, Mapping, Sequence
import dataclasses
import hashlib
import json
import math
import os
import pathlib
import random
import tempfile
from typing import Any, TypeVar

# %%
DEFAULT_SEED: int = 20261209
SLICE_MANIFEST_VERSION: int = 1
SMOKE_DEFAULT_SIZE: int = 16
DEFAULT_SLICES_DIR: pathlib.Path = (
    pathlib.Path(__file__).resolve().parent / "slices"
)
DEV_DEFAULT_SIZES: dict[str, int] = {
    "hallmark_v1.2": 150,
    "citeaudit": 150,
    "scifact": 150,
    "scifact_open": 150,
    "healthver": 150,
}

_ItemT = TypeVar("_ItemT")


# %%
@dataclasses.dataclass(frozen=True)
class SliceManifest:
    """Pinned deterministic benchmark slice manifest.

    Attributes:
        schema_version: Manifest schema version (must be `1`).
        dataset: Canonical dataset identifier.
        split: Split name within `dataset`.
        slice_name: Logical slice name (e.g., `"smoke"`, `"dev"`, `"full"`).
        seed: PRNG seed used to build the slice.
        stratify_by: Tuple of field names describing the stratification key.
        item_ids: Exact ordered tuple of selected `item_id` or `pair_id` keys.
        slice_sha256: Lowercase hex SHA-256 over the ordered `item_ids`.
        total_source_items: Count of items in the source split prior to slicing.
        strata_counts: Mapping from stratum key to selected item count.
    """

    schema_version: int
    dataset: str
    split: str
    slice_name: str
    seed: int
    stratify_by: tuple[str, ...]
    item_ids: tuple[str, ...]
    slice_sha256: str
    total_source_items: int
    strata_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the manifest to a JSON-compatible dictionary."""
        return {
            "schema_version": self.schema_version,
            "dataset": self.dataset,
            "split": self.split,
            "slice_name": self.slice_name,
            "seed": self.seed,
            "stratify_by": list(self.stratify_by),
            "item_ids": list(self.item_ids),
            "slice_sha256": self.slice_sha256,
            "total_source_items": self.total_source_items,
            "strata_counts": dict(sorted(self.strata_counts.items())),
        }


# %%
def extract_item_id(item: Any) -> str:
    """Extract the unique identifier from a Track A or Track B benchmark item.

    Args:
        item: A `RefBenchmarkItem`, `ClaimBenchmarkItem`, or mapping with
            `item_id` or `pair_id`.

    Returns:
        Stable string identifier for `item`.

    Raises:
        ValueError: If neither `item_id` nor `pair_id` is found.
    """
    if isinstance(item, Mapping):
        raw_id = item.get("item_id") or item.get("pair_id")
    else:
        raw_id = getattr(item, "item_id", None) or getattr(
            item, "pair_id", None
        )
    if raw_id is None or not str(raw_id):
        raise ValueError(f"Benchmark item is missing item_id/pair_id: {item!r}")
    return str(raw_id)


def compute_slice_sha256(item_ids: Sequence[str]) -> str:
    """Compute the canonical SHA-256 digest over an ordered ID sequence.

    Encodes `list(item_ids)` as compact ASCII JSON so ID order is preserved
    unambiguously regardless of characters inside individual IDs.

    Args:
        item_ids: Ordered sequence of item or pair IDs.

    Returns:
        64-character lowercase hex SHA-256 digest.
    """
    canonical = json.dumps(
        [str(item_id) for item_id in item_ids],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def default_stratum_key(item: Any) -> str:
    """Derive the default stratification key for a Track A or Track B item.

    For Track A items (`is_hallucinated`), stratifies by
    `(label, category, tier)`. For Track B items (`gold_label`), stratifies by
    `(gold_label, gold_fine_label)`.

    Args:
        item: Benchmark item dataclass or dictionary.

    Returns:
        Deterministic string stratum key.
    """
    if isinstance(item, Mapping):
        has_halluc = "is_hallucinated" in item
        if has_halluc:
            label = "HALLUCINATED" if item["is_hallucinated"] else "VALID"
            category = str(item.get("category") or "unknown")
            tier = item.get("tier")
            return f"{label}|{category}|tier={tier}"
        gold_label = str(item.get("gold_label") or "unknown")
        fine = item.get("gold_fine_label")
        return f"{gold_label}|{fine}" if fine else gold_label

    if hasattr(item, "is_hallucinated"):
        label = "HALLUCINATED" if item.is_hallucinated else "VALID"
        category = str(getattr(item, "category", "unknown"))
        tier = getattr(item, "tier", None)
        return f"{label}|{category}|tier={tier}"
    if hasattr(item, "gold_label"):
        gold_label = str(item.gold_label)
        fine = getattr(item, "gold_fine_label", None)
        return f"{gold_label}|{fine}" if fine else gold_label
    return "default"


def _default_stratify_fields(items: Sequence[Any]) -> tuple[str, ...]:
    """Infer descriptive `stratify_by` field names for manifest metadata."""
    if not items:
        return ()
    sample = items[0]
    if isinstance(sample, Mapping):
        if "is_hallucinated" in sample:
            return ("is_hallucinated", "category", "tier")
        if "gold_label" in sample:
            return ("gold_label",)
        return ()
    if hasattr(sample, "is_hallucinated"):
        return ("is_hallucinated", "category", "tier")
    if hasattr(sample, "gold_label"):
        return ("gold_label",)
    return ()


def _allocate_strata_quotas(
    strata_sizes: Mapping[str, int],
    target_size: int,
) -> dict[str, int]:
    """Allocate `target_size` across strata via largest-remainder quotas.

    Guarantees at least 1 sample per non-empty stratum whenever
    `target_size >= len(strata_sizes)`, while never exceeding a stratum's
    available size.
    """
    total = sum(strata_sizes.values())
    ordered_keys = sorted(strata_sizes)
    if target_size >= total:
        return {key: strata_sizes[key] for key in ordered_keys}

    quotas: dict[str, int] = {key: 0 for key in ordered_keys}
    if target_size >= len(ordered_keys):
        for key in ordered_keys:
            if strata_sizes[key] > 0:
                quotas[key] = 1
        remaining = target_size - sum(quotas.values())
        residual_cap = {
            key: strata_sizes[key] - quotas[key] for key in ordered_keys
        }
        residual_total = sum(residual_cap.values())
    else:
        remaining = target_size
        residual_cap = dict(strata_sizes)
        residual_total = total

    if remaining <= 0 or residual_total <= 0:
        return quotas

    exact = {
        key: (remaining * residual_cap[key]) / residual_total
        for key in ordered_keys
    }
    floors = {
        key: min(residual_cap[key], math.floor(exact[key]))
        for key in ordered_keys
    }
    for key in ordered_keys:
        quotas[key] += floors[key]

    leftover = target_size - sum(quotas.values())
    if leftover > 0:
        ranked = sorted(
            ordered_keys,
            key=lambda key: (-(exact[key] - floors[key]), key),
        )
        for key in ranked:
            if leftover <= 0:
                break
            if quotas[key] < strata_sizes[key]:
                quotas[key] += 1
                leftover -= 1
    return quotas


def stratified_sample(
    items: Sequence[_ItemT],
    size: int,
    *,
    seed: int = DEFAULT_SEED,
    key_fn: Callable[[_ItemT], str] | None = None,
) -> list[_ItemT]:
    """Draw a deterministic stratified sample of `size` items.

    Uses a local `random.Random(seed)` instance (never touching global RNG
    state). Selected items are returned in their original source index order
    so claim-document groupings remain coherent.

    Args:
        items: Source sequence of benchmark items.
        size: Desired sample size (must be > 0).
        seed: Deterministic PRNG seed.
        key_fn: Optional stratum key function; defaults to
            `default_stratum_key`.

    Returns:
        List of sampled items of length `min(size, len(items))`.
    """
    if size <= 0:
        raise ValueError(f"size must be positive: {size=}")
    if not items:
        return []
    if size >= len(items):
        return list(items)

    stratum_fn = key_fn if key_fn is not None else default_stratum_key
    strata: dict[str, list[tuple[int, str, _ItemT]]] = {}
    for orig_idx, item in enumerate(items):
        stratum = stratum_fn(item)
        item_id = extract_item_id(item)
        strata.setdefault(stratum, []).append((orig_idx, item_id, item))

    strata_sizes = {key: len(bucket) for key, bucket in strata.items()}
    quotas = _allocate_strata_quotas(strata_sizes, size)

    rng = random.Random(seed)
    chosen_indices: list[int] = []
    for key in sorted(strata):
        bucket = sorted(strata[key], key=lambda entry: (entry[1], entry[0]))
        rng.shuffle(bucket)
        quota = quotas[key]
        for orig_idx, _, _ in bucket[:quota]:
            chosen_indices.append(orig_idx)

    chosen_indices.sort()
    return [items[idx] for idx in chosen_indices]


def build_slice_manifest(
    selected_items: Sequence[Any],
    *,
    dataset: str,
    split: str,
    slice_name: str,
    seed: int = DEFAULT_SEED,
    total_source_items: int | None = None,
    key_fn: Callable[[Any], str] | None = None,
) -> SliceManifest:
    """Build a `SliceManifest` capturing exact ordered IDs and `slice_sha256`.

    Args:
        selected_items: Ordered items belonging to the slice.
        dataset: Canonical dataset identifier.
        split: Split name within `dataset`.
        slice_name: Logical slice name (e.g., `"smoke"`, `"dev"`, `"full"`).
        seed: PRNG seed used to create the slice.
        total_source_items: Total count in source split before slicing.
        key_fn: Optional stratum key function for `strata_counts`.

    Returns:
        Frozen `SliceManifest` instance.
    """
    stratum_fn = key_fn if key_fn is not None else default_stratum_key
    item_ids = tuple(extract_item_id(item) for item in selected_items)
    strata_counts: dict[str, int] = {}
    for item in selected_items:
        key = stratum_fn(item)
        strata_counts[key] = strata_counts.get(key, 0) + 1
    return SliceManifest(
        schema_version=SLICE_MANIFEST_VERSION,
        dataset=dataset,
        split=split,
        slice_name=slice_name,
        seed=seed,
        stratify_by=_default_stratify_fields(selected_items),
        item_ids=item_ids,
        slice_sha256=compute_slice_sha256(item_ids),
        total_source_items=(
            total_source_items
            if total_source_items is not None
            else len(selected_items)
        ),
        strata_counts=dict(sorted(strata_counts.items())),
    )


def save_slice_manifest(
    manifest: SliceManifest,
    path: pathlib.Path | str,
) -> pathlib.Path:
    """Atomically write a `SliceManifest` to a JSON file.

    Args:
        manifest: Validated `SliceManifest` to write.
        path: Destination JSON file path.

    Returns:
        Resolved path to the saved manifest file.

    Raises:
        OSError: If the destination directory or file cannot be written.
    """
    dest = pathlib.Path(path).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest.to_dict(), indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent)
    )
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, dest)
    except OSError:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return dest


def load_slice_manifest(path: pathlib.Path | str) -> SliceManifest:
    """Load and cryptographically verify a pinned JSON slice manifest.

    Args:
        path: Path to a saved slice manifest JSON file.

    Returns:
        Verified `SliceManifest` instance.

    Raises:
        FileNotFoundError: If `path` does not exist.
        ValueError: If JSON is malformed, schema version is unsupported, or
            `slice_sha256` does not match `item_ids`.
    """
    manifest_path = pathlib.Path(path)
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Malformed slice manifest JSON at {manifest_path}: {error}"
        ) from error
    if not isinstance(raw, dict):
        raise ValueError(
            f"Expected JSON object in slice manifest {manifest_path}"
        )
    version = raw.get("schema_version")
    if version != SLICE_MANIFEST_VERSION:
        raise ValueError(
            f"Unsupported slice manifest schema_version={version!r} "
            f"(expected {SLICE_MANIFEST_VERSION})"
        )
    raw_ids = raw.get("item_ids")
    if not isinstance(raw_ids, list):
        raise ValueError(
            f"Slice manifest {manifest_path} is missing list 'item_ids'"
        )
    item_ids = tuple(str(item_id) for item_id in raw_ids)
    expected_sha = str(raw.get("slice_sha256") or "")
    actual_sha = compute_slice_sha256(item_ids)
    if expected_sha != actual_sha:
        raise ValueError(
            f"Slice manifest SHA-256 mismatch in {manifest_path}: "
            f"recorded={expected_sha!r}, computed={actual_sha!r}"
        )
    raw_stratify = raw.get("stratify_by") or []
    raw_strata = raw.get("strata_counts") or {}
    return SliceManifest(
        schema_version=SLICE_MANIFEST_VERSION,
        dataset=str(raw.get("dataset") or ""),
        split=str(raw.get("split") or ""),
        slice_name=str(raw.get("slice_name") or manifest_path.stem),
        seed=int(raw.get("seed", DEFAULT_SEED)),
        stratify_by=tuple(str(field) for field in raw_stratify),
        item_ids=item_ids,
        slice_sha256=actual_sha,
        total_source_items=int(raw.get("total_source_items", len(item_ids))),
        strata_counts={str(k): int(v) for k, v in raw_strata.items()},
    )


def validate_slice_manifest(
    manifest: SliceManifest,
    items: Sequence[Any] | None = None,
) -> list[str]:
    """Validate a `SliceManifest` and optionally check coverage against items.

    Args:
        manifest: Slice manifest to validate.
        items: Optional source item sequence to verify every `item_id` exists.

    Returns:
        List of human-readable validation error strings (empty when valid).
    """
    errors: list[str] = []
    if manifest.schema_version != SLICE_MANIFEST_VERSION:
        errors.append(f"Unsupported schema_version={manifest.schema_version}")
    if not manifest.item_ids:
        errors.append("Manifest contains zero item_ids")
    if len(set(manifest.item_ids)) != len(manifest.item_ids):
        errors.append("Manifest contains duplicate item_ids")
    computed = compute_slice_sha256(manifest.item_ids)
    if manifest.slice_sha256 != computed:
        errors.append(
            f"slice_sha256 mismatch: recorded={manifest.slice_sha256}, "
            f"computed={computed}"
        )
    if items is not None:
        available = {extract_item_id(item) for item in items}
        missing = [
            item_id for item_id in manifest.item_ids if item_id not in available
        ]
        if missing:
            preview = ", ".join(missing[:5])
            errors.append(
                f"{len(missing)} manifest item_ids missing from dataset "
                f"(first: {preview})"
            )
    return errors


def apply_slice_manifest(
    items: Sequence[_ItemT],
    manifest: SliceManifest,
    *,
    strict: bool = True,
) -> list[_ItemT]:
    """Select items matching `manifest.item_ids` in exact manifest order.

    Args:
        items: Full source split items.
        manifest: Verified `SliceManifest`.
        strict: If True, raise `ValueError` if any manifest ID is missing from
            `items` or if the manifest digest is invalid.

    Returns:
        List of items ordered identically to `manifest.item_ids`.

    Raises:
        ValueError: If `manifest` fails checksum verification or (when
            `strict=True`) references missing IDs.
    """
    computed = compute_slice_sha256(manifest.item_ids)
    if manifest.slice_sha256 != computed:
        raise ValueError(
            f"Invalid slice_sha256: recorded={manifest.slice_sha256}, "
            f"computed={computed}"
        )
    index: dict[str, _ItemT] = {}
    for item in items:
        item_id = extract_item_id(item)
        index.setdefault(item_id, item)
    selected: list[_ItemT] = []
    missing: list[str] = []
    for item_id in manifest.item_ids:
        matched = index.get(item_id)
        if matched is None:
            missing.append(item_id)
        else:
            selected.append(matched)
    if strict and missing:
        preview = ", ".join(missing[:5])
        raise ValueError(
            f"{len(missing)} manifest item_ids not found in source split "
            f"(first: {preview})"
        )
    return selected


def find_pinned_slice_manifest(
    dataset: str,
    split: str,
    slice_name: str = "dev",
    *,
    slices_dir: pathlib.Path | str | None = None,
) -> pathlib.Path | None:
    """Locate a checked-in pinned slice manifest matching dataset and split.

    Args:
        dataset: Canonical dataset identifier (e.g., `"hallmark_v1.2"`).
        split: Split name (e.g., `"dev_public"`, `"test_public"`, `"dev"`).
        slice_name: Logical slice name (typically `"dev"`).
        slices_dir: Optional directory containing pinned slice JSON files;
            defaults to `DEFAULT_SLICES_DIR`.

    Returns:
        Path to the matching manifest file, or None if no pinned manifest
        exists for `(dataset, split, slice_name)`.
    """
    directory = (
        pathlib.Path(slices_dir)
        if slices_dir is not None
        else DEFAULT_SLICES_DIR
    )
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("*.json")):
        try:
            manifest = load_slice_manifest(path)
        except (OSError, ValueError):
            continue
        if (
            manifest.dataset == dataset
            and manifest.split == split
            and manifest.slice_name == slice_name
        ):
            return path
    return None


def select_slice(
    items: Sequence[_ItemT],
    slice_spec: str = "dev",
    *,
    dataset: str = "",
    split: str = "",
    seed: int = DEFAULT_SEED,
    size: int | None = None,
    slices_dir: pathlib.Path | str | None = None,
    key_fn: Callable[[_ItemT], str] | None = None,
) -> tuple[list[_ItemT], SliceManifest]:
    """Select a benchmark slice and return `(selected_items, SliceManifest)`.

    Supports:
    - `"full"`: all items in `items`.
    - `"smoke"`: stratified sample of `size or min(16, len(items))` items.
    - `"dev"`: loads a checked-in pinned manifest if available (and `size` is
      not overridden), else draws a deterministic stratified sample of
      `size or DEV_DEFAULT_SIZES.get(dataset, 150)`.
    - Path to a `.json` slice manifest file: loads, validates, and applies it.
    - Positive integer string (e.g., `"50"`): stratified sample of that size.

    Args:
        items: Full source split items.
        slice_spec: Slice name (`"smoke"`, `"dev"`, `"full"`), integer string,
            or path to a pinned `.json` slice manifest.
        dataset: Dataset identifier recorded in the returned manifest.
        split: Split name recorded in the returned manifest.
        seed: PRNG seed for dynamic stratified sampling.
        size: Optional explicit sample size override.
        slices_dir: Optional directory to search for pinned manifests.
        key_fn: Optional custom stratification key function.

    Returns:
        Tuple `(selected_items, manifest)` where `manifest.slice_sha256`
        hashes the exact ordered IDs of `selected_items`.

    Raises:
        ValueError: If `slice_spec` is invalid or a manifest fails validation.
    """
    if not items:
        empty_manifest = build_slice_manifest(
            [],
            dataset=dataset,
            split=split,
            slice_name=slice_spec,
            seed=seed,
            total_source_items=0,
            key_fn=key_fn,
        )
        return [], empty_manifest

    inferred_dataset = dataset or str(getattr(items[0], "dataset", ""))
    inferred_split = split or str(getattr(items[0], "split", ""))

    spec_path = pathlib.Path(slice_spec)
    if slice_spec.endswith(".json") or spec_path.is_file():
        manifest = load_slice_manifest(spec_path)
        selected = apply_slice_manifest(items, manifest, strict=True)
        return selected, manifest

    if slice_spec == "full":
        selected = list(items)
        manifest = build_slice_manifest(
            selected,
            dataset=inferred_dataset,
            split=inferred_split,
            slice_name="full",
            seed=seed,
            total_source_items=len(items),
            key_fn=key_fn,
        )
        return selected, manifest

    if slice_spec == "smoke":
        target = (
            size if size is not None else min(SMOKE_DEFAULT_SIZE, len(items))
        )
        selected = stratified_sample(items, target, seed=seed, key_fn=key_fn)
        manifest = build_slice_manifest(
            selected,
            dataset=inferred_dataset,
            split=inferred_split,
            slice_name="smoke",
            seed=seed,
            total_source_items=len(items),
            key_fn=key_fn,
        )
        return selected, manifest

    if slice_spec == "dev":
        if size is None and seed == DEFAULT_SEED and key_fn is None:
            pinned = find_pinned_slice_manifest(
                inferred_dataset,
                inferred_split,
                slice_name="dev",
                slices_dir=slices_dir,
            )
            if pinned is not None:
                manifest = load_slice_manifest(pinned)
                selected = apply_slice_manifest(items, manifest, strict=True)
                return selected, manifest
        default_dev = DEV_DEFAULT_SIZES.get(inferred_dataset, 150)
        target = size if size is not None else min(default_dev, len(items))
        selected = stratified_sample(items, target, seed=seed, key_fn=key_fn)
        manifest = build_slice_manifest(
            selected,
            dataset=inferred_dataset,
            split=inferred_split,
            slice_name="dev",
            seed=seed,
            total_source_items=len(items),
            key_fn=key_fn,
        )
        return selected, manifest

    if slice_spec.isdigit():
        target = int(slice_spec)
        selected = stratified_sample(items, target, seed=seed, key_fn=key_fn)
        manifest = build_slice_manifest(
            selected,
            dataset=inferred_dataset,
            split=inferred_split,
            slice_name=f"n{target}",
            seed=seed,
            total_source_items=len(items),
            key_fn=key_fn,
        )
        return selected, manifest

    raise ValueError(
        f"Unsupported slice_spec={slice_spec!r}; expected 'smoke', 'dev', "
        "'full', a positive integer, or a path to a .json slice manifest"
    )
