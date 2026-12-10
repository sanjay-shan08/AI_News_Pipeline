"""Deterministic anti-hallucination fact-grounding verifier."""

from __future__ import annotations

import re

from news_digest.dedup.url_norm import normalize_url
from news_digest.schemas import (
    CompanySpotlightItem,
    ExtractionResponse,
    FundraisingItem,
    SectionType,
    StartupHiringItem,
    StoryCluster,
    TalentMoveItem,
    VerifiedItem,
)

_PUNCT_SPACE_RE = re.compile(r"[^a-z0-9]+")
_CURRENCY_SCALE_RE = re.compile(
    r"\$?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(million|billion|thousand|mn|bn|m|b|k)\b",
    re.IGNORECASE,
)
_DOLLAR_PLAIN_RE = re.compile(r"\$\s*(\d+(?:,\d{3})*(?:\.\d+)?)\b")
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


def _normalize_for_match(text: str) -> str:
    return _PUNCT_SPACE_RE.sub(" ", text.lower()).strip()


def _entity_in_text(entity: str, normalized_source: str) -> bool:
    """Return True if an entity name appears in source text (punctuation/case-insensitive)."""
    cleaned = _normalize_for_match(entity)
    if not cleaned:
        return True
    if cleaned in normalized_source:
        return True
    # Fallback: all tokens appear in the source (keep single-char tokens like "X" or "C")
    tokens = cleaned.split()
    source_tokens = set(normalized_source.split())
    return bool(tokens) and all(tok in source_tokens for tok in tokens)


def _phrase_in_text(phrase: str, normalized_source: str) -> bool:
    """Return True when an exact normalized phrase (e.g. 'Series B') appears contiguously."""
    cleaned = _normalize_for_match(phrase)
    if not cleaned:
        return True
    return f" {cleaned} " in f" {normalized_source} "


def _extract_normalized_amounts(text: str) -> set[str]:
    """Normalize monetary claims (e.g. '$42 million', '$42M', '$42,000,000' -> '42m')."""
    claims: set[str] = set()
    for match in _CURRENCY_SCALE_RE.finditer(text):
        raw_num = match.group(1).replace(",", "")
        unit = _UNIT_MAP.get(match.group(2).lower(), match.group(2).lower())
        num_val = float(raw_num)
        num_str = f"{num_val:g}"
        claims.add(f"{num_str}{unit}")

    for match in _DOLLAR_PLAIN_RE.finditer(text):
        # Skip if immediately followed by scale unit already captured above
        end_idx = match.end()
        tail = text[end_idx : end_idx + 12].lstrip().lower()
        if any(tail.startswith(u) for u in ("million", "billion", "thousand", "mn", "bn", "m", "b", "k")):
            continue
        raw_num = match.group(1).replace(",", "")
        num_val = float(raw_num)
        if num_val >= 1_000_000_000 and num_val % 1_000_000_000 == 0:
            claims.add(f"{num_val / 1_000_000_000:g}b")
        elif num_val >= 1_000_000 and num_val % 1_000_000 == 0:
            claims.add(f"{num_val / 1_000_000:g}m")
        elif num_val >= 1_000 and num_val % 1_000 == 0:
            claims.add(f"{num_val / 1_000:g}k")
        else:
            claims.add(f"${num_val:g}")
    return claims


def _build_allowed_url_lookup(cluster: StoryCluster) -> dict[str, str]:
    """Map normalized allowed URLs back to canonical cluster URLs."""
    allowed: dict[str, str] = {}
    for url in cluster.source_urls:
        norm = normalize_url(url)
        if norm:
            allowed[norm] = url
    for art in cluster.articles:
        for candidate in (art.canonical_url, art.url):
            norm = normalize_url(candidate)
            if norm and norm not in allowed:
                allowed[norm] = art.canonical_url or art.url
    return allowed


