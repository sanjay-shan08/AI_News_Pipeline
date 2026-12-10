"""End-to-end pipeline orchestrator tying ingestion, dedup, extraction, grounding, and digest output."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

from news_digest.config import Settings, SourceConfig, get_settings
from news_digest.dedup import cluster_articles
from news_digest.digest.builder import assemble_edition
from news_digest.digest.store import EditionStore
from news_digest.extraction import ClusterExtractor, LLMClient, build_llm_client
from news_digest.grounding import filter_and_rank, verify_item
from news_digest.ingestion import ingest_sources
from news_digest.schemas import Edition, RunStats, VerifiedItem

logger = logging.getLogger(__name__)


class NewsDigestPipeline:
    """Coordinates all stages of the automated news gathering and digest pipeline."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        sources: list[SourceConfig] | None = None,
        llm_client: LLMClient | None = None,
        http_client: httpx.AsyncClient | None = None,
        store: EditionStore | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.sources = sources if sources is not None else self.settings.get_default_sources()
        self._llm_client = llm_client
        self._http_client = http_client
        self.store = store or EditionStore(self.settings.database_path)

    async def run(
        self,
        *,
        use_mock_llm: bool = False,
        max_items_per_section: int | None = None,
        save: bool = True,
        export_dir: str | Path | None = None,
    ) -> Edition:
        """Execute ingestion -> dedup -> extraction -> grounding/ranking -> digest compilation."""
        started = time.perf_counter()

        # 1. Ingestion
        ingestion = await ingest_sources(
            self.sources,
            client=self._http_client,
            timeout_seconds=self.settings.http_timeout_seconds,
            max_items_per_source=self.settings.max_items_per_source,
            min_rss_text_length_for_skip_fetch=self.settings.min_rss_text_length_for_skip_fetch,
        )

        # 2. URL Normalization & Story Deduplication
        deduped = cluster_articles(
            ingestion.articles,
            similarity_threshold=self.settings.dedup_similarity_threshold,
        )

        # 3. Structured LLM Extraction
        active_llm = (
            build_llm_client(self.settings, force_mock=True, http_client=self._http_client)
            if use_mock_llm
            else (
                self._llm_client
                or build_llm_client(self.settings, http_client=self._http_client)
            )
        )
        extractor = ClusterExtractor(active_llm)
        extraction_batch = await extractor.extract_all(deduped.clusters)

        # 4. Anti-Hallucination Fact Grounding & Filtering / Ranking
        verified_items: list[VerifiedItem] = []
        filtered_from_extraction = 0

        for outcome in extraction_batch.outcomes:
            if outcome.response is None:
                filtered_from_extraction += 1
                continue
            verified = verify_item(outcome.cluster, outcome.response)
            if verified is None:
                filtered_from_extraction += 1
                continue
            verified_items.append(verified)

        limit = max_items_per_section or self.settings.max_items_per_section
        ranked = filter_and_rank(verified_items, max_items_per_section=limit)

        duration = round(time.perf_counter() - started, 3)
        stats = RunStats(
            items_fetched=len(ingestion.articles),
            sources_succeeded=ingestion.sources_succeeded,
            sources_failed=ingestion.sources_failed,
            duplicates_merged=deduped.duplicates_merged,
            clusters_total=len(deduped.clusters),
            items_filtered_out=filtered_from_extraction + ranked.items_filtered_out,
            items_published=ranked.items_published,
            needs_review_count=ranked.needs_review_count,
            llm_tokens_used=extraction_batch.total_usage.total_tokens,
            llm_cost_estimate_usd=extraction_batch.total_usage.estimated_cost_usd,
            duration_seconds=duration,
        )

        # 5. Digest Compilation & Persistence
        edition = assemble_edition(sections=ranked.sections, run_stats=stats)
        if save:
            self.store.save(edition)
        if export_dir is not None:
            self.store.export_files(edition, export_dir)

        logger.info(
            "Pipeline run complete | edition=%s fetched=%d merged=%d clusters=%d "
            "published=%d needs_review=%d tokens=%d cost=$%.6f duration=%.2fs",
            edition.edition_id,
            stats.items_fetched,
            stats.duplicates_merged,
            stats.clusters_total,
            stats.items_published,
            stats.needs_review_count,
            stats.llm_tokens_used,
            stats.llm_cost_estimate_usd,
            stats.duration_seconds,
        )
        return edition
