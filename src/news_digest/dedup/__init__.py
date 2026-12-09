"""URL canonicalization and event-level story deduplication."""

from news_digest.dedup.clusterer import (
    DedupResult,
    StoryClusterer,
    cluster_articles,
    compute_story_similarity,
)
from news_digest.dedup.url_norm import normalize_url

__all__ = [
    "DedupResult",
    "StoryClusterer",
    "cluster_articles",
    "compute_story_similarity",
    "normalize_url",
]
