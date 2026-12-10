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

| Module | Status | Responsibility | Key Types / Entrypoints |
| --- | --- | --- | --- |
| `news_digest/config.py` | Implemented | Environment-driven configuration (`.env`), LLM provider settings, token pricing, source configs, thresholds | `Settings`, `SourceConfig`, `HTMLSelectorConfig`, `DEFAULT_SOURCES`, `get_settings` |
| `news_digest/schemas.py` | Implemented | Canonical Pydantic v2 contracts shared across all pipeline stages | `ArticleRecord`, `StoryCluster`, `SectionType`, `FundraisingItem`, `TalentMoveItem`, `StartupHiringItem`, `CompanySpotlightItem`, `IrrelevantItem`, `ExtractionResponse`, `VerifiedItem`, `TokenUsage`, `RunStats`, `EditionSections`, `Edition` |
| `news_digest/ingestion/base.py` | Implemented | Abstract connector contract, shared `httpx` fetch helper, and fault-isolated concurrent runner | `SourceConnector`, `IngestionResult`, `fetch_text()`, `build_connector()`, `ingest_sources()` |
| `news_digest/ingestion/rss.py` | Implemented | Parses RSS/Atom feeds via `httpx` + `feedparser`; optionally enriches short entries from article HTML | `RSSConnector` |
| `news_digest/ingestion/html.py` | Implemented | Scrapes HTML index/blog/hiring pages via CSS selectors and optionally fetches full article bodies | `HTMLConnector` |
| `news_digest/ingestion/cleaner.py` | Implemented | Strips boilerplate DOM nodes (`script`, `style`, `nav`, `header`, `footer`, `aside`, ads/cookie/newsletter) and parses dates to UTC | `extract_clean_text()`, `normalize_whitespace()`, `parse_datetime()` |
| `news_digest/dedup/url_norm.py` | Implemented | Canonicalizes URLs by stripping tracking params (`utm_*`, `fbclid`, `gclid`, `dclid`, `msclkid`, `mc_*`, `ref`, `source`, etc.), `www.`, default ports, fragments, and trailing slashes | `normalize_url()` |
| `news_digest/dedup/clusterer.py` | Implemented | Collapses exact canonical URL duplicates and clusters related coverage via title/lead similarity, currency normalization (`$42M` ↔ `42m`), entity/amount overlap, and 14-day window guard | `DedupResult`, `StoryClusterer`, `cluster_articles()`, `compute_story_similarity()` |
| `news_digest/extraction/llm_client.py` | Implemented | Provider-agnostic async LLM client (OpenAI-compatible & Gemini REST via `httpx`) + deterministic `MockLLMClient` and USD cost calculation | `LLMClient`, `OpenAICompatClient`, `GeminiClient`, `MockLLMClient`, `build_llm_client()`, `compute_cost_usd()` |
| `news_digest/extraction/prompts.py` | Implemented | Structured extraction system/user prompts and schema repair prompts for the 4 editorial sections + `irrelevant` | `SYSTEM_PROMPT`, `build_extraction_messages()`, `build_repair_prompt()` |
| `news_digest/extraction/extractor.py` | Implemented | Bounded-concurrency extraction per `StoryCluster`, strips code fences, validates strict `ExtractionResponse` with 1 repair retry, aggregates `TokenUsage` | `ClusterExtractor`, `ClusterExtractionOutcome`, `BatchExtractionResult` |
| `news_digest/grounding/verifier.py` | Implemented | Anti-hallucination verifier: enforces exact cluster `source_urls` & `apply_or_source_url`, checks entities, contiguous funding round phrases, and normalized currency claims (`$42M` ↔ `$42 million`), flags `needs_review` | `verify_item()` |
| `news_digest/grounding/ranker.py` | Implemented | Drops `irrelevant` or incomplete items and ranks remaining items by recency decay, cluster size, LLM relevance, and grounding score (with `needs_review` penalty) | `RankingResult`, `is_publishable()`, `compute_rank_score()`, `filter_and_rank()` |
| `news_digest/digest/builder.py` | Implemented | Compiles ranked sections into newsletter Markdown (`edition.md`) and CMS JSON (`edition.json`) | `assemble_edition()`, `build_edition_markdown()`, `build_edition_json()`, `dumps_edition_json()` |
| `news_digest/digest/store.py` | Implemented | SQLite persistence for draft editions + run stats, plus disk export of `edition.md` / `edition.json` | `EditionStore` |
| `news_digest/pipeline.py` | Implemented | Coordinates ingestion → dedup → extraction → grounding/ranking → digest build → persistence | `NewsDigestPipeline.run()` |
| `news_digest/api.py` | Implemented | Minimal FastAPI service exposing `POST /editions/generate`, `GET /editions/latest`, `GET /editions/latest/markdown`, `GET /health` | `create_app()`, `app`, `GenerateEditionRequest` |
| `news_digest/cli.py` | Implemented | Local CLI runner for end-to-end generation (`--mock`, `--fixtures-dir`) and producing `examples/` artifacts | `main()`, `parse_args()` |

---

## 3. Data Flow & Contracts

```text
[Raw HTTP / RSS / HTML]
        |
        v  (ingestion/rss.py, html.py, cleaner.py)
  ArticleRecord
   - title: str
   - url: str (original)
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
  ExtractionResponse
   - relevance_score: float (0.0 - 1.0)
   - item: ExtractedItemUnion (discriminated by `section`:
     fundraising | talent_moves | startups_hiring | company_spotlight | irrelevant)
        |
        v  (grounding/verifier.py + ranker.py)
  VerifiedItem
   - cluster_id: str
   - section: SectionType
   - data: FundraisingItem | TalentMoveItem | StartupHiringItem | CompanySpotlightItem
   - source_count: int
   - llm_relevance: float
   - grounding_score: float (0.0 - 1.0)
   - needs_review: bool
   - verification_notes: list[str]
   - rank_score: float
        |
        v  (digest/builder.py + store.py)
  Edition
   - edition_id, generated_at, status, run_stats
   - sections: EditionSections (4 editorial lists)
   - markdown_text: str
   - persisted in SQLite (editions.db)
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

## 5. SQLite Persistence Schema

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

`GET /editions/latest` queries `ORDER BY created_at DESC, rowid DESC LIMIT 1` and returns the parsed `payload_json` (`edition.json`).
