"""PAT-style overlapping and non-contiguous manuscript segment planner.

Constructs logical review segments bounded by ``config.MODE_BUDGETS`` while
guaranteeing 100% section coverage (including appendices), linking main-body
theorems and claims to appendix proofs/tables, adding boundary paragraph
overlaps, and assigning adaptive ``light`` / ``medium`` / ``high`` density
tiers.
"""

from __future__ import annotations

import pathlib
import re

from deep_review_engine import config
from deep_review_engine import exceptions
from deep_review_engine import models
from deep_review_engine import persistence

_THEOREM_REF_RE = re.compile(
    r"\b(?:Theorem|Lemma|Proposition|Corollary|Claim|Algorithm)\s+"
    r"([A-Z]?\d+(?:\.\d+)?)\b",
    re.IGNORECASE,
)
_APP_LETTER_RE = re.compile(
    r"\b(?:Appendix|Section)\s+([A-Z])(?:\.\d+)?\b",
    re.IGNORECASE,
)
_TABLE_APP_RE = re.compile(
    r"\bTable\s+([A-Z]\.?\d+)\b",
    re.IGNORECASE,
)


def _section_tokens(section: models.SectionCoord) -> int:
    """Estimates token count for a single section."""
    return max(1, int(section.word_count * 1.35))


def _compute_density_tier(
    sections: list[models.SectionCoord],
    linked_appendices: list[models.SectionCoord],
) -> models.DensityTier:
    """Classifies a segment's analytical density as light, medium, or high."""
    all_secs = sections + linked_appendices
    if not all_secs:
        return "light"

    total_paras = sum(len(sec.paragraphs) for sec in all_secs)
    eq_paras = 0
    has_proof_or_theorem = False
    for sec in all_secs:
        title_low = sec.title.lower()
        for para in sec.paragraphs:
            if para.is_equation_heavy:
                eq_paras += 1
            if (
                _THEOREM_REF_RE.search(para.text)
                or "proof" in title_low
                or "method" in title_low
            ):
                has_proof_or_theorem = True
    avg_math = sum(sec.math_density for sec in all_secs) / len(all_secs)
    total_tokens = sum(_section_tokens(sec) for sec in all_secs)

    eq_ratio = eq_paras / max(1, total_paras)
    score = 0
    if avg_math >= 0.18 or eq_ratio >= 0.30:
        score += 2
    elif avg_math >= 0.07 or eq_ratio >= 0.12:
        score += 1
    if has_proof_or_theorem or linked_appendices:
        score += 1
    if total_tokens >= 2500:
        score += 1

    if score >= 3:
        return "high"
    if score >= 1:
        return "medium"
    return "light"


