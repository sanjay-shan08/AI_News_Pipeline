# Project Context (`PROJECT_CONTEXT.md`)

> Living project memory covering goals, stack decisions, data flows, dependencies, constraints, and phase progress.

---

## 1. Project Identity & Goal

- **Project:** Automated Tech & Startup News Digest Pipeline (`news_digest`)
- **Origin:** AI Engineer Intern — 3-Day Trial Task
- **Core Objective:** Ingest tech/startup/hiring articles from 3+ web sources (2+ RSS/Atom feeds, 1+ HTML page), deduplicate overlapping stories into clusters, run strict LLM structured extraction into 4 editorial sections, verify extracted facts against source text, rank stories, and publish `edition.md` + `edition.json` via a minimal FastAPI API.

---

## 2. Tech Stack & Dependencies

### Runtime Stack
- **Python:** 3.14.3 (local environment; target compatibility Python `>=3.11`)
- **API Framework:** `fastapi` + `uvicorn`
- **Data Validation & Config:** `pydantic` (v2), `pydantic-settings`
- **HTTP Client:** `httpx` (async support + `MockTransport` for deterministic tests)
- **Feed & HTML Parsing:** `feedparser`, `beautifulsoup4`
- **Persistence:** Standard-library `sqlite3` + local JSON/Markdown output files
- **Similarity / Dedup:** Pure-Python canonical URL normalization + token Jaccard / `difflib.SequenceMatcher` + entity/number overlap (avoids brittle C-extension dependencies or external vector DBs)

### Dev / Test Stack
- `pytest` (unit & integration tests using saved HTML/RSS fixtures and mocked LLM payloads)
- `pytest-asyncio` (or `anyio`) for async connector & pipeline tests

---

## 3. End-to-End Pipeline Flow

1. **Ingestion (`ingestion`)**
   - Fetch raw items concurrently from configured RSS/Atom feeds and HTML news/blog pages.
   - Strip boilerplate (`<script>`, `<style>`, `<nav>`, `<header>`, `<footer>`, `<aside>`, ads/cookie banners) and normalize whitespace.
   - Produce `ArticleRecord`: `title`, `url`, `published_at` (UTC), `source_name`, `clean_text`.
   - Gracefully skip or fall back when individual feeds fail or optional fields (e.g., `published_at`) are missing.

2. **Deduplication (`dedup`)**
   - Canonicalize URLs (lowercase scheme/host, strip `utm_*`, `fbclid`, `gclid`, `mc_*`, `ref`, fragments, trailing slash).
   - Merge exact URL duplicates immediately.
   - Compute pairwise story similarity across normalized title + lead `clean_text` + shared capitalized entities/numeric tokens.
   - Group matching articles into a single `StoryCluster` preserving all original & canonical `source_urls`.

3. **Structured LLM Extraction (`extraction`)**
   - Pass each `StoryCluster` (canonical title, source URLs, combined bounded `clean_text`) to an LLM client configured for strict JSON output matching Pydantic schemas.
   - Classify into one of:
     - `fundraising` (`company`, `round`, `amount`, `investors`, `summary`)
     - `talent_moves` (`person`, `previous_role`, `new_role`, `summary`)
     - `startups_hiring` (`company`, `stage`, `notable_roles`, `apply_or_source_url`)
     - `company_spotlight` (`company`, `what_they_do`, `why_it_matters`)
     - `irrelevant` (dropped downstream)
   - Track `prompt_tokens`, `completion_tokens`, and estimated USD cost per run.

4. **Fact Grounding, Filtering & Ranking (`grounding`)**
   - **Source URL Enforcement:** Verify every URL in `source_urls` (and `apply_or_source_url`) belongs to the input cluster; strip/replace ungrounded URLs.
   - **Anti-Hallucination Check:** Deterministically verify extracted entities (`company`, `person`, `investors`) and numeric/currency claims (`$50M` ↔ `50 million`, rounds) against combined cluster `clean_text`. Flag discrepancies with `needs_review = True` and descriptive `verification_notes`.
   - **Filter & Rank:** Drop `irrelevant` or incomplete items; rank surviving items by recency decay, multi-source cluster size, LLM relevance, and grounding confidence.

5. **Digest Compilation & Publishing (`digest` + `api`)**
   - Build `edition.md` (clean newsletter format) and `edition.json` (CMS-ready payload + `RunStats`).
   - Persist draft editions in SQLite (`editions` table) and optional output files.
   - Serve via FastAPI (`POST /editions/generate`, `GET /editions/latest`).

---

## 4. Key Constraints & Design Decisions

- **No External Infra:** No vector database clusters, Redis/Kafka queues, or multi-agent frameworks.
- **No Auth / Complex UI:** Single-user/local API only; no React/Next.js frontend.
- **Offline-Testability First:** Every test must pass without live network calls or private LLM API keys (`httpx.MockTransport` + saved fixtures + `MockLLMClient`).
- **Explainability:** Deduplication thresholds, grounding rules, and ranking weights should be explicit, transparent, and easy to explain in a 3–5 minute demo walkthrough.
- **LLM Provider Flexibility:** Abstract `LLMClient` interface supporting OpenAI-compatible & Gemini REST endpoints via `httpx` + `.env` configuration, alongside a deterministic mock/replay client.

---

## 5. Current Phase & Decisions Needed

- **Completed:** Workspace inspection (`src/news_digest/ingestion/` stub exists), Implementation Plan approved/created, initial documentation files (`README.md`, `PROJECT_CONTEXT.md`, `ARCHITECTURE.md`).
- **Pending User Input (Optional / Defaults Available):**
  - Preferred live LLM provider for demo (defaults to supporting Gemini & OpenAI-compatible via `.env`, plus offline mock).
  - Preferred 2+ RSS & 1+ HTML sources (defaults will target reliable tech/startup/hiring feeds & pages).
- **Next Up:** **Phase 1 (Day 1)** — `pyproject.toml`, `.env.example`, `schemas.py`, `config.py`, ingestion connectors + cleaner, URL normalizer + clusterer, and Day 1 unit tests with saved fixtures.
