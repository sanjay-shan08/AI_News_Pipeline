"""Cluster-level LLM structured extraction with strict Pydantic validation & retry."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass

from pydantic import ValidationError

from news_digest.extraction.llm_client import LLMClient
from news_digest.extraction.prompts import build_extraction_messages, build_repair_prompt
from news_digest.schemas import ExtractionResponse, StoryCluster, TokenUsage

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _strip_code_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = _CODE_FENCE_RE.sub("", text).strip()
    return text


def _sum_usage(usages: list[TokenUsage]) -> TokenUsage:
    prompt = sum(u.prompt_tokens for u in usages)
    completion = sum(u.completion_tokens for u in usages)
    total = sum(u.total_tokens for u in usages)
    cost = round(sum(u.estimated_cost_usd for u in usages), 6)
    return TokenUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        estimated_cost_usd=cost,
    )


@dataclass
class ClusterExtractionOutcome:
    """Extraction result and token telemetry for one StoryCluster."""

    cluster: StoryCluster
    response: ExtractionResponse | None
    usage: TokenUsage
    error: str | None = None


@dataclass
class BatchExtractionResult:
    """Aggregated extraction outcomes and total token/cost usage across clusters."""

    outcomes: list[ClusterExtractionOutcome]
    total_usage: TokenUsage


class ClusterExtractor:
    """Extracts strict Pydantic-validated structured records from StoryClusters."""

    def __init__(
        self,
        llm_client: LLMClient,
        *,
        max_concurrency: int = 5,
        max_text_chars: int = 6000,
        retry_on_invalid_json: bool = True,
    ) -> None:
        self.llm_client = llm_client
        self.max_concurrency = max(max_concurrency, 1)
        self.max_text_chars = max_text_chars
        self.retry_on_invalid_json = retry_on_invalid_json

    async def extract_one(self, cluster: StoryCluster) -> ClusterExtractionOutcome:
        """Extract and validate structured output for one cluster, retrying once on schema error."""
        system_prompt, user_prompt = build_extraction_messages(
            cluster, max_text_chars=self.max_text_chars
        )
        usages: list[TokenUsage] = []

        try:
            raw_json, usage = await self.llm_client.complete_json(system_prompt, user_prompt)
            usages.append(usage)
        except Exception as exc:
            logger.warning("LLM call failed for %s: %s", cluster.cluster_id, exc)
            return ClusterExtractionOutcome(
                cluster=cluster,
                response=None,
                usage=_sum_usage(usages),
                error=str(exc),
            )

        cleaned = _strip_code_fences(raw_json)
        try:
            parsed = ExtractionResponse.model_validate_json(cleaned)
            return ClusterExtractionOutcome(
                cluster=cluster,
                response=parsed,
                usage=_sum_usage(usages),
            )
        except (ValidationError, ValueError) as first_err:
            if not self.retry_on_invalid_json:
                return ClusterExtractionOutcome(
                    cluster=cluster,
                    response=None,
                    usage=_sum_usage(usages),
                    error=str(first_err),
                )

            logger.info("Retrying schema repair for %s after validation error", cluster.cluster_id)
            repair_prompt = f"{user_prompt}\n\n{build_repair_prompt(cleaned, str(first_err))}"
            try:
                repaired_raw, repair_usage = await self.llm_client.complete_json(
                    system_prompt, repair_prompt
                )
                usages.append(repair_usage)
                repaired_parsed = ExtractionResponse.model_validate_json(
                    _strip_code_fences(repaired_raw)
                )
                return ClusterExtractionOutcome(
                    cluster=cluster,
                    response=repaired_parsed,
                    usage=_sum_usage(usages),
                )
            except Exception as second_err:
                logger.warning(
                    "Repair extraction failed for %s: %s", cluster.cluster_id, second_err
                )
                return ClusterExtractionOutcome(
                    cluster=cluster,
                    response=None,
                    usage=_sum_usage(usages),
                    error=str(second_err),
                )

    async def extract_all(self, clusters: list[StoryCluster]) -> BatchExtractionResult:
        """Extract all clusters concurrently with bounded concurrency."""
        if not clusters:
            return BatchExtractionResult(outcomes=[], total_usage=TokenUsage())

        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def _bounded(cluster: StoryCluster) -> ClusterExtractionOutcome:
            async with semaphore:
                return await self.extract_one(cluster)

        outcomes = list(await asyncio.gather(*(_bounded(c) for c in clusters)))
        total_usage = _sum_usage([o.usage for o in outcomes])
        return BatchExtractionResult(outcomes=outcomes, total_usage=total_usage)
