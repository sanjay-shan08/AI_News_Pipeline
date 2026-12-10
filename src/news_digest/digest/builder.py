"""Editorial Markdown and CMS-ready JSON digest compilation."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from news_digest.schemas import (
    CompanySpotlightItem,
    Edition,
    EditionSections,
    FundraisingItem,
    RunStats,
    StartupHiringItem,
    TalentMoveItem,
    VerifiedItem,
)


def _format_source_links(urls: list[str]) -> str:
    if not urls:
        return "_No verified source link_"
    return " · ".join(f"[Source {idx}]({url})" for idx, url in enumerate(urls, start=1))


def _review_badge(item: VerifiedItem) -> str:
    return " `[Needs Review]`" if item.needs_review else ""


def _render_verification_notes(item: VerifiedItem) -> list[str]:
    if not item.needs_review or not item.verification_notes:
        return []
    notes = "; ".join(item.verification_notes)
    return [f"  - *Review note:* {notes}"]


def _render_fundraising(items: list[VerifiedItem]) -> list[str]:
    lines = ["## 1. Fundraising", ""]
    if not items:
        lines.extend(["_No fundraising stories in this edition._", ""])
        return lines

    for item in items:
        data = item.data
        assert isinstance(data, FundraisingItem)
        meta_parts = [p for p in (data.round, data.amount) if p]
        headline_meta = f" ({' — '.join(meta_parts)})" if meta_parts else ""
        investors = f" | **Investors:** {', '.join(data.investors)}" if data.investors else ""
        lines.append(
            f"- **{data.company}**{headline_meta}{_review_badge(item)}: {data.summary}"
            f"{investors} ({_format_source_links(data.source_urls)})"
        )
        lines.extend(_render_verification_notes(item))
    lines.append("")
    return lines


def _render_talent_moves(items: list[VerifiedItem]) -> list[str]:
    lines = ["## 2. Talent & Leadership Moves", ""]
    if not items:
        lines.extend(["_No leadership moves in this edition._", ""])
        return lines

    for item in items:
        data = item.data
        assert isinstance(data, TalentMoveItem)
        transition_parts = []
        if data.previous_role:
            transition_parts.append(f"from {data.previous_role}")
        if data.new_role:
            transition_parts.append(f"to {data.new_role}")
        transition = f" ({' '.join(transition_parts)})" if transition_parts else ""
        lines.append(
            f"- **{data.person}**{transition}{_review_badge(item)}: {data.summary} "
            f"({_format_source_links(data.source_urls)})"
        )
        lines.extend(_render_verification_notes(item))
    lines.append("")
    return lines


def _render_startups_hiring(items: list[VerifiedItem]) -> list[str]:
    lines = ["## 3. Startups Hiring", ""]
    if not items:
        lines.extend(["_No startup hiring updates in this edition._", ""])
        return lines

    for item in items:
        data = item.data
        assert isinstance(data, StartupHiringItem)
        stage = f" ({data.stage})" if data.stage else ""
        roles = ", ".join(data.notable_roles) if data.notable_roles else "Engineering & Product"
        apply_link = (
            f"[Apply / Source]({data.apply_or_source_url})"
            if data.apply_or_source_url
            else _format_source_links(data.source_urls)
        )
        lines.append(
            f"- **{data.company}**{stage}{_review_badge(item)} — **Roles:** {roles} ({apply_link})"
        )
        lines.extend(_render_verification_notes(item))
    lines.append("")
    return lines


def _render_company_spotlight(items: list[VerifiedItem]) -> list[str]:
    lines = ["## 4. Company Spotlight", ""]
    if not items:
        lines.extend(["_No company spotlights in this edition._", ""])
        return lines

    for item in items:
        data = item.data
        assert isinstance(data, CompanySpotlightItem)
        lines.append(f"### {data.company}{_review_badge(item)}")
        lines.append(f"- **What they do:** {data.what_they_do}")
        if data.why_it_matters:
            lines.append(f"- **Why it matters:** {data.why_it_matters}")
        lines.append(f"- **Sources:** {_format_source_links(data.source_urls)}")
        lines.extend(_render_verification_notes(item))
        lines.append("")
    return lines


def build_edition_markdown(
    *,
    edition_id: str,
    generated_at: datetime,
    sections: EditionSections,
    run_stats: RunStats,
) -> str:
    """Compile ranked editorial sections and run telemetry into newsletter Markdown."""
    date_label = generated_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = [
        "# Tech & Startup News Digest",
        "",
        f"**Edition:** `{edition_id}` | **Generated:** {date_label} | "
        f"**Published:** {run_stats.items_published} stories "
        f"(from {run_stats.items_fetched} fetched, {run_stats.duplicates_merged} duplicates merged)",
        "",
        "---",
        "",
    ]

    lines.extend(_render_fundraising(sections.fundraising))
    lines.extend(_render_talent_moves(sections.talent_moves))
    lines.extend(_render_startups_hiring(sections.startups_hiring))
    lines.extend(_render_company_spotlight(sections.company_spotlight))

    lines.extend(
        [
            "---",
            "",
            "## Pipeline Run Summary",
            "",
            f"- **Sources succeeded / failed:** {run_stats.sources_succeeded} / {run_stats.sources_failed}",
            f"- **Items fetched:** {run_stats.items_fetched}",
            f"- **Duplicates merged:** {run_stats.duplicates_merged}",
            f"- **Story clusters evaluated:** {run_stats.clusters_total}",
            f"- **Items filtered out:** {run_stats.items_filtered_out}",
            f"- **Items published:** {run_stats.items_published} (`needs_review`: {run_stats.needs_review_count})",
            f"- **LLM tokens / est. cost:** {run_stats.llm_tokens_used:,} tokens (${run_stats.llm_cost_estimate_usd:.6f})",
            f"- **Duration:** {run_stats.duration_seconds:.2f}s",
            "",
        ]
    )
    return "\n".join(lines)


def build_edition_json(edition: Edition) -> dict[str, Any]:
    """Return a CMS/frontend-ready JSON-serializable payload for an Edition."""
    return edition.model_dump(mode="json")


def dumps_edition_json(edition: Edition) -> str:
    """Serialize an Edition into formatted JSON text."""
    return json.dumps(build_edition_json(edition), indent=2, ensure_ascii=False)


def assemble_edition(
    *,
    sections: EditionSections,
    run_stats: RunStats,
    edition_id: str | None = None,
    generated_at: datetime | None = None,
    status: str = "draft",
) -> Edition:
    """Assemble a complete Edition object with rendered Markdown and metadata."""
    ts = generated_at or datetime.now(timezone.utc)
    eid = edition_id or f"ed_{ts.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    markdown_text = build_edition_markdown(
        edition_id=eid,
        generated_at=ts,
        sections=sections,
        run_stats=run_stats,
    )
    return Edition(
        edition_id=eid,
        generated_at=ts,
        status=status,
        run_stats=run_stats,
        sections=sections,
        markdown_text=markdown_text,
    )
