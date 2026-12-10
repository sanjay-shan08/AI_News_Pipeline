"""Minimal FastAPI publishing API for generating and serving digest editions."""

from __future__ import annotations

import httpx
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from news_digest.config import Settings, SourceConfig, get_settings
from news_digest.digest.store import EditionStore
from news_digest.extraction.llm_client import LLMClient
from news_digest.pipeline import NewsDigestPipeline
from news_digest.schemas import Edition


class GenerateEditionRequest(BaseModel):
    """Optional request parameters when triggering digest generation."""

    use_mock: bool = False
    max_items_per_section: int | None = None
    export_files: bool = True


def create_app(
    *,
    settings: Settings | None = None,
    store: EditionStore | None = None,
    sources: list[SourceConfig] | None = None,
    llm_client: LLMClient | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    """Create and configure the FastAPI publishing application."""
    cfg = settings or get_settings()
    edition_store = store or EditionStore(cfg.database_path)

    fastapi_app = FastAPI(
        title="Automated Tech & Startup News Digest API",
        version="0.1.0",
        description="Generates and serves grounded tech/startup digest editions.",
    )
    fastapi_app.state.settings = cfg
    fastapi_app.state.store = edition_store
    fastapi_app.state.sources = sources
    fastapi_app.state.llm_client = llm_client
    fastapi_app.state.http_client = http_client

    @fastapi_app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @fastapi_app.post("/editions/generate", response_model=Edition)
    async def generate_edition(
        request: Request,
        body: GenerateEditionRequest = Body(default_factory=GenerateEditionRequest),
    ) -> Edition:
        state = request.app.state
        active_settings: Settings = state.settings
        pipeline = NewsDigestPipeline(
            settings=active_settings,
            sources=state.sources,
            llm_client=state.llm_client,
            http_client=state.http_client,
            store=state.store,
        )
        export_dir = active_settings.output_dir if body.export_files else None
        try:
            return await pipeline.run(
                use_mock_llm=body.use_mock,
                max_items_per_section=body.max_items_per_section,
                save=True,
                export_dir=export_dir,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @fastapi_app.get("/editions/latest", response_model=Edition)
    async def get_latest_edition(request: Request) -> Edition:
        latest = request.app.state.store.get_latest()
        if latest is None:
            raise HTTPException(status_code=404, detail="No draft editions generated yet.")
        return latest

    @fastapi_app.get("/editions/latest/markdown", response_class=PlainTextResponse)
    async def get_latest_edition_markdown(request: Request) -> PlainTextResponse:
        latest = request.app.state.store.get_latest()
        if latest is None:
            raise HTTPException(status_code=404, detail="No draft editions generated yet.")
        return PlainTextResponse(latest.markdown_text, media_type="text/markdown; charset=utf-8")

    return fastapi_app


app = create_app()
