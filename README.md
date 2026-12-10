# Automated Tech & Startup News Digest Pipeline

An automated news-gathering, deduplication, LLM structured extraction, fact-grounding, and digest-publishing pipeline built in Python

> **Status:** Phase 3 (LLM Structured Extraction, Fact Grounding & Ranking) complete & verified (`20 passed`). Building Phase 4 next.

---

## Overview

The pipeline collects tech, startup, and hiring news from multiple web sources (2+ RSS/Atom feeds and 1+ HTML news/blog page), normalizes and deduplicates overlapping coverage into story clusters, extracts strict schema-validated summaries using an LLM, verifies extracted facts against source text to prevent hallucinations, ranks stories by recency and signal quality, and outputs ready-to-publish `edition.md` and `edition.json` digests served via a minimal FastAPI publishing API.

### Key Capabilities

- **Multi-Source Ingestion:** Modular connectors for RSS/Atom feeds (`feedparser`) and HTML news/blog pages (`httpx` + `beautifulsoup4`) with clean text extraction (stripping HTML tags, navbars, footers, and ads).
- **URL Normalization & Deduplication:** Strips tracking parameters (`utm_*`, `fbclid`, `gclid`, `ref`, fragments) and clusters articles covering the same event into a single `StoryCluster` with multiple source links.
- **Strict Structured LLM Extraction:** Classifies each cluster into one of four editorial sections (or `irrelevant`) using strict Pydantic / JSON Schema validation:
  1. **Fundraising** (`company`, `round`, `amount`, `investors`, `summary`)
  2. **Talent / Leadership Moves** (`person`, `previous_role`, `new_role`, `summary`)
  3. **Startups Hiring** (`company`, `stage`, `notable_roles`, `apply_or_source_url`)
  4. **Company Spotlight** (`company`, `what_they_do`, `why_it_matters`)
- **Anti-Hallucination & Fact Grounding:** Enforces exact `source_urls` membership from ingested cluster articles and deterministically checks extracted entities, numbers, and monetary amounts against source text—flagging unverified items with `needs_review: true`.
- **Filtering, Ranking & Digest Output:** Drops off-topic items, scores stories by recency and multi-source signal quality, and compiles `edition.md` (newsletter Markdown) and `edition.json` (CMS/frontend JSON).
- **Minimal Publishing API:** Local FastAPI service exposing `POST /editions/generate` and `GET /editions/latest` backed by SQLite/JSON storage.

---

## Tech Stack

- **Language:** Python 3.11+ (tested on Python 3.14)
- **Web & API:** `fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`
- **Ingestion & Parsing:** `httpx`, `feedparser`, `beautifulsoup4`
- **Storage:** SQLite (`sqlite3`) + JSON / Markdown artifact output
- **Testing:** `pytest` with saved HTML/RSS fixtures and mocked HTTP/LLM responses (no API keys required to run tests)

---

## Phased Build Roadmap

| Phase | Scope | Status |
| --- | --- | --- |
| **Phase 0: Docs & Blueprint** | `README.md`, `PROJECT_CONTEXT.md`, `ARCHITECTURE.md` | Done |
| **Phase 1: Scaffolding, Schemas & Ingestion** | `pyproject.toml`, `.env.example`, `.gitignore`, `config.py`, `schemas.py`, `ingestion/` (`base`, `cleaner`, `rss`, `html`), RSS/HTML fixtures, `test_ingestion.py` | **Done (6/6 tests passing)** |
| **Phase 2: URL Normalization & Deduplication** | `dedup/url_norm.py`, `dedup/clusterer.py`, `test_dedup.py` | **Done (6/6 tests passing)** |
| **Phase 3: LLM Extraction, Grounding & Ranking** | `extraction/` (`llm_client`, `prompts`, `extractor`), `grounding/` (`verifier`, `ranker`), `test_extraction_grounding.py` | **Done (8/8 tests passing)** |
| **Phase 4: Digest, API, CLI & Examples** | `digest/` (`builder`, `store`), `pipeline.py`, `api.py`, `cli.py`, `examples/edition.{md,json}`, `test_digest_builder.py`, `test_api.py` | Next |

---

## Project Layout

```text
.
├── README.md
├── PROJECT_CONTEXT.md
├── ARCHITECTURE.md
├── .env.example
├── .gitignore
├── pyproject.toml
├── examples/                       # (Phase 4) Committed edition.md & edition.json
├── src/
│   └── news_digest/
│       ├── __init__.py
│       ├── config.py               # Settings, SourceConfig, DEFAULT_SOURCES
│       ├── schemas.py              # Pydantic v2 contracts across all stages
│       ├── ingestion/              # (Phase 1) base, cleaner, rss, html
│       ├── dedup/                  # (Phase 2) url_norm, clusterer
│       ├── extraction/             # (Phase 3) llm_client, prompts, extractor
│       ├── grounding/              # (Phase 3) verifier, ranker
│       ├── digest/                 # (Phase 4) builder, store
│       ├── pipeline.py             # (Phase 4) End-to-end orchestrator
│       ├── api.py                  # (Phase 4) FastAPI publishing endpoints
│       └── cli.py                  # (Phase 4) CLI runner
└── tests/
    ├── fixtures/                   # Saved RSS, Atom, HTML, and LLM JSON fixtures
    ├── test_ingestion.py           # Phase 1 offline ingestion & cleaner tests
    ├── test_dedup.py               # Phase 2 offline URL norm & clustering tests
    └── test_extraction_grounding.py # Phase 3 offline extraction, grounding & ranking tests
```

---

## Setup & Usage

```bash
# 1. Create virtual environment & install dependencies
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"

# 2. Configure environment variables (optional for offline tests)
copy .env.example .env

# 3. Run offline test suite (no API keys or network required)
pytest -v

# 4. Run the FastAPI publishing server (available after Phase 4)
uvicorn news_digest.api:app --reload
```

---

## Scope Guardrails

- **In Scope:** Clean prompt & schema design, reliable HTML/RSS parsing, graceful handling of missing fields, deterministic deduplication & fact grounding, accurate source attribution, and fixture-backed tests.
- **Out of Scope:** User auth / multi-tenancy, React/Next.js frontend, external vector database clusters, distributed message queues, and heavy multi-agent orchestration frameworks.

<div align="center">
  <sub><i>Crafted by <a href="https://www.linkedin.com/in/sanjay-shan">Sanjay Shan</a></i></sub>
</div>