def _find_linked_appendices(
    group: list[models.SectionCoord],
    appendix_sections: list[models.SectionCoord],
) -> tuple[list[int], list[str]]:
    """Finds appendix sections and paragraphs referenced by main-body group."""
    if not appendix_sections:
        return [], []

    group_texts: list[str] = []
    explicit_refs: list[str] = []
    for sec in group:
        for para in sec.paragraphs:
            group_texts.append(para.text)
            explicit_refs.extend(para.appendix_refs)
    group_text = "\n".join(group_texts)
    mentioned_theorems = {
        m.group(1).lower() for m in _THEOREM_REF_RE.finditer(group_text)
    }
    mentioned_letters = {
        m.group(1).upper() for m in _APP_LETTER_RE.finditer(group_text)
    }
    mentioned_app_tables = {
        m.group(1).lower() for m in _TABLE_APP_RE.finditer(group_text)
    }

    linked_sec_indices: list[int] = []
    linked_para_coords: list[str] = []

    for app_sec in appendix_sections:
        if app_sec.section_index in {s.section_index for s in group}:
            continue
        title_lower = app_sec.title.lower()
        app_text = "\n".join(para.text for para in app_sec.paragraphs)
        app_text_lower = app_text.lower()

        matched = False
        for letter in mentioned_letters:
            if (
                f"appendix {letter.lower()}" in title_lower
                or title_lower.startswith(f"{letter.lower()}.")
                or title_lower.startswith(f"{letter.lower()} ")
            ):
                matched = True
                break

        if not matched and mentioned_theorems:
            for thm_id in mentioned_theorems:
                if (
                    f"theorem {thm_id}" in app_text_lower
                    or f"theorem {thm_id}" in title_lower
                    or f"lemma {thm_id}" in app_text_lower
                    or f"proposition {thm_id}" in app_text_lower
                    or f"proof of theorem {thm_id}" in title_lower
                ):
                    matched = True
                    break

        if not matched and mentioned_app_tables:
            for tbl_id in mentioned_app_tables:
                if f"table {tbl_id}" in app_text_lower or tbl_id in title_lower:
                    matched = True
                    break

        if not matched and explicit_refs:
            for ref in explicit_refs:
                ref_low = ref.lower()
                if "supplementary" in ref_low or "appendix" in ref_low:
                    if len(appendix_sections) == 1:
                        matched = True
                        break
                    for token in re.findall(r"[a-z0-9]+", ref_low):
                        if len(token) >= 3 and token in title_lower:
                            matched = True
                            break
                if matched:
                    break

        if matched:
            linked_sec_indices.append(app_sec.section_index)
            linked_para_coords.extend(
                para.coord_id for para in app_sec.paragraphs
            )

    return linked_sec_indices, linked_para_coords


def _partition_sections(
    sections: list[models.SectionCoord],
    target_count: int,
) -> list[list[models.SectionCoord]]:
    """Partitions ordered sections into balanced groups preserving order."""
    if not sections:
        return []
    n_secs = len(sections)
    buckets = max(1, min(target_count, n_secs))
    if buckets == n_secs:
        return [[sec] for sec in sections]

    total_weight = sum(max(50, _section_tokens(sec)) for sec in sections)
    target_weight = total_weight / buckets

    groups: list[list[models.SectionCoord]] = []
    current: list[models.SectionCoord] = []
    cur_weight = 0

    for idx, sec in enumerate(sections):
        remaining_secs = n_secs - idx
        remaining_buckets = buckets - len(groups)
        sec_weight = max(50, _section_tokens(sec))

        if (
            current
            and remaining_buckets > 1
            and (
                cur_weight >= target_weight
                or remaining_secs == remaining_buckets - 1
            )
        ):
            groups.append(current)
            current = [sec]
            cur_weight = sec_weight
        else:
            current.append(sec)
            cur_weight += sec_weight

    if current:
        groups.append(current)

    while len(groups) > buckets:
        tail = groups.pop()
        groups[-1].extend(tail)

    return groups


