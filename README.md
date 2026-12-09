# Automated Tech & Startup News Digest Pipeline

An automated news-gathering, deduplication, LLM structured extraction, fact-grounding, and digest-publishing pipeline built in Python for the **AI Engineer Intern — 3-Day Trial Task**.

> **Status:** Initial documentation & architecture blueprint established; building phase-by-phase (Day 1 → Day 2 → Day 3).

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
| **Phase 0: Docs & Blueprint** | `README.md`, `PROJECT_CONTEXT.md`, `ARCHITECTURE.md` | In Progress |
| **Phase 1 (Day 1): Ingestion & Dedup** | `pyproject.toml`, `.env.example`, schemas, RSS/HTML connectors, HTML cleaner, URL normalizer, story clusterer, Phase 1 tests | Planned |
| **Phase 2 (Day 2): Extraction & Grounding** | Provider-agnostic LLM client + mock client, strict Pydantic extraction, anti-hallucination verifier, filter & ranker, Phase 2 tests | Planned |
| **Phase 3 (Day 3): Digest, API & Polish** | `edition.md` & `edition.json` builder, SQLite store, FastAPI endpoints (`POST /editions/generate`, `GET /editions/latest`), CLI, `examples/`, Phase 3 tests | Planned |

---

## Planned Project Layout

```text
.
├── README.md
├── PROJECT_CONTEXT.md
├── ARCHITECTURE.md
├── .env.example
├── pyproject.toml
├── examples/
│   ├── edition.md
│   └── edition.json
├── src/
│   └── news_digest/
│       ├── config.py
│       ├── schemas.py
│       ├── pipeline.py
│       ├── api.py
│       ├── cli.py
│       ├── ingestion/
│       ├── dedup/
│       ├── extraction/
│       ├── grounding/
│       └── digest/
└── tests/
    ├── fixtures/
    └── test_*.py
```

---

## Setup & Usage *(Once Phases 1–3 Are Built)*

```bash
# 1. Create virtual environment & install dependencies
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"

# 2. Configure environment variables
copy .env.example .env
# Add your LLM API key (or run with mock mode for offline demos)

# 3. Run offline test suite (no API key required)
pytest

# 4. Run the FastAPI publishing server
uvicorn news_digest.api:app --reload
```

---

## Scope Guardrails

- **In Scope:** Clean prompt & schema design, reliable HTML/RSS parsing, graceful handling of missing fields, deterministic deduplication & fact grounding, accurate source attribution, and fixture-backed tests.
- **Out of Scope:** User auth / multi-tenancy, React/Next.js frontend, external vector database clusters, distributed message queues, and heavy multi-agent orchestration frameworks.
