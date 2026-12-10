"""Phase 4 unit/integration tests for the FastAPI publishing API."""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from news_digest.api import create_app
from news_digest.cli import _build_fixture_transport
from news_digest.config import Settings
from news_digest.digest import EditionStore

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_api_lifecycle_generate_and_get_latest(tmp_path: Path) -> None:
    sources, transport = _build_fixture_transport(FIXTURES_DIR)
    settings = Settings(
        llm_provider="mock",
        database_path=str(tmp_path / "api.db"),
        output_dir=str(tmp_path / "api_out"),
    )
    store = EditionStore(settings.database_path)
    http_client = httpx.AsyncClient(transport=transport)

    app = create_app(
        settings=settings,
        store=store,
        sources=sources,
        http_client=http_client,
    )

    with TestClient(app) as client:
        # 1. Health check
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        # 2. Latest endpoints return 404 before any edition exists
        assert client.get("/editions/latest").status_code == 404
        assert client.get("/editions/latest/markdown").status_code == 404

        # 3. Generate a new edition via POST /editions/generate (default body)
        gen_resp = client.post("/editions/generate")
        assert gen_resp.status_code == 200
        generated = gen_resp.json()
        assert generated["status"] == "draft"
        assert generated["run_stats"]["items_fetched"] == 7
        assert generated["run_stats"]["duplicates_merged"] == 1
        assert generated["run_stats"]["items_published"] >= 4
        assert len(generated["sections"]["fundraising"]) == 1

        # 4. Retrieve latest edition JSON
        latest_resp = client.get("/editions/latest")
        assert latest_resp.status_code == 200
        latest = latest_resp.json()
        assert latest["edition_id"] == generated["edition_id"]
        assert latest["sections"]["fundraising"][0]["data"]["company"] == "Veloce AI"

        # 5. Retrieve latest edition Markdown
        md_resp = client.get("/editions/latest/markdown")
        assert md_resp.status_code == 200
        assert "text/markdown" in md_resp.headers["content-type"]
        assert "# Tech & Startup News Digest" in md_resp.text
        assert "Veloce AI" in md_resp.text
        assert "Maya Lin" in md_resp.text
        assert "Kestrel Robotics" in md_resp.text

    assert (tmp_path / "api_out" / "edition.md").exists()
    assert (tmp_path / "api_out" / "edition.json").exists()
