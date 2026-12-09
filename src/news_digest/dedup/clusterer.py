"""Event-level story deduplication and clustering into StoryCluster records."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from news_digest.dedup.url_norm import normalize_url
from news_digest.schemas import ArticleRecord, StoryCluster

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "new",
        "of",
        "on",
        "or",
        "our",
        "out",
        "over",
        "that",
        "the",
        "their",
        "this",
        "to",
        "up",
        "was",
        "with",
        "will",
        # High-frequency news/startup filler words that shouldn't drive merges alone
        "startup",
        "startups",
        "company",
        "companies",
        "announces",
        "announced",
        "closes",
        "closed",
        "raises",
        "raised",
        "secures",
        "secured",
        "funding",
        "round",
        "joins",
        "named",
        "appoints",
        "appointed",
        "report",
        "reports",
        "says",
        "said",
        "ahead",
        "expand",
        "scale",
    }
)

_CURRENCY_WORD_RE = re.compile(
    r"\$?\s*(\d+(?:\.\d+)?)\s*(million|billion|thousand|mn|bn|m|b|k)\b",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-z0-9]+(?:\.[a-z0-9]+)?", re.IGNORECASE)
_CAP_ENTITY_RE = re.compile(r"\b([A-Z][a-zA-Z0-9]{2,}|[A-Z]{2,})\b")

_UNIT_MAP = {
    "million": "m",
    "mn": "m",
    "m": "m",
    "billion": "b",
    "bn": "b",
    "b": "b",
    "thousand": "k",
    "k": "k",
}


@dataclass
class DedupResult:
    """Output of URL normalization and story clustering."""

    clusters: list[StoryCluster]
    duplicates_merged: int


def _normalize_money_and_units(text: str) -> str:
    """Normalize currency/scale expressions (e.g. '$42 million' -> '42m') for comparison."""

    def _repl(match: re.Match[str]) -> str:
        num = match.group(1)
        unit = _UNIT_MAP.get(match.group(2).lower(), match.group(2).lower())
        return f" {num}{unit} "

    return _CURRENCY_WORD_RE.sub(_repl, text)


def _tokenize(text: str) -> list[str]:
    normalized = _normalize_money_and_units(text)
    tokens = _WORD_RE.findall(normalized.lower())
    return [tok for tok in tokens if tok not in _STOPWORDS and len(tok) > 1]


def _extract_salient_tokens(title: str, lead_text: str) -> set[str]:
    """Extract proper-noun entities and normalized monetary/round tokens."""
    combined = f"{title} {lead_text}"
    entities = {
        match.group(1).lower()
        for match in _CAP_ENTITY_RE.finditer(combined)
        if match.group(1).lower() not in _STOPWORDS
    }
    normalized = _normalize_money_and_units(combined)
    amounts = {
        tok
        for tok in _WORD_RE.findall(normalized.lower())
        if re.fullmatch(r"\d+(?:\.\d+)?[mbk]", tok)
    }
    return entities | amounts


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _overlap_coeff(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def compute_story_similarity(a: ArticleRecord, b: ArticleRecord) -> float:
    """Compute a transparent composite similarity score in [0.0, 1.0] for two articles."""
    title_a_tokens = set(_tokenize(a.title))
    title_b_tokens = set(_tokenize(b.title))

    norm_title_a = " ".join(_tokenize(a.title))
    norm_title_b = " ".join(_tokenize(b.title))
    seq_ratio = SequenceMatcher(None, norm_title_a, norm_title_b).ratio() if (norm_title_a and norm_title_b) else 0.0

    title_jaccard = _jaccard(title_a_tokens, title_b_tokens)
    title_sim = max(title_jaccard, 0.5 * title_jaccard + 0.5 * seq_ratio)

    lead_a = a.clean_text[:500]
    lead_b = b.clean_text[:500]
    body_a_tokens = title_a_tokens | set(_tokenize(lead_a))
    body_b_tokens = title_b_tokens | set(_tokenize(lead_b))
    body_jaccard = _jaccard(body_a_tokens, body_b_tokens)

    salient_a = _extract_salient_tokens(a.title, lead_a)
    salient_b = _extract_salient_tokens(b.title, lead_b)
    salient_shared = salient_a & salient_b
    salient_sim = _overlap_coeff(salient_a, salient_b)

    # Guard against merging distinct stories that share only 1 generic entity or amount
    if len(salient_shared) < 2 and title_jaccard < 0.4:
        salient_sim *= 0.25

    score = 0.40 * title_sim + 0.35 * body_jaccard + 0.25 * salient_sim
    return round(min(max(score, 0.0), 1.0), 4)


def _pick_better_article(existing: ArticleRecord, candidate: ArticleRecord) -> ArticleRecord:
    """Choose the richer representation when two records share the exact same canonical URL."""
    existing_score = (len(existing.clean_text), existing.published_at is not None)
    candidate_score = (len(candidate.clean_text), candidate.published_at is not None)
    if candidate_score > existing_score:
        if candidate.published_at is None and existing.published_at is not None:
            return candidate.model_copy(update={"published_at": existing.published_at})
        return candidate
    if existing.published_at is None and candidate.published_at is not None:
        return existing.model_copy(update={"published_at": candidate.published_at})
    return existing


def _build_cluster(articles: list[ArticleRecord]) -> StoryCluster:
    """Create a deterministic StoryCluster from grouped ArticleRecord items."""
    sorted_articles = sorted(
        articles,
        key=lambda art: (
            -(art.published_at.timestamp()) if art.published_at else 0.0,
            art.source_name.lower(),
            art.canonical_url or art.url,
        ),
    )

    canonical_urls: list[str] = []
    seen_urls: set[str] = set()
    for art in sorted_articles:
        u = art.canonical_url or normalize_url(art.url)
        if u and u not in seen_urls:
            seen_urls.add(u)
            canonical_urls.append(u)

    digest_input = "|".join(sorted(canonical_urls))
    cluster_id = f"cluster_{hashlib.sha256(digest_input.encode('utf-8')).hexdigest()[:12]}"

    # Prefer the longest informative title as canonical_title
    canonical_title = max(sorted_articles, key=lambda art: len(art.title)).title
    dates = [art.published_at for art in sorted_articles if art.published_at is not None]
    latest_published_at = max(dates) if dates else None

    return StoryCluster(
        cluster_id=cluster_id,
        canonical_title=canonical_title,
        articles=sorted_articles,
        source_urls=canonical_urls,
        latest_published_at=latest_published_at,
    )


class StoryClusterer:
    """Deduplicates URLs and clusters articles covering the same news event."""

    def __init__(
        self,
        similarity_threshold: float = 0.55,
        max_days_apart: int = 14,
    ) -> None:
        self.similarity_threshold = similarity_threshold
        self.max_days_apart = max_days_apart

    def _within_time_window(self, a: ArticleRecord, b: ArticleRecord) -> bool:
        if a.published_at is None or b.published_at is None:
            return True
        delta_days = abs((a.published_at - b.published_at).total_seconds()) / 86400.0
        return delta_days <= self.max_days_apart

    def cluster(self, articles: list[ArticleRecord]) -> DedupResult:
        """Normalize URLs, collapse exact duplicates, and cluster overlapping event coverage."""
        if not articles:
            return DedupResult(clusters=[], duplicates_merged=0)

        # Stage 1: Exact canonical URL deduplication
        by_canonical_url: dict[str, ArticleRecord] = {}
        for article in articles:
            canonical = normalize_url(article.url)
            normalized_art = article.model_copy(update={"canonical_url": canonical})
            key = canonical or article.url
            if key in by_canonical_url:
                by_canonical_url[key] = _pick_better_article(by_canonical_url[key], normalized_art)
            else:
                by_canonical_url[key] = normalized_art

        unique_articles = list(by_canonical_url.values())

        # Stage 2: Event-level greedy clustering across distinct canonical URLs
        groups: list[list[ArticleRecord]] = []
        for article in unique_articles:
            best_group_idx: int | None = None
            best_score = 0.0

            for idx, group in enumerate(groups):
                group_scores = [
                    compute_story_similarity(article, member)
                    for member in group
                    if self._within_time_window(article, member)
                ]
                if not group_scores:
                    continue
                max_sim = max(group_scores)
                if max_sim >= self.similarity_threshold and max_sim > best_score:
                    best_score = max_sim
                    best_group_idx = idx

            if best_group_idx is not None:
                groups[best_group_idx].append(article)
            else:
                groups.append([article])

        clusters = [_build_cluster(group) for group in groups]
        duplicates_merged = len(articles) - len(clusters)
        return DedupResult(clusters=clusters, duplicates_merged=duplicates_merged)


def cluster_articles(
    articles: list[ArticleRecord],
    *,
    similarity_threshold: float = 0.55,
    max_days_apart: int = 14,
) -> DedupResult:
    """Convenience function wrapping StoryClusterer.cluster()."""
    return StoryClusterer(
        similarity_threshold=similarity_threshold,
        max_days_apart=max_days_apart,
    ).cluster(articles)
