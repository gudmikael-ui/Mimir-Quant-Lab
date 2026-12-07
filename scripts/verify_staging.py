"""Smoke-test an already running synthetic staging instance."""

import argparse
import base64
import json
import os
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from lab import request, smoke


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-gate", action="store_true")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    port = args.port
    token = os.environ["MIMIR_API_TOKEN"]
    feeds = json.loads(request(port, "/market-data/datasets", token))
    if len(feeds) != 1 or feeds[0]["synthetic"] is not True:
        raise RuntimeError("Expected exactly one synthetic feed.")
    if args.owner_gate:
        origin = "https://mimir-test.onrender.com"
        base = f"http://127.0.0.1:{port}"
        client = build_opener(ProxyHandler({}))
        for path in ("/", "/_next/static/test.js", "/api/status", "/market-data/datasets"):
            for credentials in ({}, {"Authorization": "Basic aW52YWxpZA=="}):
                try:
                    client.open(Request(base + path, headers=credentials), timeout=5)
                except HTTPError as error:
                    assert error.code == 401
                    assert error.headers["WWW-Authenticate"].startswith("Basic ")
                else:
                    raise RuntimeError(f"Owner gate allowed anonymous access at {path}")
        basic = base64.b64encode(f"owner:{token}".encode()).decode()
        with client.open(Request(base + "/", headers={"Authorization": f"Basic {basic}"}), timeout=5) as result:
            assert result.read().lstrip().lower().startswith(b"<!doctype html>")
            assert result.headers["Cache-Control"] == "private, no-store"
        headers = {"Authorization": f"Bearer {token}", "Origin": origin}
        with client.open(Request(base + "/api/session", headers=headers), timeout=5) as result:
            assert json.load(result) == {"status": "unlocked"}
        headers["Origin"] = "https://wrong.example"
        try:
            client.open(Request(base + "/api/session", headers=headers), timeout=5)
        except HTTPError as error:
            assert error.code == 403
        else:
            raise RuntimeError("An unexpected browser origin was accepted")
        assert json.loads(request(port, "/health")) == {"status": "ok"}
        print("PASS: owner gate, cache protection and Render HTTPS origin.")
    smoke(port, token, feeds[0], owner_gate=args.owner_gate)
    for route in ("/chat", "/fetch-data", "/upload"):
        try:
            request(port, route, token, {})
        except HTTPError as error:
            if error.code != 404:
                raise
        else:
            raise RuntimeError(f"{route} should be unavailable in staging")
    print("PASS: hosted-mode allowlist keeps external services and data uploads unavailable.")


if __name__ == "__main__":
    main()
