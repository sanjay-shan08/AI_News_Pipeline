"""Phase 2 unit tests for URL normalization and story deduplication clustering."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from news_digest.config import HTMLSelectorConfig, SourceConfig
from news_digest.dedup import (
    StoryClusterer,
    cluster_articles,
    compute_story_similarity,
    normalize_url,
)
from news_digest.ingestion import ingest_sources
from news_digest.schemas import ArticleRecord

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_normalize_url_strips_tracking_params_fragments_and_normalizes_host() -> None:
    raw = "HTTPS://www.TechCrunch.com:443/2026/12/08/veloce-ai/?utm_source=rss&b=2&utm_medium=feed&fbclid=xyz&a=1#comments"
    assert normalize_url(raw) == "https://techcrunch.com/2026/12/08/veloce-ai?a=1&b=2"

    assert normalize_url("https://example.com/") == "https://example.com/"
    assert normalize_url("http://example.com:80//blog//post/") == "http://example.com/blog/post"
    assert normalize_url("https://example.com:8443/api?ref=hn") == "https://example.com:8443/api"
    assert normalize_url("") == ""
    assert normalize_url("not-a-valid-url") == "not-a-valid-url"


def test_cluster_articles_collapses_exact_canonical_url_duplicates() -> None:
    t0 = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    articles = [
        ArticleRecord(
            title="OrbitPay appoints Maya Lin",
            url="https://techcrunch.com/2026/12/08/orbitpay-maya/?utm_source=rss",
            published_at=None,
            source_name="TechCrunch",
            clean_text="Short snippet.",
        ),
        ArticleRecord(
            title="OrbitPay appoints Maya Lin",
            url="https://www.techcrunch.com/2026/12/08/orbitpay-maya/?fbclid=abc123#top",
            published_at=t0,
            source_name="TechCrunch Mirror",
            clean_text="OrbitPay appointed former Stripe VP Maya Lin as Chief Product Officer for Europe.",
        ),
    ]

    result = cluster_articles(articles)
    assert result.duplicates_merged == 1
    assert len(result.clusters) == 1

    cluster = result.clusters[0]
    assert cluster.source_urls == ["https://techcrunch.com/2026/12/08/orbitpay-maya"]
    assert cluster.latest_published_at == t0
    assert "Chief Product Officer" in cluster.articles[0].clean_text


def test_cluster_articles_groups_cross_source_coverage_and_separates_distinct_stories() -> None:
    t1 = datetime(2026, 12, 8, 14, 30, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)

    tc_veloce = ArticleRecord(
        title="Veloce AI raises $42M Series B led by Sequoia Capital",
        url="https://techcrunch.com/2026/12/08/veloce-ai-series-b/?utm_source=rss",
        published_at=t1,
        source_name="TechCrunch",
        clean_text=(
            "Veloce AI announced a $42M Series B round led by Sequoia Capital "
            "with participation from Benchmark to scale enterprise inference routing."
        ),
    )
    cb_veloce = ArticleRecord(
        title="Enterprise AI Router Veloce AI Closes $42 Million Series B",
        url="https://news.crunchbase.com/ai/veloce-ai-42m-series-b/?ref=atom",
        published_at=t2,
        source_name="Crunchbase News",
        clean_text=(
            "San Francisco startup Veloce AI secured $42 million in Series B financing "
            "from Sequoia Capital and Benchmark to expand multi-cloud model routing."
        ),
    )
    distinct_same_amount = ArticleRecord(
        title="Kestrel Robotics raises $42M Series B for warehouse drones",
        url="https://techcrunch.com/2026/12/08/kestrel-robotics-42m/",
        published_at=t2,
        source_name="TechCrunch",
        clean_text=(
            "Boston robotics startup Kestrel Robotics raised $42M led by Founders Fund "
            "to deploy autonomous aerial inspection drones."
        ),
    )
    distinct_same_company = ArticleRecord(
        title="Veloce AI open-sources latency benchmark suite",
        url="https://techcrunch.com/2026/12/08/veloce-open-source-benchmark/",
        published_at=t2,
        source_name="TechCrunch",
        clean_text=(
            "Veloce AI released an open-source evaluation tool measuring p99 token latency "
            "across self-hosted GPU clusters."
        ),
    )

    assert compute_story_similarity(tc_veloce, cb_veloce) >= 0.55
    assert compute_story_similarity(tc_veloce, distinct_same_amount) < 0.55
    assert compute_story_similarity(tc_veloce, distinct_same_company) < 0.55

    result = cluster_articles([tc_veloce, distinct_same_amount, cb_veloce, distinct_same_company])
    assert result.duplicates_merged == 1
    assert len(result.clusters) == 3

    veloce_cluster = next(c for c in result.clusters if c.source_count == 2)
    assert set(veloce_cluster.source_urls) == {
        "https://techcrunch.com/2026/12/08/veloce-ai-series-b",
        "https://news.crunchbase.com/ai/veloce-ai-42m-series-b",
    }
    assert veloce_cluster.latest_published_at == t2


def test_clusterer_respects_time_window_guard() -> None:
    t_old = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    t_new = t_old + timedelta(days=30)

    a = ArticleRecord(
        title="Acme Cloud raises Series A from Sequoia",
        url="https://news.a.com/acme-series-a",
        published_at=t_old,
        source_name="Source A",
        clean_text="Acme Cloud announced Series A funding from Sequoia Capital.",
    )
    b = ArticleRecord(
        title="Acme Cloud raises Series A from Sequoia",
        url="https://news.b.com/acme-series-a-follow",
        published_at=t_new,
        source_name="Source B",
        clean_text="Acme Cloud announced Series A funding from Sequoia Capital.",
    )

    result = StoryClusterer(similarity_threshold=0.55, max_days_apart=14).cluster([a, b])
    assert result.duplicates_merged == 0
    assert len(result.clusters) == 2


def test_cluster_articles_empty_and_deterministic_ids() -> None:
    empty = cluster_articles([])
    assert empty.clusters == []
    assert empty.duplicates_merged == 0

    art = ArticleRecord(
        title="SynthGrid telemetry launch",
        url="https://example.org/blog/synthgrid/?utm_campaign=launch",
        source_name="Blog",
        clean_text="SynthGrid builds real-time substation fault detection.",
    )
    first = cluster_articles([art]).clusters[0]
    second = cluster_articles([art]).clusters[0]
    assert first.cluster_id == second.cluster_id
    assert first.cluster_id.startswith("cluster_")


@pytest.mark.asyncio
async def test_phase1_fixtures_ingest_and_dedup_end_to_end() -> None:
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

    assert len(ingested.articles) == 7
    deduped = cluster_articles(ingested.articles)
    # Veloce AI appears in TechCrunch RSS and Crunchbase Atom -> merged into 1 cluster
    assert deduped.duplicates_merged == 1
    assert len(deduped.clusters) == 6
