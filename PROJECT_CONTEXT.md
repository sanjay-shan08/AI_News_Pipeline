# Project Context (`PROJECT_CONTEXT.md`)

> Living project memory covering goals, stack decisions, data flows, dependencies, constraints, and phase progress.

---

## 1. Project Identity & Goal

- **Project:** Automated Tech & Startup News Digest Pipeline (`news_digest`)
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
- `pytest` (`9.2.0` installed in `.venv`) — unit & integration tests using saved HTML/RSS fixtures and `httpx.MockTransport`
- `pytest-asyncio` (`1.5.0`, `asyncio_mode = "auto"`, `asyncio_default_fixture_loop_scope = "function"`)

### Environment Notes
- On Windows with Application Control enabled, `python -m venv .venv` works cleanly, whereas `uv venv` stub executables can be blocked by policy (`os error 4551`). Always use `.venv\Scripts\python.exe` created by stdlib `venv`.
- Default configured sources in `src/news_digest/config.py`: `TechCrunch` (RSS), `Crunchbase News` (RSS), and `Y Combinator Jobs (HN)` (HTML).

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

## 5. Current Phase & Progress

- **Completed:**
  - **Phase 0:** Documentation & architecture blueprint (`README.md`, `PROJECT_CONTEXT.md`, `ARCHITECTURE.md`).
  - **Phase 1:** Project scaffolding (`pyproject.toml`, `.env.example`, `.gitignore`), `config.py`, `schemas.py`, modular ingestion (`ingestion/base.py`, `cleaner.py`, `rss.py`, `html.py`), saved RSS/Atom/HTML fixtures, and `tests/test_ingestion.py` (**6 passed**).
  - **Phase 2:** URL canonicalization (`dedup/url_norm.py` stripping `utm_*`, tracking params, `www.`, default ports, fragments) and event-level clustering (`dedup/clusterer.py` with currency/unit normalization, entity/amount overlap guard, 14-day window guard, deterministic `cluster_<hash>` IDs) plus `tests/test_dedup.py` (**6 passed**).
  - **Phase 3:** Provider-agnostic LLM extraction (`extraction/llm_client.py` supporting OpenAI-compatible, Gemini, and deterministic `MockLLMClient`; `prompts.py`; `extractor.py` with code-fence stripping, single repair retry, and `TokenUsage` tracking), deterministic anti-hallucination verifier (`grounding/verifier.py` enforcing cluster `source_urls`, entity matching, contiguous round phrase checks, and normalized currency claims), filter/ranker (`grounding/ranker.py`), `tests/fixtures/llm_responses.json`, and `tests/test_extraction_grounding.py` (**8 passed**).
  - **Phase 4:** Digest compilation (`digest/builder.py` producing `edition.md` & `edition.json`), SQLite persistence (`digest/store.py`), end-to-end orchestrator (`pipeline.py` with `RunStats` telemetry), FastAPI service (`api.py`: `GET /health`, `POST /editions/generate`, `GET /editions/latest`, `GET /editions/latest/markdown`), CLI (`cli.py`), sample outputs (`examples/edition.{md,json}`), and `tests/test_digest_builder.py` + `tests/test_api.py` (**24 total passed in 1.32s** offline, zero API keys required).
- **Remaining / Pre-Submission:**
  - Optional live-source + live-LLM smoke run with real `.env` API key before recording the 3–5 min Loom walkthrough.
  - Commit & push Phase 4 + documentation updates to GitHub (`origin/main`).
