"""Canonical Pydantic v2 schemas shared across all pipeline stages."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


class SectionType(str, Enum):
    """Editorial digest sections plus an off-topic bucket."""

    FUNDRAISING = "fundraising"
    TALENT_MOVES = "talent_moves"
    STARTUPS_HIRING = "startups_hiring"
    COMPANY_SPOTLIGHT = "company_spotlight"
    IRRELEVANT = "irrelevant"


class ArticleRecord(BaseModel):
    """Normalized article ingested from an RSS/Atom feed or HTML page."""

    title: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    canonical_url: str = ""
    published_at: datetime | None = None
    source_name: str = Field(..., min_length=1)
    clean_text: str = ""


class StoryCluster(BaseModel):
    """Group of one or more articles covering the same underlying event."""

    cluster_id: str
    canonical_title: str
    articles: list[ArticleRecord] = Field(..., min_length=1)
    source_urls: list[str] = Field(default_factory=list)
    latest_published_at: datetime | None = None

    @property
    def source_count(self) -> int:
        """Number of distinct articles in this cluster."""
        return len(self.articles)

    @property
    def combined_text(self) -> str:
        """Concatenate titles and clean text across cluster articles for extraction/grounding."""
        parts: list[str] = []
        for idx, article in enumerate(self.articles, start=1):
            parts.append(
                f"[Source {idx}: {article.source_name} | {article.url}]\n"
                f"Title: {article.title}\n"
                f"{article.clean_text}"
            )
        return "\n\n".join(parts)


class FundraisingItem(BaseModel):
    """Structured extraction schema for Fundraising stories."""

    section: Literal[SectionType.FUNDRAISING] = SectionType.FUNDRAISING
    company: str = ""
    round: str = ""
    amount: str = ""
    investors: list[str] = Field(default_factory=list)
    summary: str = ""
    source_urls: list[str] = Field(default_factory=list)


class TalentMoveItem(BaseModel):
    """Structured extraction schema for Talent / Leadership Moves."""

    section: Literal[SectionType.TALENT_MOVES] = SectionType.TALENT_MOVES
    person: str = ""
    previous_role: str = ""
    new_role: str = ""
    summary: str = ""
    source_urls: list[str] = Field(default_factory=list)


class StartupHiringItem(BaseModel):
    """Structured extraction schema for Startups Hiring."""

    section: Literal[SectionType.STARTUPS_HIRING] = SectionType.STARTUPS_HIRING
    company: str = ""
    stage: str = ""
    notable_roles: list[str] = Field(default_factory=list)
    apply_or_source_url: str = ""
    source_urls: list[str] = Field(default_factory=list)


class CompanySpotlightItem(BaseModel):
    """Structured extraction schema for Company Spotlight (rich multi-source stories)."""

    section: Literal[SectionType.COMPANY_SPOTLIGHT] = SectionType.COMPANY_SPOTLIGHT
    company: str = ""
    what_they_do: str = ""
    why_it_matters: str = ""
    source_urls: list[str] = Field(default_factory=list)


class IrrelevantItem(BaseModel):
    """Schema for off-topic or non-editorial articles."""

    section: Literal[SectionType.IRRELEVANT] = SectionType.IRRELEVANT
    reason: str = ""
    source_urls: list[str] = Field(default_factory=list)


ExtractedItemUnion = Annotated[
    Union[
        FundraisingItem,
        TalentMoveItem,
        StartupHiringItem,
        CompanySpotlightItem,
        IrrelevantItem,
    ],
    Field(discriminator="section"),
]


class ExtractionResponse(BaseModel):
    """Top-level structured JSON payload returned by the LLM for a story cluster."""

    relevance_score: float = Field(default=0.5, ge=0.0, le=1.0)
    item: ExtractedItemUnion


class VerifiedItem(BaseModel):
    """Extracted item enriched with grounding verification and ranking metadata."""

    cluster_id: str
    section: SectionType
    data: Union[
        FundraisingItem,
        TalentMoveItem,
        StartupHiringItem,
        CompanySpotlightItem,
    ]
    published_at: datetime | None = None
    source_count: int = 1
    llm_relevance: float = Field(default=0.5, ge=0.0, le=1.0)
    grounding_score: float = Field(default=1.0, ge=0.0, le=1.0)
    needs_review: bool = False
    verification_notes: list[str] = Field(default_factory=list)
    rank_score: float = 0.0


class TokenUsage(BaseModel):
    """Token counts and estimated USD cost for LLM calls."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0


class RunStats(BaseModel):
    """Operational telemetry logged for each pipeline execution."""

    items_fetched: int = 0
    sources_succeeded: int = 0
    sources_failed: int = 0
    duplicates_merged: int = 0
    clusters_total: int = 0
    items_filtered_out: int = 0
    items_published: int = 0
    needs_review_count: int = 0
    llm_tokens_used: int = 0
    llm_cost_estimate_usd: float = 0.0
    duration_seconds: float = 0.0


class EditionSections(BaseModel):
    """Grouped editorial sections ready for digest output and CMS JSON."""

    fundraising: list[VerifiedItem] = Field(default_factory=list)
    talent_moves: list[VerifiedItem] = Field(default_factory=list)
    startups_hiring: list[VerifiedItem] = Field(default_factory=list)
    company_spotlight: list[VerifiedItem] = Field(default_factory=list)


class Edition(BaseModel):
    """Complete generated digest edition persisted in SQLite and exported as JSON/MD."""

    edition_id: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = "draft"
    run_stats: RunStats
    sections: EditionSections
    markdown_text: str = ""
