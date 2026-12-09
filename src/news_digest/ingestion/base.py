"""Base connector contract, HTTP helpers, and concurrent source ingestion."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from news_digest.config import SourceConfig
from news_digest.schemas import ArticleRecord

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": "NewsDigestBot/0.1 (+https://github.com/local/news-digest)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/html, */*;q=0.8",
}


@dataclass
class IngestionResult:
    """Aggregated outcome from running all configured connectors."""

    articles: list[ArticleRecord]
    sources_succeeded: int
    sources_failed: int


class SourceConnector(ABC):
    """Abstract connector interface implemented by RSS and HTML source adapters."""

    def __init__(self, config: SourceConfig, default_max_items: int = 15) -> None:
        self.config = config
        self.max_items = config.max_items or default_max_items

    @abstractmethod
    async def fetch(self, client: httpx.AsyncClient) -> list[ArticleRecord]:
        """Fetch and parse clean ArticleRecord items from the configured source."""


async def fetch_text(client: httpx.AsyncClient, url: str, timeout: float = 15.0) -> str:
    """Perform an HTTP GET request and return decoded response text."""
    response = await client.get(
        url,
        headers=DEFAULT_HEADERS,
        timeout=timeout,
        follow_redirects=True,
    )
    response.raise_for_status()
    return response.text


def build_connector(
    config: SourceConfig,
    *,
    default_max_items: int = 15,
    min_rss_text_length_for_skip_fetch: int = 240,
) -> SourceConnector:
    """Instantiate the appropriate connector implementation for a SourceConfig."""
    from news_digest.ingestion.html import HTMLConnector
    from news_digest.ingestion.rss import RSSConnector

    if config.source_type == "rss":
        return RSSConnector(
            config=config,
            default_max_items=default_max_items,
            min_text_length_for_skip_fetch=min_rss_text_length_for_skip_fetch,
        )
    if config.source_type == "html":
        return HTMLConnector(config=config, default_max_items=default_max_items)
    raise ValueError(f"Unsupported source_type: {config.source_type}")


async def ingest_sources(
    sources: list[SourceConfig],
    *,
    client: httpx.AsyncClient | None = None,
    timeout_seconds: float = 15.0,
    max_items_per_source: int = 15,
    min_rss_text_length_for_skip_fetch: int = 240,
) -> IngestionResult:
    """Fetch all enabled sources concurrently, isolating per-source failures."""
    enabled_sources = [s for s in sources if s.enabled]
    if not enabled_sources:
        return IngestionResult(articles=[], sources_succeeded=0, sources_failed=0)

    owns_client = client is None
    active_client = client or httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=True)

    async def _run_one(source: SourceConfig) -> list[ArticleRecord]:
        connector = build_connector(
            source,
            default_max_items=max_items_per_source,
            min_rss_text_length_for_skip_fetch=min_rss_text_length_for_skip_fetch,
        )
        return await connector.fetch(active_client)

    try:
        outcomes = await asyncio.gather(
            *(_run_one(src) for src in enabled_sources),
            return_exceptions=True,
        )
    finally:
        if owns_client:
            await active_client.aclose()

    articles: list[ArticleRecord] = []
    succeeded = 0
    failed = 0

    for source, outcome in zip(enabled_sources, outcomes):
        if isinstance(outcome, Exception):
            failed += 1
            logger.warning("Source '%s' (%s) failed: %s", source.name, source.url, outcome)
        else:
            succeeded += 1
            articles.extend(outcome)

    return IngestionResult(
        articles=articles,
        sources_succeeded=succeeded,
        sources_failed=failed,
    )
