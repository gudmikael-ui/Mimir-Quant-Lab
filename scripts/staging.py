"""Synthetic research-only entry point behind owner-authenticated HTTPS."""

from __future__ import annotations

import base64
import hmac
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
READ = frozenset({"/", "/health", "/api/session", "/api/status", "/skills",
                  "/market-data/datasets", "/research/presets", "/favicon.ico"})
BARS = re.compile(r"/market-data/datasets/[a-f0-9]{24}/bars")


class OwnerGate:
    """Authenticate every route except the non-sensitive platform health check."""

    def __init__(self, app, token):
        self.app = app
        self.basic = b"Basic " + base64.b64encode(b"owner:" + token.encode("ascii"))
        self.bearer = b"Bearer " + token.encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] == "/health" and scope["method"] in {"GET", "HEAD"}:
            await self.app(scope, receive, send)
            return
        auth = [value for name, value in scope["headers"] if name == b"authorization"]
        if len(auth) != 1 or not (hmac.compare_digest(auth[0], self.basic)
                                 or hmac.compare_digest(auth[0], self.bearer)):
            await send({"type": "http.response.start", "status": 401, "headers": [
                (b"www-authenticate", b'Basic realm="Mimir synthetic lab", charset="UTF-8"'),
                (b"cache-control", b"private, no-store"),
            ]})
            await send({"type": "http.response.body", "body": b"Owner access only."})
            return

        async def private_send(event):
            if event["type"] == "http.response.start":
                headers = [(key, value) for key, value in event.get("headers", [])
                           if key.lower() != b"cache-control"]
                event = {**event, "headers": [*headers, (b"cache-control", b"private, no-store")]}
            await send(event)

        await self.app(scope, receive, private_send)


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
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise SystemExit("Set MIMIR_API_TOKEN to a random URL-safe secret of 32–128 characters.")
    gated = os.environ.get("MIMIR_OWNER_GATE") == "1"
    if os.environ.get("RENDER"):
        origin = os.environ.get("RENDER_EXTERNAL_URL", "")
        if not gated or not re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com", origin):
            raise SystemExit("Render staging requires the owner gate and exact Render HTTPS origin.")
        os.environ["MIMIR_ALLOWED_ORIGINS"] = origin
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

        stage_app = ResearchOnly(app)
        uvicorn.run(OwnerGate(stage_app, token) if gated else stage_app, host=os.environ.get("MIMIR_BIND", "127.0.0.1"),
                    port=int(os.environ.get("PORT", "8080")), proxy_headers=False)


if __name__ == "__main__":
    main()
