# System Architecture (`ARCHITECTURE.md`)

> Detailed breakdown of system layers, services, module structure, and data contracts for `news_digest`.

---

## 1. Layered Architecture

The system is organized into **5 clean layers** with strict unidirectional dependencies (`api/cli` → `pipeline` → domain stages → `schemas`/`config`):

```text
+-------------------------------------------------------------------+
|                        Interface Layer                            |
|   FastAPI Publishing API (api.py)  |  CLI Runner (cli.py)         |
+-------------------------------------------------------------------+
                                 |
                                 v
+-------------------------------------------------------------------+
|                     Orchestration Layer                           |
|   NewsDigestPipeline (pipeline.py) + RunStats Telemetry           |
+-------------------------------------------------------------------+
          |              |               |               |
          v              v               v               v
+--------------+ +--------------+ +-------------+ +-----------------+
|  Ingestion   | |    Dedup     | | Extraction  | |   Grounding &   |
|  ingestion/  | |    dedup/    | | extraction/ | |   Ranking       |
|  - rss.py    | |  - url_norm  | | - llm_client| |   grounding/    |
|  - html.py   | |  - clusterer | | - prompts   | |   - verifier.py |
|  - cleaner   | |              | | - extractor | |   - ranker.py   |
+--------------+ +--------------+ +-------------+ +-----------------+
                                                         |
                                                         v
+-------------------------------------------------------------------+
|                    Output & Persistence Layer                     |
|   Digest Builder (digest/builder.py) -> edition.md / edition.json |
|   Edition Store  (digest/store.py)   -> SQLite (editions.db)      |
+-------------------------------------------------------------------+
```

---

## 2. Module Structure & Responsibilities

| Module | Responsibility | Key Types / Entrypoints |
| --- | --- | --- |
| `news_digest/config.py` | Environment-driven configuration (`.env`), LLM provider settings, token pricing, source configs, thresholds | `Settings`, `SourceConfig` |
| `news_digest/schemas.py` | Canonical Pydantic v2 contracts shared across all pipeline stages | `ArticleRecord`, `StoryCluster`, `FundraisingItem`, `TalentMoveItem`, `StartupHiringItem`, `CompanySpotlightItem`, `ExtractedItem`, `Edition`, `RunStats` |
| `news_digest/ingestion/base.py` | Abstract connector contract & shared `httpx` fetch/retry helper | `SourceConnector` |
| `news_digest/ingestion/rss.py` | Parses RSS/Atom feeds with `feedparser`; optionally fetches full article HTML when feed summary is truncated | `RSSConnector` |
| `news_digest/ingestion/html.py` | Scrapes HTML index/blog/hiring pages via CSS selectors and fetches linked article content | `HTMLConnector` |
| `news_digest/ingestion/cleaner.py` | Strips non-editorial DOM nodes (`script`, `style`, `nav`, `footer`, `aside`, ads) and normalizes text | `extract_clean_text()` |
| `news_digest/dedup/url_norm.py` | Canonicalizes URLs by removing tracking params (`utm_*`, `fbclid`, `gclid`, `ref`), fragments, trailing slashes | `normalize_url()` |
| `news_digest/dedup/clusterer.py` | Merges identical canonical URLs and clusters related coverage using title/lead similarity + entity/number overlap | `StoryClusterer`, `cluster_articles()` |
| `news_digest/extraction/llm_client.py` | Provider-agnostic async LLM client (Gemini / OpenAI-compatible HTTP via `httpx`) + deterministic `MockLLMClient` | `LLMClient`, `OpenAICompatClient`, `GeminiClient`, `MockLLMClient` |
| `news_digest/extraction/prompts.py` | Structured extraction system/user prompts and JSON Schema definitions for the 4 editorial sections | `build_extraction_messages()` |
| `news_digest/extraction/extractor.py` | Invokes LLM per `StoryCluster`, validates strict Pydantic output (with repair retry), aggregates `TokenUsage` | `ClusterExtractor` |
| `news_digest/grounding/verifier.py` | Anti-hallucination verification: enforces exact cluster `source_urls`, checks entity & normalized number presence in `clean_text`, flags `needs_review` | `verify_item()` |
| `news_digest/grounding/ranker.py` | Drops `irrelevant` or malformed items and ranks remaining items by recency, cluster size, LLM relevance, and grounding score | `filter_and_rank()` |
| `news_digest/digest/builder.py` | Compiles ranked sections into newsletter Markdown (`edition.md`) and CMS JSON (`edition.json`) | `build_edition_markdown()`, `build_edition_json()` |
| `news_digest/digest/store.py` | SQLite persistence for draft editions + run stats, plus optional disk export of `edition.md` / `edition.json` | `EditionStore` |
| `news_digest/pipeline.py` | Coordinates ingestion → dedup → extraction → grounding/ranking → digest build → persistence | `NewsDigestPipeline.run()` |
| `news_digest/api.py` | Minimal FastAPI service exposing `POST /editions/generate`, `GET /editions/latest`, `GET /editions/latest/markdown`, `GET /health` | `app` |
| `news_digest/cli.py` | Local CLI runner for end-to-end generation and producing `examples/` artifacts | `main()` |

