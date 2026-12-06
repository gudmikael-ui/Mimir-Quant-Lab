"""Synthetic research-only entry point behind owner-authenticated HTTPS."""

from __future__ import annotations

import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
READ = frozenset({"/", "/health", "/api/session", "/api/status", "/skills",
                  "/market-data/datasets", "/research/presets", "/favicon.ico"})
BARS = re.compile(r"/market-data/datasets/[a-f0-9]{24}/bars")


class ResearchOnly:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        if ((method in {"GET", "HEAD"} and
             (path in READ or path.startswith("/_next/static/") or BARS.fullmatch(path)))
                or (method, path) == ("POST", "/research/run")):
            await self.app(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b"Not available in synthetic staging."})


def main():
    import uvicorn

    token = os.environ.get("MIMIR_API_TOKEN", "")
    if len(token) < 32 or not token.isascii() or not token.isprintable() or any(c.isspace() for c in token):
        raise SystemExit("Set MIMIR_API_TOKEN to a random secret of at least 32 characters.")
    web = ROOT / "apps/web/out"
    if not (web / "index.html").is_file():
        raise SystemExit("Static web build not found.")
    with TemporaryDirectory(prefix="mimir-staging-") as path:
        stage = Path(path)
        os.environ.update(PYTHON_DOTENV_DISABLED="1", VIBE_TRADE_CONFIG_DIR=str(stage / "config"),
                          MIMIR_MARKET_DATA_DIR=str(stage / "data"), VIBE_TRADE_FRONTEND_DIR=str(web))
        from core.data.quote_store import QuoteStore

        QuoteStore(stage / "data").import_csv(
            ROOT / "tests/fixtures/optimization_staging_synthetic.csv", instrument="XAUUSD",
            source="Fixture", venue="Synthetic Mimir demo", source_ref="offline-demo", precision=3, synthetic=True,
        )
        from services.api.main import app

        uvicorn.run(ResearchOnly(app), host=os.environ.get("MIMIR_BIND", "127.0.0.1"),
                    port=int(os.environ.get("PORT", "8080")), proxy_headers=False)


if __name__ == "__main__":
    main()