def _enforce_source_urls(
    extracted_urls: list[str],
    allowed_lookup: dict[str, str],
    fallback_urls: list[str],
    notes: list[str],
) -> tuple[list[str], float]:
    """Enforce exact cluster source_urls membership and flag fabricated URLs."""
    valid_urls: list[str] = []
    removed_urls: list[str] = []
    seen: set[str] = set()

    for raw_url in extracted_urls:
        norm = normalize_url(raw_url)
        if norm in allowed_lookup:
            canonical = allowed_lookup[norm]
            if canonical not in seen:
                seen.add(canonical)
                valid_urls.append(canonical)
        elif raw_url.strip():
            removed_urls.append(raw_url.strip())

    penalty = 0.0
    if removed_urls:
        notes.append(f"Removed ungrounded source URL(s): {', '.join(removed_urls)}")
        penalty += 0.35

    if not valid_urls:
        valid_urls = list(fallback_urls)
        notes.append("Missing or ungrounded source_urls; restored from cluster sources")
        penalty += 0.20

    return valid_urls, penalty


def verify_item(cluster: StoryCluster, extraction: ExtractionResponse) -> VerifiedItem | None:
    """Verify extracted fields and URLs against cluster source text; return None if irrelevant."""
    item = extraction.item
    if item.section == SectionType.IRRELEVANT:
        return None

    notes: list[str] = []
    penalty = 0.0
    combined_raw = cluster.combined_text
    normalized_source = _normalize_for_match(combined_raw)
    source_amounts = _extract_normalized_amounts(combined_raw)
    allowed_lookup = _build_allowed_url_lookup(cluster)

    verified_urls, url_penalty = _enforce_source_urls(
        item.source_urls, allowed_lookup, cluster.source_urls, notes
    )
    penalty += url_penalty

    # Check key entities and numeric claims per section
    entities_to_check: list[tuple[str, str]] = []
    claim_texts: list[str] = []

    if isinstance(item, FundraisingItem):
        if item.company:
            entities_to_check.append(("company", item.company))
        for inv in item.investors:
            if inv:
                entities_to_check.append(("investor", inv))
        if item.amount:
            claim_texts.append(item.amount)
        if item.summary:
            claim_texts.append(item.summary)
        if item.round and not _phrase_in_text(item.round, normalized_source):
            notes.append(f"Funding round '{item.round}' not found in source text")
            penalty += 0.20
        updated_data = item.model_copy(update={"source_urls": verified_urls})

    elif isinstance(item, TalentMoveItem):
        if item.person:
            entities_to_check.append(("person", item.person))
        if item.summary:
            claim_texts.append(item.summary)
        updated_data = item.model_copy(update={"source_urls": verified_urls})

    elif isinstance(item, StartupHiringItem):
        if item.company:
            entities_to_check.append(("company", item.company))
        apply_url = item.apply_or_source_url.strip()
        if apply_url:
            norm_apply = normalize_url(apply_url)
            if norm_apply in allowed_lookup:
                apply_url = allowed_lookup[norm_apply]
            elif apply_url not in combined_raw and norm_apply not in combined_raw:
                notes.append(f"Removed ungrounded apply_or_source_url: {apply_url}")
                apply_url = verified_urls[0] if verified_urls else ""
                penalty += 0.30
        elif verified_urls:
            apply_url = verified_urls[0]
        updated_data = item.model_copy(
            update={"source_urls": verified_urls, "apply_or_source_url": apply_url}
        )

    elif isinstance(item, CompanySpotlightItem):
        if item.company:
            entities_to_check.append(("company", item.company))
        claim_texts.extend([item.what_they_do, item.why_it_matters])
        updated_data = item.model_copy(update={"source_urls": verified_urls})

    else:
        return None

    for label, entity in entities_to_check:
        if not _entity_in_text(entity, normalized_source):
            notes.append(f"Unverified {label} '{entity}' not found in source text")
            penalty += 0.25

    extracted_amounts = _extract_normalized_amounts(" ".join(t for t in claim_texts if t))
    unverified_amounts = sorted(extracted_amounts - source_amounts)
    if unverified_amounts:
        notes.append(
            f"Monetary/numeric claim(s) not found in source text: {', '.join(unverified_amounts)}"
        )
        penalty += 0.35

    grounding_score = round(max(0.0, 1.0 - penalty), 4)
    needs_review = bool(notes) or grounding_score < 0.8

    return VerifiedItem(
        cluster_id=cluster.cluster_id,
        section=updated_data.section,
        data=updated_data,
        published_at=cluster.latest_published_at,
        source_count=cluster.source_count,
        llm_relevance=extraction.relevance_score,
        grounding_score=grounding_score,
        needs_review=needs_review,
        verification_notes=notes,
        rank_score=0.0,
    )
