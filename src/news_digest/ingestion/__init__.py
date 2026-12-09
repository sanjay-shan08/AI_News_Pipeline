"""Multi-source ingestion connectors and HTML text cleaning utilities."""

from news_digest.ingestion.base import IngestionResult, SourceConnector, build_connector, ingest_sources
from news_digest.ingestion.cleaner import extract_clean_text, parse_datetime
from news_digest.ingestion.html import HTMLConnector
from news_digest.ingestion.rss import RSSConnector

__all__ = [
    "HTMLConnector",
    "IngestionResult",
    "RSSConnector",
    "SourceConnector",
    "build_connector",
    "extract_clean_text",
    "ingest_sources",
    "parse_datetime",
]
