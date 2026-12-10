"""Prompt templates and strict JSON schema guidance for structured story extraction."""

from __future__ import annotations

from news_digest.schemas import StoryCluster

SYSTEM_PROMPT = """You are a senior tech & startup newsletter editor extracting structured facts from news clusters.
Return ONLY a single valid JSON object matching the exact schema below—no markdown fences, no commentary.

Rules:
1. Classify the story cluster into exactly ONE section:
   - "fundraising": venture capital, seed, Series A/B/C+, debt, or strategic funding announcements.
   - "talent_moves": executive, founder, or notable leadership hires, promotions, or departures.
   - "startups_hiring": startups actively recruiting or announcing open roles/hiring drives.
   - "company_spotlight": deep or multi-source coverage of a startup/tech company, product launch, or trend (prefer when source_count >= 2 and not purely a single funding/hiring/move item).
   - "irrelevant": consumer lifestyle, unrelated gadgets, spam, or off-topic content.
2. Output JSON structure:
   {
     "relevance_score": <float 0.0 to 1.0>,
     "item": { ...section-specific fields... }
   }
3. Exact section schemas:
   - fundraising: {"section": "fundraising", "company": str, "round": str, "amount": str, "investors": [str], "summary": str, "source_urls": [str]}
   - talent_moves: {"section": "talent_moves", "person": str, "previous_role": str, "new_role": str, "summary": str, "source_urls": [str]}
   - startups_hiring: {"section": "startups_hiring", "company": str, "stage": str, "notable_roles": [str], "apply_or_source_url": str, "source_urls": [str]}
   - company_spotlight: {"section": "company_spotlight", "company": str, "what_they_do": str, "why_it_matters": str, "source_urls": [str]}
   - irrelevant: {"section": "irrelevant", "reason": str, "source_urls": [str]}
4. Grounding requirements:
   - Use ONLY facts explicitly stated in the provided source text.
   - Do NOT invent dollar amounts, investors, job titles, or URLs. Leave unknown strings as "" and unknown lists as [].
   - Copy "source_urls" verbatim from the "Allowed source_urls" list provided for the cluster.
"""


def build_extraction_messages(cluster: StoryCluster, max_text_chars: int = 6000) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) for a single StoryCluster."""
    allowed_urls = "\n".join(f"- {u}" for u in cluster.source_urls)
    body = cluster.combined_text[:max_text_chars]
    user_prompt = (
        f"Cluster ID: {cluster.cluster_id}\n"
        f"Source count: {cluster.source_count}\n"
        f"Canonical title: {cluster.canonical_title}\n"
        f"Allowed source_urls:\n{allowed_urls}\n\n"
        f"Source articles:\n{body}"
    )
    return SYSTEM_PROMPT, user_prompt


def build_repair_prompt(invalid_output: str, validation_error: str) -> str:
    """Build a concise repair instruction when initial LLM output fails JSON/Pydantic validation."""
    return (
        "Your previous JSON output failed schema validation.\n"
        f"Validation error:\n{validation_error}\n\n"
        f"Previous output:\n{invalid_output[:1500]}\n\n"
        "Return ONLY a corrected valid JSON object matching the exact schema."
    )
