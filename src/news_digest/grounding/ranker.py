"""Off-topic filtering and recency + signal-quality ranking."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from news_digest.schemas import (
    CompanySpotlightItem,
    EditionSections,
    FundraisingItem,
    SectionType,
    StartupHiringItem,
    TalentMoveItem,
    VerifiedItem,
)


@dataclass
class RankingResult:
    """Grouped, ranked sections alongside filtering/publishing counts."""

    sections: EditionSections
    items_filtered_out: int
    items_published: int
    needs_review_count: int


def is_publishable(item: VerifiedItem, *, min_relevance: float = 0.25) -> bool:
    """Return True if the verified item meets minimum relevance and required field checks."""
    if item.llm_relevance < min_relevance:
        return False

    data = item.data
    if isinstance(data, FundraisingItem):
        return bool(data.company.strip() and data.summary.strip())
    if isinstance(data, TalentMoveItem):
        return bool(data.person.strip() and data.summary.strip())
    if isinstance(data, StartupHiringItem):
        return bool(data.company.strip() and (data.notable_roles or data.apply_or_source_url.strip()))
    if isinstance(data, CompanySpotlightItem):
        return bool(data.company.strip() and data.what_they_do.strip())
    return False


def compute_rank_score(item: VerifiedItem, *, now: datetime | None = None) -> float:
    """Compute a transparent ranking score combining recency, cluster signal, and grounding."""
    ref_now = now or datetime.now(timezone.utc)
    if item.published_at is not None:
        pub = (
            item.published_at.astimezone(timezone.utc)
            if item.published_at.tzinfo
            else item.published_at.replace(tzinfo=timezone.utc)
        )
        age_hours = max((ref_now - pub).total_seconds() / 3600.0, 0.0)
        recency_score = math.exp(-age_hours / 72.0)
    else:
        recency_score = 0.45

    source_signal = min(item.source_count / 3.0, 1.0)
    review_penalty = 0.12 if item.needs_review else 0.0

    score = (
        0.40 * recency_score
        + 0.25 * source_signal
        + 0.25 * item.llm_relevance
        + 0.10 * item.grounding_score
        - review_penalty
    )
    return round(max(score, 0.0), 4)


def filter_and_rank(
    items: list[VerifiedItem],
    *,
    max_items_per_section: int = 5,
    min_relevance: float = 0.25,
    now: datetime | None = None,
) -> RankingResult:
    """Filter incomplete/low-relevance items, score, and group into ranked EditionSections."""
    ref_now = now or datetime.now(timezone.utc)

    buckets: dict[SectionType, list[VerifiedItem]] = {
        SectionType.FUNDRAISING: [],
        SectionType.TALENT_MOVES: [],
        SectionType.STARTUPS_HIRING: [],
        SectionType.COMPANY_SPOTLIGHT: [],
    }
    filtered_out = 0

    for item in items:
        if not is_publishable(item, min_relevance=min_relevance) or item.section not in buckets:
            filtered_out += 1
            continue
        score = compute_rank_score(item, now=ref_now)
        buckets[item.section].append(item.model_copy(update={"rank_score": score}))

    for section_key, section_items in buckets.items():
        section_items.sort(
            key=lambda it: (
                -it.rank_score,
                -(it.published_at.timestamp()) if it.published_at else 0.0,
                it.cluster_id,
            )
        )
        if len(section_items) > max_items_per_section:
            filtered_out += len(section_items) - max_items_per_section
            buckets[section_key] = section_items[:max_items_per_section]

    sections = EditionSections(
        fundraising=buckets[SectionType.FUNDRAISING],
        talent_moves=buckets[SectionType.TALENT_MOVES],
        startups_hiring=buckets[SectionType.STARTUPS_HIRING],
        company_spotlight=buckets[SectionType.COMPANY_SPOTLIGHT],
    )
    published = (
        sections.fundraising
        + sections.talent_moves
        + sections.startups_hiring
        + sections.company_spotlight
    )
    needs_review_count = sum(1 for item in published if item.needs_review)

    return RankingResult(
        sections=sections,
        items_filtered_out=filtered_out,
        items_published=len(published),
        needs_review_count=needs_review_count,
    )
