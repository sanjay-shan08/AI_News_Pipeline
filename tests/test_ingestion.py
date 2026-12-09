"""Phase 1 unit tests for clean text extraction and multi-source RSS/HTML ingestion."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from news_digest.config import HTMLSelectorConfig, SourceConfig
from news_digest.ingestion.base import ingest_sources
from news_digest.ingestion.cleaner import extract_clean_text, parse_datetime
from news_digest.ingestion.html import HTMLConnector
from news_digest.ingestion.rss import RSSConnector

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _read_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def test_extract_clean_text_strips_boilerplate_and_ads() -> None:
    html = _read_fixture("html_article_detail.html")
    cleaned = extract_clean_text(html, content_selector="article")

    assert "Kestrel Robotics raised a Seed round" in cleaned
    assert "Founding Robotics Engineer" in cleaned
    assert "Top Navigation Menu" not in cleaned
    assert "Sponsored: Upgrade your SaaS stack" not in cleaned
    assert "Enter your email" not in cleaned
    assert "Site Footer Links" not in cleaned


def test_parse_datetime_handles_multiple_formats_and_missing_values() -> None:
    assert parse_datetime("2026-12-08T15:15:00Z") == datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    assert parse_datetime("Tue, 08 Dec 2026 14:30:00 GMT") == datetime(2026, 12, 8, 14, 30, tzinfo=timezone.utc)
    assert parse_datetime("December 8, 2026") == datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
    assert parse_datetime("") is None
    assert parse_datetime("not-a-date") is None
    assert parse_datetime(None) is None


@pytest.mark.asyncio
async def test_rss_connector_parses_rss_and_strips_html() -> None:
    rss_xml = _read_fixture("rss_techcrunch.xml")
    detail_html = _read_fixture("html_article_detail.html")

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://techcrunch.com/feed/":
            return httpx.Response(200, text=rss_xml)
        if str(request.url) == "https://techcrunch.com/2026/12/07/cloud-gpu-pricing/":
            return httpx.Response(200, text=detail_html)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    config = SourceConfig(
        name="TechCrunch",
        url="https://techcrunch.com/feed/",
        source_type="rss",
        fetch_full_article=True,
    )

    async with httpx.AsyncClient(transport=transport) as client:
        connector = RSSConnector(config=config, min_text_length_for_skip_fetch=50)
        articles = await connector.fetch(client)

    assert len(articles) == 3
    first = articles[0]
    assert first.title == "Veloce AI raises $42M Series B led by Sequoia Capital"
    assert first.source_name == "TechCrunch"
    assert first.published_at == datetime(2026, 12, 8, 14, 30, tzinfo=timezone.utc)
    assert "$42M Series B" in first.clean_text
    assert "Subscribe to our daily newsletter" not in first.clean_text

    second = articles[1]
    assert "trackEvent" not in second.clean_text
    assert "Chief Product Officer" in second.clean_text

    # Third item had no pubDate and short summary, so it gracefully enriched from detail_html
    third = articles[2]
    assert third.published_at is None
    assert "apply directly through the engineering careers page" in third.clean_text


@pytest.mark.asyncio
async def test_rss_connector_parses_atom_feed() -> None:
    atom_xml = _read_fixture("atom_crunchbase.xml")

    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=atom_xml))
    config = SourceConfig(
        name="Crunchbase News",
        url="https://news.crunchbase.com/feed/",
        source_type="rss",
    )

    async with httpx.AsyncClient(transport=transport) as client:
        articles = await RSSConnector(config=config).fetch(client)

    assert len(articles) == 2
    assert articles[0].title == "Enterprise AI Router Veloce AI Closes $42 Million Series B"
    assert articles[0].published_at == datetime(2026, 12, 8, 15, 15, tzinfo=timezone.utc)
    assert "San Francisco startup Veloce AI" in articles[0].clean_text


@pytest.mark.asyncio
async def test_html_connector_scrapes_cards_resolves_urls_and_enriches() -> None:
    listing_html = _read_fixture("html_blog.html")
    detail_html = _read_fixture("html_article_detail.html")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://example.org/blog":
            return httpx.Response(200, text=listing_html)
        if url == "https://example.org/blog/kestrel-robotics-hiring":
            return httpx.Response(200, text=detail_html)
        if url == "https://example.org/blog/synthgrid-spotlight":
            return httpx.Response(500, text="Server error")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    config = SourceConfig(
        name="Startup Blog",
        url="https://example.org/blog",
        source_type="html",
        fetch_full_article=True,
        selectors=HTMLSelectorConfig(
            item_selector="article.post-card",
            title_selector="h2 a",
            link_selector="h2 a",
            date_selector="time",
            summary_selector="p",
            article_body_selector="article",
        ),
    )

    async with httpx.AsyncClient(transport=transport) as client:
        articles = await HTMLConnector(config=config).fetch(client)

    # Duplicate link card is skipped -> 2 unique items
    assert len(articles) == 2

    assert articles[0].url == "https://example.org/blog/kestrel-robotics-hiring"
    assert articles[0].published_at == datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
    assert "Embedded Firmware Engineer" in articles[0].clean_text
    assert "Top Navigation Menu" not in articles[0].clean_text

    # Second article fetch returned 500 -> gracefully falls back to card snippet
    assert articles[1].url == "https://example.org/blog/synthgrid-spotlight"
    assert "substation fault detection software" in articles[1].clean_text


@pytest.mark.asyncio
async def test_ingest_sources_isolates_failing_source() -> None:
    rss_xml = _read_fixture("rss_techcrunch.xml")
    atom_xml = _read_fixture("atom_crunchbase.xml")
    listing_html = _read_fixture("html_blog.html")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "techcrunch.com" in url:
            return httpx.Response(200, text=rss_xml)
        if "crunchbase.com" in url:
            return httpx.Response(200, text=atom_xml)
        if "example.org" in url:
            return httpx.Response(200, text=listing_html)
        return httpx.Response(503, text="Upstream unavailable")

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
        SourceConfig(name="Broken Feed", url="https://broken.invalid/feed.xml", source_type="rss"),
    ]

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await ingest_sources(sources, client=client)

    assert result.sources_succeeded == 3
    assert result.sources_failed == 1
    assert len(result.articles) == 7  # 3 + 2 + 2
