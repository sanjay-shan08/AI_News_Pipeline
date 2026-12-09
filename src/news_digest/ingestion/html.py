"""Modular HTML news/blog/hiring page connector using BeautifulSoup4."""

from __future__ import annotations

import logging
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup, Tag

from news_digest.config import SourceConfig
from news_digest.ingestion.base import SourceConnector, fetch_text
from news_digest.ingestion.cleaner import extract_clean_text, parse_datetime
from news_digest.schemas import ArticleRecord

logger = logging.getLogger(__name__)


def _extract_card_date(card: Tag, date_selector: str | None):
    """Extract publication date from a card element via datetime attribute or text."""
    if not date_selector:
        return None
    date_el = card.select_one(date_selector)
    if date_el is None:
        return None
    raw_attr = date_el.get("datetime")
    if raw_attr:
        parsed = parse_datetime(str(raw_attr))
        if parsed is not None:
            return parsed
    return parse_datetime(date_el.get_text(" ", strip=True))


class HTMLConnector(SourceConnector):
    """Scrapes article listings from an HTML page and optionally fetches full article bodies."""

    async def fetch(self, client: httpx.AsyncClient) -> list[ArticleRecord]:
        listing_html = await fetch_text(client, self.config.url)
        soup = BeautifulSoup(listing_html, "html.parser")
        sel = self.config.selectors

        cards = soup.select(sel.item_selector)
        records: list[ArticleRecord] = []
        seen_urls: set[str] = set()

        for card in cards:
            if len(records) >= self.max_items:
                break

            link_el = card.select_one(sel.link_selector)
            if link_el is None or not link_el.get("href"):
                continue

            href = str(link_el["href"]).strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue

            full_url = urljoin(self.config.url, href)
            if full_url in seen_urls:
                continue

            title_el = card.select_one(sel.title_selector)
            raw_title = (
                title_el.get_text(" ", strip=True)
                if title_el is not None
                else link_el.get_text(" ", strip=True)
            )
            title = extract_clean_text(raw_title)
            if not title:
                continue

            seen_urls.add(full_url)

            snippet = ""
            if sel.summary_selector:
                summary_el = card.select_one(sel.summary_selector)
                if summary_el is not None:
                    snippet = extract_clean_text(summary_el.get_text(" ", strip=True))

            published_at = _extract_card_date(card, sel.date_selector)
            clean_text = snippet

            if self.config.fetch_full_article:
                clean_text = await self._fetch_article_body(client, full_url, fallback=snippet)

            records.append(
                ArticleRecord(
                    title=title,
                    url=full_url,
                    published_at=published_at,
                    source_name=self.config.name,
                    clean_text=clean_text or title,
                )
            )

        return records

    async def _fetch_article_body(
        self,
        client: httpx.AsyncClient,
        url: str,
        fallback: str,
    ) -> str:
        """Fetch an individual HTML article page and extract clean main text."""
        try:
            article_html = await fetch_text(client, url)
            body = extract_clean_text(
                article_html,
                content_selector=self.config.selectors.article_body_selector,
            )
            return body or fallback
        except Exception as exc:
            logger.debug("HTML article fetch failed for %s: %s", url, exc)
            return fallback
