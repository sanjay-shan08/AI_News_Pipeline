"""Phase 4 unit tests for digest compilation, SQLite store, and full pipeline."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from news_digest.cli import _build_fixture_transport
from news_digest.config import Settings
from news_digest.digest import EditionStore, assemble_edition, build_edition_json
from news_digest.pipeline import NewsDigestPipeline
from news_digest.schemas import (
    CompanySpotlightItem,
    EditionSections,
    FundraisingItem,
    RunStats,
    SectionType,
    StartupHiringItem,
    TalentMoveItem,
    VerifiedItem,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _sample_sections() -> EditionSections:
    return EditionSections(
        fundraising=[
            VerifiedItem(
                cluster_id="c1",
                section=SectionType.FUNDRAISING,
                data=FundraisingItem(
                    company="Veloce AI",
                    round="Series B",
                    amount="$42M",
                    investors=["Sequoia Capital", "Benchmark"],
                    summary="Veloce AI raised $42M to scale enterprise inference routing.",
                    source_urls=["https://techcrunch.com/2026/12/08/veloce-ai-series-b"],
                ),
                source_count=2,
                grounding_score=1.0,
                needs_review=False,
                rank_score=0.91,
            )
        ],
        talent_moves=[
            VerifiedItem(
                cluster_id="c2",
                section=SectionType.TALENT_MOVES,
                data=TalentMoveItem(
                    person="Maya Lin",
                    previous_role="VP of Platform at Stripe",
                    new_role="Chief Product Officer at OrbitPay",
                    summary="Maya Lin joined OrbitPay ahead of its European expansion.",
                    source_urls=["https://techcrunch.com/2026/12/08/maya-lin-orbitpay"],
                ),
                grounding_score=0.65,
                needs_review=True,
                verification_notes=["Unverified entity 'OrbitPay' not found in source text"],
                rank_score=0.62,
            )
        ],
        startups_hiring=[
            VerifiedItem(
                cluster_id="c3",
                section=SectionType.STARTUPS_HIRING,
                data=StartupHiringItem(
                    company="Kestrel Robotics",
                    stage="Seed",
                    notable_roles=["Founding Robotics Engineer"],
                    apply_or_source_url="https://example.org/blog/kestrel-robotics-hiring",
                    source_urls=["https://example.org/blog/kestrel-robotics-hiring"],
                ),
                rank_score=0.77,
            )
        ],
        company_spotlight=[
            VerifiedItem(
                cluster_id="c4",
                section=SectionType.COMPANY_SPOTLIGHT,
                data=CompanySpotlightItem(
                    company="SynthGrid",
                    what_they_do="Builds real-time substation fault detection software.",
                    why_it_matters="Helps utilities prevent regional outages.",
                    source_urls=["https://example.org/blog/synthgrid-spotlight"],
                ),
                rank_score=0.74,
            )
        ],
    )


def test_assemble_edition_renders_markdown_and_json_cleanly() -> None:
    stats = RunStats(
        items_fetched=7,
        sources_succeeded=3,
        sources_failed=0,
        duplicates_merged=1,
        clusters_total=6,
        items_filtered_out=2,
        items_published=4,
        needs_review_count=1,
        llm_tokens_used=1250,
        llm_cost_estimate_usd=0.00045,
        duration_seconds=0.42,
    )
    edition = assemble_edition(
        edition_id="ed_test_001",
        generated_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        sections=_sample_sections(),
        run_stats=stats,
    )

    md = edition.markdown_text
    assert "# Tech & Startup News Digest" in md
    assert "`ed_test_001`" in md
    assert "## 1. Fundraising" in md
    assert "**Veloce AI** (Series B — $42M)" in md
    assert "## 2. Talent & Leadership Moves" in md
    assert "**Maya Lin**" in md
    assert "`[Needs Review]`" in md
    assert "*Review note:*" in md
    assert "## 3. Startups Hiring" in md
    assert "[Apply / Source](https://example.org/blog/kestrel-robotics-hiring)" in md
    assert "## 4. Company Spotlight" in md
    assert "### SynthGrid" in md
    assert "1,250 tokens ($0.000450)" in md

    payload = build_edition_json(edition)
    assert payload["edition_id"] == "ed_test_001"
    assert payload["run_stats"]["items_published"] == 4
    assert len(payload["sections"]["fundraising"]) == 1


def test_edition_store_saves_retrieves_latest_and_exports(tmp_path: Path) -> None:
    store = EditionStore(tmp_path / "test_editions.db")
    assert store.get_latest() is None

    t1 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(hours=2)

    ed_old = assemble_edition(
        edition_id="ed_old",
        generated_at=t1,
        sections=EditionSections(),
        run_stats=RunStats(),
    )
    ed_new = assemble_edition(
        edition_id="ed_new",
        generated_at=t2,
        sections=_sample_sections(),
        run_stats=RunStats(items_published=4),
    )
    store.save(ed_old)
    store.save(ed_new)

    latest = store.get_latest()
    assert latest is not None
    assert latest.edition_id == "ed_new"
    assert len(latest.sections.fundraising) == 1

    out_dir = tmp_path / "exported"
    md_path, json_path = store.export_files(latest, out_dir)
    assert md_path.exists()
    assert json_path.exists()
    assert "# Tech & Startup News Digest" in md_path.read_text(encoding="utf-8")
    parsed_json = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed_json["edition_id"] == "ed_new"


@pytest.mark.asyncio
async def test_full_pipeline_run_with_fixtures_and_mock_llm(tmp_path: Path) -> None:
    sources, transport = _build_fixture_transport(FIXTURES_DIR)
    settings = Settings(
        llm_provider="mock",
        database_path=str(tmp_path / "pipeline.db"),
        output_dir=str(tmp_path / "out"),
    )
    store = EditionStore(settings.database_path)

    async with httpx.AsyncClient(transport=transport) as http_client:
        pipeline = NewsDigestPipeline(
            settings=settings,
            sources=sources,
            http_client=http_client,
            store=store,
        )
        edition = await pipeline.run(use_mock_llm=True, export_dir=settings.output_dir)

    assert edition.run_stats.sources_succeeded == 3
    assert edition.run_stats.sources_failed == 0
    assert edition.run_stats.items_fetched == 7
    assert edition.run_stats.duplicates_merged == 1
    assert edition.run_stats.clusters_total == 6
    assert edition.run_stats.items_published >= 4
    assert len(edition.sections.fundraising) == 1
    assert len(edition.sections.talent_moves) == 1
    assert len(edition.sections.startups_hiring) == 1
    assert len(edition.sections.company_spotlight) >= 1

    assert store.get_latest() is not None
    assert (tmp_path / "out" / "edition.md").exists()
    assert (tmp_path / "out" / "edition.json").exists()