def _split_single_section_into_segments(
    section: models.SectionCoord,
    target_count: int,
    overlap_count: int,
) -> list[models.SegmentUnit]:
    """Splits a long single-section doc into overlapping paragraph spans."""
    paras = section.paragraphs
    if not paras or target_count <= 1 or len(paras) < target_count * 2:
        tier = _compute_density_tier([section], [])
        pages = sorted(
            {p.page for p in paras if p.page is not None}
            or (
                {section.start_page}
                if section.start_page is not None
                else set()
            )
        )
        return [
            models.SegmentUnit(
                segment_id="SEG-01",
                title=section.title,
                density_tier=tier,
                section_indices=[section.section_index],
                paragraph_coords=[p.coord_id for p in paras],
                start_line=section.start_line,
                end_line=section.end_line,
                pages=pages,
                estimated_tokens=_section_tokens(section),
                rationale="Single-section full coverage segment.",
                is_non_contiguous=False,
            )
        ]

    chunk_size = max(1, (len(paras) + target_count - 1) // target_count)
    units: list[models.SegmentUnit] = []
    for idx in range(0, len(paras), chunk_size):
        chunk = paras[idx : idx + chunk_size]
        prev_overlap = (
            paras[max(0, idx - overlap_count) : idx] if idx > 0 else []
        )
        next_overlap = paras[
            idx + chunk_size : idx + chunk_size + overlap_count
        ]
        overlap_coords = [p.coord_id for p in prev_overlap + next_overlap]
        pages = sorted({p.page for p in chunk if p.page is not None})
        words = sum(len(p.text.split()) for p in chunk)
        tier = _compute_density_tier([section], [])
        units.append(
            models.SegmentUnit(
                segment_id=f"SEG-{len(units) + 1:02d}",
                title=f"{section.title} (Part {len(units) + 1})",
                density_tier=tier,
                section_indices=[section.section_index],
                paragraph_coords=[p.coord_id for p in chunk],
                overlap_paragraph_coords=overlap_coords,
                start_line=chunk[0].start_line,
                end_line=chunk[-1].end_line,
                pages=pages,
                estimated_tokens=max(1, int(words * 1.35)),
                rationale="Overlapping paragraph partition of long section.",
                is_non_contiguous=False,
            )
        )
    return units


def plan_segments(
    doc_map: models.DocumentMap,
    *,
    mode: str = config.DEFAULT_MODE,
    segment_budget: int | None = None,
    overlap_paragraphs: int = config.DEFAULT_SEGMENT_OVERLAP_PARAGRAPHS,
    run_dir: pathlib.Path | str | None = None,
) -> models.SegmentPlan:
    """Plans overlapping, non-contiguous PAT review segments with 100% coverage.

    Args:
        doc_map: Ingested ``DocumentMap`` containing all manuscript sections.
        mode: Operating mode (``fast``, ``standard``, or ``exhaustive``).
        segment_budget: Optional target segment count override (clamped to
            ``[1, mode_budget.max_segments]``).
        overlap_paragraphs: Boundary paragraph overlap count between adjacent
            segments.
        run_dir: Optional run directory where ``segments.json`` is persisted.

    Returns:
        Validated ``SegmentPlan`` covering 100% of manuscript sections.

    Raises:
        SegmentationError: If ``doc_map`` has no sections or fails coverage.
    """
    budget = config.get_mode_budget(mode)
    if not doc_map.sections:
        raise exceptions.SegmentationError(
            "Cannot plan segments for a DocumentMap with zero sections.",
            details={"doc_path": doc_map.doc_path},
        )

    all_sections = list(doc_map.sections)
    sec_by_idx = {sec.section_index: sec for sec in all_sections}
    appendix_sections = [sec for sec in all_sections if sec.is_appendix]

    if segment_budget is not None:
        target = max(1, min(int(segment_budget), budget.max_segments))
    else:
        desired = min(len(all_sections), budget.max_segments)
        target = max(budget.min_segments, desired)
        target = min(target, budget.max_segments)

    notes: list[str] = []
    if len(all_sections) == 1:
        segments = _split_single_section_into_segments(
            all_sections[0],
            target_count=target,
            overlap_count=max(0, overlap_paragraphs),
        )
    else:
        groups = _partition_sections(all_sections, target_count=target)
        segments = []
        for idx, group in enumerate(groups):
            primary_indices = [sec.section_index for sec in group]
            primary_paras: list[models.ParagraphCoord] = []
            for sec in group:
                primary_paras.extend(sec.paragraphs)
            para_coords = [para.coord_id for para in primary_paras]

            # Boundary overlap from adjacent groups.
            overlap_coords: list[str] = []
            if overlap_paragraphs > 0:
                if idx > 0:
                    prev_paras: list[models.ParagraphCoord] = []
                    for sec in groups[idx - 1]:
                        prev_paras.extend(sec.paragraphs)
                    overlap_coords.extend(
                        p.coord_id for p in prev_paras[-overlap_paragraphs:]
                    )
                if idx + 1 < len(groups):
                    next_paras: list[models.ParagraphCoord] = []
                    for sec in groups[idx + 1]:
                        next_paras.extend(sec.paragraphs)
                    overlap_coords.extend(
                        p.coord_id for p in next_paras[:overlap_paragraphs]
                    )

            # Non-contiguous links from main body to appendices.
            is_main_group = any(not sec.is_appendix for sec in group)
            if is_main_group:
                linked_app_secs, linked_app_paras = _find_linked_appendices(
                    group,
                    appendix_sections,
                )
            else:
                linked_app_secs, linked_app_paras = [], []

            linked_sec_objs = [
                sec_by_idx[s_idx]
                for s_idx in linked_app_secs
                if s_idx in sec_by_idx
            ]
            tier = _compute_density_tier(group, linked_sec_objs)

            pages_set: set[int] = set()
            for sec in group + linked_sec_objs:
                if sec.start_page is not None:
                    pages_set.add(sec.start_page)
                if sec.end_page is not None:
                    pages_set.add(sec.end_page)
                for para in sec.paragraphs:
                    if para.page is not None:
                        pages_set.add(para.page)

            title = (
                group[0].title
                if len(group) == 1
                else f"{group[0].title} .. {group[-1].title}"
            )
            est_tokens = sum(
                _section_tokens(sec) for sec in group + linked_sec_objs
            )
            rationale_parts = [
                f"Covers {len(group)} section(s) with {tier} density."
            ]
            if linked_app_secs:
                rationale_parts.append(
                    f"Non-contiguously linked appendix section(s) "
                    f"{linked_app_secs}."
                )
            if overlap_coords:
                rationale_parts.append(
                    f"Includes {len(overlap_coords)} boundary overlap "
                    "paragraph(s)."
                )

            segments.append(
                models.SegmentUnit(
                    segment_id=f"SEG-{idx + 1:02d}",
                    title=title,
                    density_tier=tier,
                    section_indices=primary_indices,
                    paragraph_coords=para_coords,
                    linked_appendix_sections=linked_app_secs,
                    linked_appendix_paragraphs=linked_app_paras,
                    overlap_paragraph_coords=overlap_coords,
                    start_line=group[0].start_line,
                    end_line=group[-1].end_line,
                    pages=sorted(pages_set),
                    estimated_tokens=est_tokens,
                    rationale=" ".join(rationale_parts),
                    is_non_contiguous=bool(linked_app_secs),
                )
            )

    covered_set: set[int] = set()
    for seg in segments:
        covered_set.update(seg.section_indices)
    covered = sorted(covered_set)
    expected = sorted(sec.section_index for sec in all_sections)
    if covered != expected:
        missing = sorted(set(expected) - set(covered))
        raise exceptions.SegmentationError(
            f"Segment plan violated 100% coverage invariant; missing "
            f"sections: {missing}",
            details={"missing_sections": missing},
        )

    tier_counts: dict[str, int] = {"light": 0, "medium": 0, "high": 0}
    for seg in segments:
        tier_counts[seg.density_tier] = tier_counts.get(seg.density_tier, 0) + 1

    if (
        len(all_sections) < budget.min_segments
        and len(segments) < budget.min_segments
    ):
        notes.append(
            f"Manuscript has {len(all_sections)} section(s), fewer than mode "
            f"minimum ({budget.min_segments}); produced {len(segments)} "
            "segment(s)."
        )

    plan = models.SegmentPlan(
        mode=budget.mode,
        total_sections=len(all_sections),
        covered_section_indices=covered,
        coverage_ratio=1.0,
        segments=segments,
        tier_counts=tier_counts,
        notes=notes,
    )

    if run_dir is not None:
        persistence.ensure_run_dir(run_dir)
        persistence.atomic_write_json(
            persistence.run_file_path(run_dir, "segments"),
            plan,
        )

    return plan
