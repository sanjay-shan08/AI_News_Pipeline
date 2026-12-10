"""Phase 3 unit tests for LLM extraction, anti-hallucination grounding, and ranking."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from news_digest.config import HTMLSelectorConfig, SourceConfig
from news_digest.dedup import cluster_articles
from news_digest.extraction import (
    ClusterExtractor,
    GeminiClient,
    MockLLMClient,
    OpenAICompatClient,
)
from news_digest.grounding import filter_and_rank, verify_item
from news_digest.ingestion import ingest_sources
from news_digest.schemas import (
    ArticleRecord,
    CompanySpotlightItem,
    ExtractionResponse,
    FundraisingItem,
    SectionType,
    StoryCluster,
    VerifiedItem,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_llm_fixtures() -> dict[str, dict]:
    return json.loads((FIXTURES_DIR / "llm_responses.json").read_text(encoding="utf-8"))


def _make_veloce_cluster() -> StoryCluster:
    t1 = datetime(2026, 12, 8, 14, 30, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    return StoryCluster(
        cluster_id="cluster_veloce001",
        canonical_title="Veloce AI raises $42M Series B led by Sequoia Capital",
        latest_published_at=t2,
        source_urls=[
            "https://techcrunch.com/2026/12/08/veloce-ai-series-b",
            "https://news.crunchbase.com/ai/veloce-ai-42m-series-b",
        ],
        articles=[
            ArticleRecord(
                title="Veloce AI raises $42M Series B led by Sequoia Capital",
                url="https://techcrunch.com/2026/12/08/veloce-ai-series-b?utm_source=rss",
                canonical_url="https://techcrunch.com/2026/12/08/veloce-ai-series-b",
                published_at=t1,
                source_name="TechCrunch",
                clean_text="Veloce AI announced a $42M Series B round led by Sequoia Capital with Benchmark.",
            ),
            ArticleRecord(
                title="Enterprise AI Router Veloce AI Closes $42 Million Series B",
                url="https://news.crunchbase.com/ai/veloce-ai-42m-series-b",
                canonical_url="https://news.crunchbase.com/ai/veloce-ai-42m-series-b",
                published_at=t2,
                source_name="Crunchbase News",
                clean_text="Veloce AI secured $42 million in Series B financing from Sequoia Capital and Benchmark.",
            ),
        ],
    )


@pytest.mark.asyncio
async def test_openai_and_gemini_clients_parse_responses_and_usage() -> None:
    fixtures = _load_llm_fixtures()
    expected_json = json.dumps(fixtures["valid_talent_move"])

    def openai_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-openai-key"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": expected_json}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 100, "total_tokens": 300},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(openai_handler)) as http_client:
        client = OpenAICompatClient(
            api_key="test-openai-key",
            input_cost_per_1m=1.0,
            output_cost_per_1m=2.0,
            http_client=http_client,
        )
        raw, usage = await client.complete_json("sys", "user")

    assert json.loads(raw)["item"]["person"] == "Maya Lin"
    assert usage.total_tokens == 300
    assert usage.estimated_cost_usd == pytest.approx(0.0004)

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "test-gemini-key"
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": expected_json}]}}],
                "usageMetadata": {
                    "promptTokenCount": 150,
                    "candidatesTokenCount": 50,
                    "totalTokenCount": 200,
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)) as http_client:
        g_client = GeminiClient(
            api_key="test-gemini-key",
            input_cost_per_1m=0.5,
            output_cost_per_1m=1.5,
            http_client=http_client,
        )
        raw_g, usage_g = await g_client.complete_json("sys", "user")

    assert json.loads(raw_g)["item"]["section"] == "talent_moves"
    assert usage_g.total_tokens == 200
    assert usage_g.estimated_cost_usd == pytest.approx(0.00015)


@pytest.mark.asyncio
async def test_cluster_extractor_strips_fences_and_retries_repair() -> None:
    fixtures = _load_llm_fixtures()
    cluster = _make_veloce_cluster()

    fenced_valid = f"```json\n{json.dumps(fixtures['valid_fundraising'])}\n```"
    mock_client = MockLLMClient(
        responses=[
            "{not valid json",
            fenced_valid,
        ]
    )
    extractor = ClusterExtractor(mock_client, retry_on_invalid_json=True)
    result = await extractor.extract_all([cluster])

    assert len(mock_client.calls) == 2
    assert len(result.outcomes) == 1
    outcome = result.outcomes[0]
    assert outcome.error is None
    assert outcome.response is not None
    assert isinstance(outcome.response.item, FundraisingItem)
    assert outcome.response.item.company == "Veloce AI"
    assert result.total_usage.total_tokens > 0


@pytest.mark.asyncio
async def test_cluster_extractor_gracefully_handles_unrecoverable_failure() -> None:
    cluster = _make_veloce_cluster()
    mock_client = MockLLMClient(responses=["bad json 1", "bad json 2"])
    extractor = ClusterExtractor(mock_client, retry_on_invalid_json=True)

    outcome = await extractor.extract_one(cluster)
    assert outcome.response is None
    assert outcome.error is not None


def test_verify_item_passes_clean_grounded_fundraising_and_normalizes_currency() -> None:
    fixtures = _load_llm_fixtures()
    cluster = _make_veloce_cluster()
    extraction = ExtractionResponse.model_validate(fixtures["valid_fundraising"])

    verified = verify_item(cluster, extraction)
    assert verified is not None
    assert verified.needs_review is False
    assert verified.grounding_score == 1.0
    assert verified.verification_notes == []
    assert verified.data.source_urls == cluster.source_urls


def test_verify_item_catches_hallucinated_amount_investor_round_and_url() -> None:
    fixtures = _load_llm_fixtures()
    cluster = _make_veloce_cluster()
    extraction = ExtractionResponse.model_validate(fixtures["hallucinated_fundraising"])

    verified = verify_item(cluster, extraction)
    assert verified is not None
    assert verified.needs_review is True
    assert verified.grounding_score < 0.8
    # Fabricated URL stripped; only valid cluster URL preserved
    assert verified.data.source_urls == ["https://techcrunch.com/2026/12/08/veloce-ai-series-b"]

    joined_notes = " | ".join(verified.verification_notes)
    assert "hallucinated.invalid" in joined_notes
    assert "Phantom Capital" in joined_notes
    assert "Series C" in joined_notes
    assert "99m" in joined_notes


def test_verify_item_replaces_ungrounded_apply_url_and_drops_irrelevant() -> None:
    fixtures = _load_llm_fixtures()

    hiring_cluster = StoryCluster(
        cluster_id="cluster_kestrel",
        canonical_title="Kestrel Robotics Is Hiring",
        source_urls=["https://example.org/blog/kestrel-robotics-hiring"],
        articles=[
            ArticleRecord(
                title="Kestrel Robotics Is Hiring",
                url="https://example.org/blog/kestrel-robotics-hiring",
                canonical_url="https://example.org/blog/kestrel-robotics-hiring",
                source_name="Startup Blog",
                clean_text="Seed-stage startup Kestrel Robotics is hiring Founding Robotics Engineer and Perception ML Lead.",
            )
        ],
    )
    hiring_ext = ExtractionResponse.model_validate(fixtures["hallucinated_hiring"])
    verified_hiring = verify_item(hiring_cluster, hiring_ext)

    assert verified_hiring is not None
    assert verified_hiring.needs_review is True
    assert verified_hiring.data.apply_or_source_url == "https://example.org/blog/kestrel-robotics-hiring"
    assert verified_hiring.data.source_urls == ["https://example.org/blog/kestrel-robotics-hiring"]

    irrelevant_ext = ExtractionResponse.model_validate(fixtures["irrelevant_espresso"])
    assert verify_item(hiring_cluster, irrelevant_ext) is None


def test_filter_and_rank_drops_incomplete_and_orders_by_signal_and_recency() -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)

    incomplete = VerifiedItem(
        cluster_id="c_empty",
        section=SectionType.FUNDRAISING,
        data=FundraisingItem(company="", summary="", source_urls=["https://a.com"]),
        llm_relevance=0.9,
        grounding_score=1.0,
    )
    older_flagged = VerifiedItem(
        cluster_id="c_old",
        section=SectionType.COMPANY_SPOTLIGHT,
        data=CompanySpotlightItem(
            company="OldCo",
            what_they_do="Legacy monitoring.",
            why_it_matters="Used by SMBs.",
            source_urls=["https://a.com"],
        ),
        published_at=now - timedelta(days=3),
        source_count=1,
        llm_relevance=0.7,
        grounding_score=0.5,
        needs_review=True,
    )
    fresh_multi = VerifiedItem(
        cluster_id="c_fresh",
        section=SectionType.COMPANY_SPOTLIGHT,
        data=CompanySpotlightItem(
            company="FreshCo",
            what_they_do="Real-time telemetry.",
            why_it_matters="Cuts outage triage time.",
            source_urls=["https://a.com", "https://b.com"],
        ),
        published_at=now - timedelta(hours=4),
        source_count=2,
        llm_relevance=0.85,
        grounding_score=1.0,
        needs_review=False,
    )

    ranked = filter_and_rank(
        [incomplete, older_flagged, fresh_multi],
        max_items_per_section=2,
        now=now,
    )
    assert ranked.items_filtered_out == 1
    assert ranked.items_published == 2
    assert ranked.needs_review_count == 1
    assert [i.cluster_id for i in ranked.sections.company_spotlight] == ["c_fresh", "c_old"]


@pytest.mark.asyncio
async def test_phase1_to_phase3_mock_pipeline_end_to_end() -> None:
    rss_xml = (FIXTURES_DIR / "rss_techcrunch.xml").read_text(encoding="utf-8")
    atom_xml = (FIXTURES_DIR / "atom_crunchbase.xml").read_text(encoding="utf-8")
    html_blog = (FIXTURES_DIR / "html_blog.html").read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "techcrunch.com" in url:
            return httpx.Response(200, text=rss_xml)
        if "crunchbase.com" in url:
            return httpx.Response(200, text=atom_xml)
        if "example.org" in url:
            return httpx.Response(200, text=html_blog)
        return httpx.Response(404)

    sources = [
        SourceConfig(name="TechCrunch", url="https://techcrunch.com/feed/", source_type="rss"),
        SourceConfig(name="Crunchbase News", url="https://news.crunchbase.com/feed/", source_type="rss"),
        SourceConfig(
            name="Startup Blog",
            url="https://example.org/blog",
            source_type="html",
            fetch_full_article=False,
            selectors=HTMLSelectorConfig(
                item_selector="article.post-card",
                title_selector="h2 a",
                link_selector="h2 a",
                date_selector="time",
                summary_selector="p",
            ),
        ),
    ]

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ingested = await ingest_sources(sources, client=client)

    deduped = cluster_articles(ingested.articles)
    extractor = ClusterExtractor(MockLLMClient())
    batch = await extractor.extract_all(deduped.clusters)

    verified = [
        v
        for outcome in batch.outcomes
        if outcome.response is not None
        for v in [verify_item(outcome.cluster, outcome.response)]
        if v is not None
    ]
    ranked = filter_and_rank(verified)

    # All 4 sections populated, espresso item dropped as irrelevant
    assert len(ranked.sections.fundraising) == 1
    assert len(ranked.sections.talent_moves) == 1
    assert len(ranked.sections.startups_hiring) == 1
    assert len(ranked.sections.company_spotlight) >= 1
    assert ranked.sections.fundraising[0].needs_review is False
    assert batch.total_usage.total_tokens > 0
