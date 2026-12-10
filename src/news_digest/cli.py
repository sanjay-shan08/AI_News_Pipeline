"""CLI runner for generating digest editions locally or from saved fixture directories."""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

import httpx

from news_digest.config import HTMLSelectorConfig, SourceConfig, get_settings
from news_digest.digest.store import EditionStore
from news_digest.pipeline import NewsDigestPipeline


def _build_fixture_transport(fixtures_dir: Path) -> tuple[list[SourceConfig], httpx.MockTransport]:
    """Create offline fixture sources + MockTransport from a saved fixtures directory."""
    rss_xml = (fixtures_dir / "rss_techcrunch.xml").read_text(encoding="utf-8")
    atom_xml = (fixtures_dir / "atom_crunchbase.xml").read_text(encoding="utf-8")
    html_blog = (fixtures_dir / "html_blog.html").read_text(encoding="utf-8")
    html_detail = (fixtures_dir / "html_article_detail.html").read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "techcrunch.com" in url:
            return httpx.Response(200, text=rss_xml)
        if "crunchbase.com" in url:
            return httpx.Response(200, text=atom_xml)
        if url == "https://example.org/blog":
            return httpx.Response(200, text=html_blog)
        if url == "https://example.org/blog/kestrel-robotics-hiring":
            return httpx.Response(200, text=html_detail)
        if url == "https://example.org/blog/synthgrid-spotlight":
            return httpx.Response(
                200,
                text=(
                    "<article><p>SynthGrid builds real-time substation fault detection "
                    "software for regional utilities to prevent grid outages.</p></article>"
                ),
            )
        return httpx.Response(404)

    sources = [
        SourceConfig(name="TechCrunch", url="https://techcrunch.com/feed/", source_type="rss"),
        SourceConfig(name="Crunchbase News", url="https://news.crunchbase.com/feed/", source_type="rss"),
        SourceConfig(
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
        ),
    ]
    return sources, httpx.MockTransport(handler)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="news-digest",
        description="Run the Automated Tech & Startup News Digest pipeline.",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use deterministic MockLLMClient instead of calling a live LLM API.",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=None,
        help="Directory to export edition.md and edition.json.",
    )
    parser.add_argument(
        "--db-path",
        type=str,
        default=None,
        help="SQLite database path for storing editions.",
    )
    parser.add_argument(
        "--fixtures-dir",
        type=str,
        default=None,
        help="Optional directory of saved RSS/HTML fixtures for offline demo runs.",
    )
    parser.add_argument(
        "--max-items-per-section",
        type=int,
        default=None,
        help="Maximum stories to publish per editorial section.",
    )
    return parser.parse_args(argv)


async def _run_cli(args: argparse.Namespace) -> int:
    settings = get_settings()
    output_dir = args.output_dir or settings.output_dir
    db_path = args.db_path or settings.database_path
    store = EditionStore(db_path)

    sources = None
    http_client: httpx.AsyncClient | None = None
    if args.fixtures_dir:
        sources, transport = _build_fixture_transport(Path(args.fixtures_dir))
        http_client = httpx.AsyncClient(transport=transport)

    try:
        pipeline = NewsDigestPipeline(
            settings=settings,
            sources=sources,
            http_client=http_client,
            store=store,
        )
        edition = await pipeline.run(
            use_mock_llm=args.mock,
            max_items_per_section=args.max_items_per_section,
            save=True,
            export_dir=output_dir,
        )
    finally:
        if http_client is not None:
            await http_client.aclose()

    out_path = Path(output_dir)
    print(f"Edition ID:        {edition.edition_id}")
    print(f"Items Fetched:     {edition.run_stats.items_fetched}")
    print(f"Duplicates Merged: {edition.run_stats.duplicates_merged}")
    print(f"Items Published:   {edition.run_stats.items_published}")
    print(f"Needs Review:      {edition.run_stats.needs_review_count}")
    print(f"LLM Tokens / Cost: {edition.run_stats.llm_tokens_used} / ${edition.run_stats.llm_cost_estimate_usd:.6f}")
    print(f"Exported Files:    {out_path / 'edition.md'}, {out_path / 'edition.json'}")
    return 0


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    args = parse_args(argv)
    raise SystemExit(asyncio.run(_run_cli(args)))


if __name__ == "__main__":
    main()
