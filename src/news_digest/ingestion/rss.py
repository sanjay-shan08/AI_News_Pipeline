"""Modular RSS/Atom feed connector using httpx + feedparser."""

from __future__ import annotations

import logging
from typing import Any

import feedparser
import httpx

from news_digest.config import SourceConfig
from news_digest.ingestion.base import SourceConnector, fetch_text
from news_digest.ingestion.cleaner import extract_clean_text, parse_datetime
from news_digest.schemas import ArticleRecord

logger = logging.getLogger(__name__)


def _extract_entry_body(entry: Any) -> str:
    """Extract the richest available text/HTML block from a feedparser entry."""
    content_blocks = entry.get("content") or []
    if content_blocks and isinstance(content_blocks, list):
        rich_parts = [block.get("value", "") for block in content_blocks if isinstance(block, dict)]
        joined = "\n".join(part for part in rich_parts if part)
        if joined.strip():
            return joined

    for key in ("summary", "description", "subtitle"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def _extract_entry_datetime(entry: Any):
    """Extract and normalize publication timestamp from common RSS/Atom fields."""
    for parsed_key in ("published_parsed", "updated_parsed", "created_parsed"):
        parsed = entry.get(parsed_key)
        if parsed is not None:
            dt = parse_datetime(parsed)
            if dt is not None:
                return dt

    for raw_key in ("published", "updated", "pubDate", "created"):
        raw = entry.get(raw_key)
        if raw:
            dt = parse_datetime(raw)
            if dt is not None:
                return dt

    return None


class RSSConnector(SourceConnector):
    """Ingests articles from an RSS or Atom feed with optional full-article enrichment."""

    def __init__(
        self,
        config: SourceConfig,
        default_max_items: int = 15,
        min_text_length_for_skip_fetch: int = 240,
    ) -> None:
        super().__init__(config=config, default_max_items=default_max_items)
        self.min_text_length_for_skip_fetch = min_text_length_for_skip_fetch

    async def fetch(self, client: httpx.AsyncClient) -> list[ArticleRecord]:
        feed_xml = await fetch_text(client, self.config.url)
        parsed = feedparser.parse(feed_xml)

        records: list[ArticleRecord] = []
        for entry in (parsed.entries or [])[: self.max_items]:
            title = extract_clean_text(str(entry.get("title") or ""))
            url = str(entry.get("link") or "").strip()
            if not title or not url:
                continue

            raw_body = _extract_entry_body(entry)
            clean_text = extract_clean_text(raw_body)

            if (
                self.config.fetch_full_article
                and len(clean_text) < self.min_text_length_for_skip_fetch
            ):
                clean_text = await self._enrich_article(client, url, fallback=clean_text)

            records.append(
                ArticleRecord(
                    title=title,
                    url=url,
                    published_at=_extract_entry_datetime(entry),
                    source_name=self.config.name,
                    clean_text=clean_text or title,
                )
            )

        return records

    async def _enrich_article(
        self,
        client: httpx.AsyncClient,
        url: str,
        fallback: str,
    ) -> str:
        """Fetch linked article HTML and extract clean body text, falling back safely."""
        try:
            article_html = await fetch_text(client, url)
            enriched = extract_clean_text(
                article_html,
                content_selector=self.config.selectors.article_body_selector,
            )
            return enriched if len(enriched) > len(fallback) else fallback
        except Exception as exc:
            logger.debug("Full-article enrichment failed for %s: %s", url, exc)
            return fallback
