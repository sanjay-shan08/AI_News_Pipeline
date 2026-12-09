"""Configuration and default source definitions for news_digest."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class HTMLSelectorConfig(BaseModel):
    """CSS selectors for extracting article cards from an HTML listing page."""

    item_selector: str = "article"
    title_selector: str = "h2, h3, a"
    link_selector: str = "a[href]"
    date_selector: str | None = "time"
    summary_selector: str | None = "p"
    article_body_selector: str | None = "article, main"


class SourceConfig(BaseModel):
    """Configuration for a single news ingestion source."""

    name: str
    url: str
    source_type: Literal["rss", "html"]
    enabled: bool = True
    fetch_full_article: bool = False
    max_items: int | None = None
    selectors: HTMLSelectorConfig = Field(default_factory=HTMLSelectorConfig)


DEFAULT_SOURCES: list[SourceConfig] = [
    SourceConfig(
        name="TechCrunch",
        url="https://techcrunch.com/feed/",
        source_type="rss",
        fetch_full_article=False,
    ),
    SourceConfig(
        name="Crunchbase News",
        url="https://news.crunchbase.com/feed/",
        source_type="rss",
        fetch_full_article=False,
    ),
    SourceConfig(
        name="Y Combinator Blog",
        url="https://www.ycombinator.com/blog",
        source_type="html",
        fetch_full_article=True,
        selectors=HTMLSelectorConfig(
            item_selector="div.post, article, div[class*='post']",
            title_selector="h1, h2, h3, a[class*='title'], a",
            link_selector="a[href*='/blog/'], a[href]",
            date_selector="time, span[class*='date'], div[class*='date']",
            summary_selector="p",
            article_body_selector="article, main, div[class*='content']",
        ),
    ),
]


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM configuration
    llm_provider: Literal["mock", "openai", "gemini"] = "mock"
    llm_model: str = "gpt-4o-mini"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    gemini_api_key: str = ""
    llm_input_cost_per_1m: float = 0.15
    llm_output_cost_per_1m: float = 0.60

    # Ingestion & deduplication
    http_timeout_seconds: float = 15.0
    max_items_per_source: int = 15
    dedup_similarity_threshold: float = 0.55
    min_rss_text_length_for_skip_fetch: int = 240

    # Digest & storage
    max_items_per_section: int = 5
    database_path: str = "data/editions.db"
    output_dir: str = "output"

    def get_default_sources(self) -> list[SourceConfig]:
        """Return enabled default sources."""
        return [s for s in DEFAULT_SOURCES if s.enabled]


def get_settings() -> Settings:
    """Return a fresh Settings instance."""
    return Settings()
