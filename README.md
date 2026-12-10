# Automated Tech & Startup News Digest Pipeline

> An end-to-end automated news-gathering, deduplication, LLM structured extraction, deterministic fact-grounding, and publishing pipeline built in Python (`FastAPI` + `Pydantic v2`).


---

## Architecture & Pipeline Flow

```mermaid
flowchart LR
    S["3+ Web Sources<br/>(2 RSS/Atom + 1 HTML)"] --> I["1. Ingestion & Cleaner<br/>(rss.py, html.py, cleaner.py)"]
    I --> D["2. URL Norm & Dedup<br/>(url_norm.py, clusterer.py)"]
    D --> E["3. LLM Extraction<br/>(Strict Pydantic JSON)"]
    E --> G["4. Fact Grounding & Rank<br/>(verifier.py, ranker.py)"]
    G --> O["5. Digest Builder<br/>(edition.md + edition.json)"]
    O --> DB[("SQLite Store<br/>editions.db")]
    DB --> API["FastAPI Publishing API<br/>POST /editions/generate<br/>GET /editions/latest"]
```

---

## Key Capabilities

- **Modular Multi-Source Ingestion (`ingestion/`):**
  - Asynchronous `RSSConnector` (RSS 2.0 & Atom via `feedparser` + optional full-article HTML enrichment) and `HTMLConnector` (CSS-selector scraping via `BeautifulSoup4`) with per-source fault isolation.
  - `extract_clean_text()` strips `<script>`, `<style>`, `<nav>`, `<header>`, `<footer>`, `<aside>`, cookie banners, newsletter widgets, and ad blocks, and normalizes timestamps to UTC.
- **URL Canonicalization & Story Clustering (`dedup/`):**
  - `normalize_url()` lowercases scheme/host, strips `www.`, removes default ports, fragments, and tracking query parameters (`utm_*`, `fbclid`, `gclid`, `mc_*`, `ref`, `source`, etc.), and sorts remaining query parameters.
  - `StoryClusterer` collapses exact canonical URL duplicates and clusters cross-outlet coverage of the same event into a single `StoryCluster` with multiple `source_urls`.
- **Strict Structured LLM Extraction (`extraction/`):**
  - Provider-agnostic `LLMClient` supporting **OpenAI-compatible**, **Google Gemini**, and a deterministic offline **`MockLLMClient`**.
  - Extracts strict Pydantic v2 discriminated schemas for **4 editorial sections** (plus `irrelevant` filtering), with markdown code-fence stripping, a single schema-guided repair retry, and token/USD cost tracking.
    1. **Fundraising:** `company`, `round`, `amount`, `investors`, `summary`
    2. **Talent / Leadership Moves:** `person`, `previous_role`, `new_role`, `summary`
    3. **Startups Hiring:** `company`, `stage`, `notable_roles`, `apply_or_source_url`
    4. **Company Spotlight:** `company`, `what_they_do`, `why_it_matters`
- **Deterministic Anti-Hallucination & Ranking (`grounding/`):**
  - `verify_item()` intersects extracted `source_urls` (and `apply_or_source_url`) against the cluster's actual ingested URLs, checks entity presence (`company`, `person`, `investors`), enforces contiguous funding round phrase checks (`Series B` vs `Series C`), and normalizes monetary claims (`$42M` ↔ `$42 million` ↔ `$42,000,000`) against source text.
  - Any unverified claim or fabricated URL sets `needs_review = True` with specific `verification_notes` and lowers `grounding_score`.
  - `filter_and_rank()` drops `irrelevant` or incomplete records and ranks surviving stories by recency decay, multi-source cluster size, LLM relevance, and grounding confidence.
- **Digest Outputs & Publishing API (`digest/`, `api.py`, `cli.py`):**
  - Compiles `edition.md` (clean newsletter Markdown) and `edition.json` (CMS-ready JSON + `RunStats`), persists drafts in SQLite, and serves them via FastAPI.

---

## Quickstart

### 1. Setup & Install

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (PowerShell/CMD)
# source .venv/bin/activate     # macOS/Linux

pip install -e ".[dev]"
copy .env.example .env          # Optional for offline/mock runs
```

### 2. Run the Offline Test Suite (No API Keys Required)

```bash
pytest -v
```

All **24 tests** use saved RSS/Atom/HTML/LLM fixtures and `httpx.MockTransport`, running completely offline.

### 3. Run an End-to-End Demo via CLI

**Offline fixture demo (reproducible, zero network/API keys):**

```bash
python -m news_digest.cli --mock --fixtures-dir tests/fixtures --output-dir output
```

**Live sources demo (set `LLM_PROVIDER=openai` or `gemini` + your key in `.env`):**

```bash
news-digest --output-dir output
```

### 4. Run the FastAPI Publishing Server

```bash
uvicorn news_digest.api:app --reload
```

Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs`.

| Method & Path | Description |
| --- | --- |
| `GET /health` | Service health check (`{"status": "ok"}`) |
| `POST /editions/generate` | Runs the pipeline, stores draft edition in SQLite, exports `edition.{md,json}` (accepts optional `{"use_mock": true, "max_items_per_section": 5, "export_files": true}`) |
| `GET /editions/latest` | Returns the latest persisted `edition.json` payload |
| `GET /editions/latest/markdown` | Returns the latest `edition.md` as `text/markdown` |

Example PowerShell / curl calls:

