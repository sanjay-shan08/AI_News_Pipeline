"""Fact-grounding verification and relevance/recency ranking."""

from news_digest.grounding.ranker import RankingResult, compute_rank_score, filter_and_rank, is_publishable
from news_digest.grounding.verifier import verify_item

__all__ = [
    "RankingResult",
    "compute_rank_score",
    "filter_and_rank",
    "is_publishable",
    "verify_item",
]
