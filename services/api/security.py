"""Single-owner API perimeter and bounded request admission."""

from __future__ import annotations

import asyncio
from collections import deque
from secrets import compare_digest
from time import monotonic
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from core.agents.request_budget import RequestBudget, request_budget
from services.api.store import artifact_owner

PUBLIC_GET = frozenset({"/", "/health", "/api/status", "/favicon.ico", "/file.svg", "/globe.svg",
                        "/next.svg", "/vercel.svg", "/window.svg"})
LARGE_UPLOADS = frozenset({"/sync-dataset", "/upload"})
RESEARCH_ROUTES = frozenset({"/debate", "/chat", "/plan", "/interview", "/generate-pattern",
                             "/generate-strategy", "/fix-script", "/fetch-data", "/execution/run", "/research/run"})
COMPUTE_ROUTES = frozenset({"/optimization/start", "/optimization/step", "/optimization/holdout",
                            "/monte-carlo/start", "/monte-carlo/step", "/governance/evaluate"})
MAX_BODY = 512 * 1024
MAX_UPLOAD = 8 * 1024 * 1024
MAX_IN_FLIGHT = 4
PRIVATE_RESPONSE_HEADERS = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]


def parse_origins(raw: str) -> tuple[str, ...]:
    origins = []
    for value in filter(None, (item.strip() for item in raw.split(","))):
        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
                or parsed.path or parsed.query or parsed.fragment or "*" in value
                or any(char.isspace() for char in value)):
            raise ValueError("MIMIR_ALLOWED_ORIGINS must contain exact HTTP(S) origins.")
        _ = parsed.port  # Reject malformed ports.
        origins.append(value)
    return tuple(dict.fromkeys(origins))


class WindowLimit:
    def __init__(self, hits: int, seconds: int = 60):
        self.hits = hits
        self.seconds = seconds
        self.events: deque[float] = deque()

    def admit(self, now: float) -> bool:
        while self.events and self.events[0] <= now - self.seconds:
            self.events.popleft()
        if len(self.events) >= self.hits:
            return False
        self.events.append(now)
        return True


class ApiPerimeter:
    def __init__(self, app, *, token: str, origins: tuple[str, ...]):
        self.app = app
        self.token = token.encode() if len(token) >= 32 and token.isascii() and token.isprintable() and not any(
            char.isspace() for char in token
        ) else b""
        self.origins = frozenset(origins)
        self.invalid_auth = WindowLimit(20)
        self.api_rate = WindowLimit(120)
        self.research_rate = WindowLimit(12)
        self.compute_rate = WindowLimit(45)
        self.in_flight = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path, method = scope["path"], scope["method"]
        headers = Headers(scope=scope)
        public = method in {"GET", "HEAD"} and (path in PUBLIC_GET or path.startswith("/_next/static/"))
        if public:
            await self.app(scope, receive, send)
            return

        async def reject(status, detail, extra=None):
            response = JSONResponse({"detail": detail}, status_code=status,
                                    headers={"Cache-Control": "no-store", **(extra or {})})
            await response(scope, receive, send)

        origin = headers.get("origin")
        same_origin = f"{scope['scheme']}://{headers.get('host', '')}"
        if origin is not None and origin != same_origin and origin not in self.origins:
            await reject(403, "This browser origin is not allowed.")
            return
        if not self.token:
            await reject(503, "The private API is not configured. Set MIMIR_API_TOKEN on the server and restart.")
            return
        authorization = headers.get("authorization", "")
        scheme, _, supplied = authorization.partition(" ")
        if scheme.lower() != "bearer" or not compare_digest(supplied.encode(), self.token):
            if not self.invalid_auth.admit(monotonic()):
                await reject(429, "Too many failed authentication attempts.", {"Retry-After": "60"})
            else:
                await reject(401, "Unlock the private API with your access token.", {"WWW-Authenticate": "Bearer"})
            return

        now = monotonic()
        compute = path in COMPUTE_ROUTES
        heavy = path in RESEARCH_ROUTES or compute
        if (not self.api_rate.admit(now)
                or (path in RESEARCH_ROUTES and not self.research_rate.admit(now))
                or (compute and not self.compute_rate.admit(now))
                or self.in_flight >= MAX_IN_FLIGHT):
            await reject(429, "API budget exceeded. Wait before retrying.", {"Retry-After": "60"})
            return

        limit = MAX_UPLOAD if path in LARGE_UPLOADS else MAX_BODY
        lengths = headers.getlist("content-length")
        if lengths:
            value = lengths[0]
            if len(lengths) != 1 or not value.isascii() or not value.isdecimal() or len(value) > 20:
                await reject(400, "Invalid Content-Length.")
                return
            if int(value) > limit:
                await reject(413, "Request body exceeds the endpoint limit.")
                return
        if headers.get("content-encoding", "identity").lower() != "identity":
            await reject(415, "Compressed request bodies are not supported.")
            return

        self.in_flight += 1
        owner_token = artifact_owner.set("single-owner")
        budget = RequestBudget(120 if heavy else 20)
        budget_token = request_budget.set(budget)
        response_started = False
        try:
            # Read bounded bodies before parsers run, including chunked requests.
            async def read_body():
                payload = bytearray()
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return None
                    chunk = message.get("body", b"")
                    if len(payload) + len(chunk) > limit:
                        await reject(413, "Request body exceeds the endpoint limit.")
                        return None
                    payload.extend(chunk)
                    if not message.get("more_body"):
                        return payload

            body = await asyncio.wait_for(read_body(), timeout=10)
            if body is None:
                return

            async def buffered_receive():
                nonlocal body
                if body is None:
                    return await receive()
                payload = bytes(body)
                body = None
                return {"type": "http.request", "body": payload, "more_body": False}

            async def guarded_send(message):
                nonlocal response_started
                if message["type"] == "http.response.start":
                    response_started = True
                    headers = [(key, value) for key, value in message.get("headers", []) if key != b"cache-control"]
                    message = {**message, "headers": headers + PRIVATE_RESPONSE_HEADERS + [(b"cache-control", b"no-store")]}
                await send(message)

            await asyncio.wait_for(self.app(scope, buffered_receive, guarded_send), timeout=budget.remaining())
        except (TimeoutError, asyncio.TimeoutError):
            if response_started:
                raise
            await reject(504, "Request exceeded its execution budget.")
        finally:
            self.in_flight -= 1
            artifact_owner.reset(owner_token)
            request_budget.reset(budget_token)


def reject_legacy_script(message: str):
    from fastapi import HTTPException

    raise HTTPException(status_code=403, detail={"error": "legacy_python_disabled", "message": message})