```bash
curl -X POST http://127.0.0.1:8000/editions/generate -H "Content-Type: application/json" -d "{\"use_mock\": true}"
curl http://127.0.0.1:8000/editions/latest
curl http://127.0.0.1:8000/editions/latest/markdown
```

---

## Sample Outputs

Pre-generated sample outputs from the fixture pipeline are committed under `examples/`:

- [examples/edition.md](examples/edition.md) — Formatted newsletter edition with clickable source links and run telemetry.
- [examples/edition.json](examples/edition.json) — Structured CMS-ready JSON payload (`edition_id`, `run_stats`, ranked `sections`, and `markdown_text`).

---

## Design Deep Dive: Deduplication, Grounding & Ranking

### Story Deduplication (`dedup/clusterer.py`)
1. **Exact URL Collapse:** Articles sharing a canonical URL (after stripping `utm_*` and tracking parameters) merge first, retaining the richest `clean_text` and non-null `published_at`.
2. **Event-Level Similarity:** Distinct URLs are compared within a 14-day window using a weighted score:
   - `0.40 × title_similarity` (token Jaccard + `difflib.SequenceMatcher`)
   - `0.35 × body_lead_jaccard` (title + first 500 chars with currency normalization `$42 million` → `42m`)
   - `0.25 × salient_entity_amount_overlap` (capitalized proper nouns + normalized currency tokens, with a guard requiring ≥2 shared salient tokens when title Jaccard is low so different startups raising the same amount stay separate).

### Anti-Hallucination Grounding (`grounding/verifier.py`)
- **Zero-Fabrication URL Guard:** Extracted `source_urls` and `apply_or_source_url` are normalized and intersected with the cluster's ingested URLs; ungrounded URLs are stripped and flagged.
- **Entity & Round Verification:** Company names, person names, and investors are checked against punctuation-normalized source text; funding rounds (`Series B`, `Seed`) require contiguous phrase matches so `"Series C"` cannot falsely pass `"Series B"`.
- **Normalized Currency Matching:** `$42M`, `$42 million`, and `$42,000,000` normalize to `42m` so cross-format reporting passes while invented numbers (e.g., `$99M`) trigger `needs_review = True`.

### Ranking Formula (`grounding/ranker.py`)

$$\text{rank\_score} = 0.40 \cdot e^{-\text{age\_hours}/72} + 0.25 \cdot \min\left(\frac{\text{source\_count}}{3}, 1\right) + 0.25 \cdot \text{llm\_relevance} + 0.10 \cdot \text{grounding\_score} - 0.12 \cdot \mathbb{1}_{\text{needs\_review}}$$

---

## Configuration (`.env.example`)

| Variable | Default | Description |
| --- | --- | --- |
| `LLM_PROVIDER` | `mock` | `mock`, `openai`, or `gemini` |
| `LLM_MODEL` | `gpt-4o-mini` | Model identifier for live extraction |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` | `""` / OpenAI v1 | Credentials & base URL for OpenAI-compatible endpoints |
| `GEMINI_API_KEY` | `""` | Google Gemini API key |
| `LLM_INPUT_COST_PER_1M` / `LLM_OUTPUT_COST_PER_1M` | `0.15` / `0.60` | Rates used for per-run USD cost estimation |
| `DEDUP_SIMILARITY_THRESHOLD` | `0.55` | Composite similarity threshold for story clustering |
| `MAX_ITEMS_PER_SOURCE` / `MAX_ITEMS_PER_SECTION` | `15` / `5` | Ingestion cap per source & digest cap per section |
| `DATABASE_PATH` / `OUTPUT_DIR` | `data/editions.db` / `output` | SQLite DB path and exported digest directory |

---

## Project Structure

```text
.
├── README.md
├── PROJECT_CONTEXT.md
├── ARCHITECTURE.md
├── .env.example
├── .gitignore
├── pyproject.toml
├── examples/
│   ├── edition.md
│   └── edition.json
├── src/
│   └── news_digest/
│       ├── config.py               # Settings, SourceConfig, DEFAULT_SOURCES
│       ├── schemas.py              # Pydantic v2 contracts across all stages
│       ├── pipeline.py             # End-to-end orchestrator + RunStats logging
│       ├── api.py                  # FastAPI publishing service
│       ├── cli.py                  # Local & fixture-demo CLI runner
│       ├── ingestion/              # base.py, cleaner.py, rss.py, html.py
│       ├── dedup/                  # url_norm.py, clusterer.py
│       ├── extraction/             # llm_client.py, prompts.py, extractor.py
│       ├── grounding/              # verifier.py, ranker.py
│       └── digest/                 # builder.py, store.py
└── tests/
    ├── fixtures/                   # Saved RSS, Atom, HTML, and LLM JSON fixtures
    ├── test_ingestion.py
    ├── test_dedup.py
    ├── test_extraction_grounding.py
    ├── test_digest_builder.py
    └── test_api.py
```

---

## Scope Guardrails & Future Improvements

- **Intentionally Out of Scope:** User authentication, complex React/Next.js UI, external vector database clusters, distributed queues, and multi-agent frameworks.
- **Natural Next Improvements:**
  - Persistent SQLite deduplication cache across runs so previously published stories aren't re-surfaced on consecutive days.
  - Optional lightweight embedding cosine similarity fallback for long-form cross-lingual/paraphrased clusters.
  - Scheduled daily cron/worker trigger + webhook notification on newly generated `draft` editions containing `needs_review` items.
  ---
<div align="center">
  <sub><i>Crafted by <a href="https://www.linkedin.com/in/sanjay-shan">Sanjay Shan</a></i></sub>
</div>