---

## 3. Data Flow & Contracts

```text
[Raw HTTP / RSS / HTML]
        |
        v  (ingestion/rss.py, html.py, cleaner.py)
  ArticleRecord
   - title: str
   - url: HttpUrl (original)
   - canonical_url: str
   - published_at: datetime | None
   - source_name: str
   - clean_text: str
        |
        v  (dedup/url_norm.py, clusterer.py)
  StoryCluster
   - cluster_id: str
   - canonical_title: str
   - articles: list[ArticleRecord]
   - source_urls: list[str]
   - latest_published_at: datetime | None
        |
        v  (extraction/extractor.py + llm_client.py)
  ExtractedItem (Discriminated Union by `section`)
   - fundraising | talent_moves | startups_hiring | company_spotlight | irrelevant
   - section-specific fields + source_urls + relevance_score
        |
        v  (grounding/verifier.py)
  VerifiedItem
   - enforced source_urls (subset of cluster.source_urls)
   - grounding_score: float (0.0 - 1.0)
   - needs_review: bool
   - verification_notes: list[str]
        |
        v  (grounding/ranker.py)
  Ranked Sections + RunStats
        |
        v  (digest/builder.py + store.py)
  Edition
   - edition.json (CMS payload)
   - edition.md   (Markdown newsletter)
   - stored in SQLite (editions.db)
```

---

## 4. Reliability & Anti-Hallucination Design

1. **Connector Fault Isolation:** Each `SourceConnector` runs with bounded timeouts and isolated exception handling so one failing feed does not abort the pipeline; partial ingestion stats are logged in `RunStats`.
2. **Strict Schema Boundary:** LLM responses are parsed through Pydantic v2 models (`model_validate_json`). Malformed JSON triggers a single schema-guided repair retry; unrecoverable failures are safely skipped and logged rather than crashing the batch.
3. **Zero-Fabrication URL Guard:** Extracted `source_urls` (and `apply_or_source_url`) are intersected against the cluster's ingested URLs. Any URL not present in the cluster is discarded and flagged.
4. **Deterministic Fact Grounding:**
   - **Entities:** Company names, person names, and investors are checked (case-insensitive, punctuation-normalized) against the concatenated cluster text.
   - **Numeric/Currency Claims:** Values like `$50M`, `$1.2B`, `50 million`, and round labels (`Series A`, `Seed`) are normalized and cross-checked against source text.
   - **Review Flagging:** Any unverified claim sets `needs_review = True` and records a human-readable reason in `verification_notes` rather than silently publishing ungrounded facts.

---

## 5. SQLite Persistence Schema (Planned)

```sql
CREATE TABLE IF NOT EXISTS editions (
    edition_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    stats_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    markdown_text TEXT NOT NULL
);
```

`GET /editions/latest` queries `ORDER BY created_at DESC LIMIT 1` and returns the parsed `payload_json` (`edition.json`).
