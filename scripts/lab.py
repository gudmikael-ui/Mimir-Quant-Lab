"""Run the synthetic Mimir research lab on loopback, or smoke-test it and exit."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps/web/out"
FIXTURE = ROOT / "tests/fixtures/optimization_staging_synthetic.csv"


def request(port, route, token=None, payload=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    with build_opener(ProxyHandler({})).open(
        Request(f"http://127.0.0.1:{port}{route}", headers=headers, data=data), timeout=10
    ) as response:
        return response.read()


def smoke(port, token, feed, *, owner_gate=False):
    if not request(port, "/", token if owner_gate else None).lstrip().lower().startswith(b"<!doctype html>"):
        raise RuntimeError("Static UI did not return HTML")
    try:
        request(port, "/market-data/datasets")
    except HTTPError as exc:
        if exc.code != 401:
            raise
    else:
        raise RuntimeError("Private dataset endpoint accepted an unauthenticated request")
    datasets = json.loads(request(port, "/market-data/datasets", token))
    if len(datasets) != 1 or datasets[0]["id"] != feed["id"]:
        raise RuntimeError("Synthetic dataset missing")
    presets = json.loads(request(port, "/research/presets", token))
    benchmark = next(s for s in presets["strategies"] if s["name"] == "long-5-bar-benchmark")
    spec = {
        "dataset_id": feed["id"], "snapshot_sha256": feed["dataset_sha256"],
        "start": feed["start"], "end": feed["end"], "profile": "fictional-micro-usd",
        "initial_balance": "1000", "strategy": benchmark,
    }
    first = json.loads(request(port, "/research/run", token, spec))
    again = json.loads(request(port, "/research/run", token, spec))
    if not first["data"]["synthetic"] or first != again or not first["trades"]:
        raise RuntimeError("Synthetic replay did not return deterministic trade results")
    print("PASS: static UI, API authentication, fixture import, deterministic XAUUSD replay.")
    print(f"Synthetic only: {len(first['trades'])} trade records; result {first['result_sha256']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Smoke-test and stop without showing a token.")
    parser.add_argument("--port", type=int, help="Loopback port (default: 8787, or ephemeral for --check).")
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be from 1 to 65535")
    if not (WEB / "index.html").is_file():
        parser.error("Static UI missing. Build it with: npm --prefix apps/web run export")
    port = args.port or 8787
    if args.check and args.port is None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

    token = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="mimir-demo-") as path:
        stage = Path(path)
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ}
        env.update({
            "HOME": str(stage), "VIBE_TRADE_CONFIG_DIR": str(stage / "config"),
            "MIMIR_MARKET_DATA_DIR": str(stage / "market-data"),
            "VIBE_TRADE_FRONTEND_DIR": str(WEB), "MIMIR_API_TOKEN": token,
            "MIMIR_ALLOWED_ORIGINS": "", "PYTHON_DOTENV_DISABLED": "1",
        })
        feed = json.loads(subprocess.check_output([
            sys.executable, "-m", "vibe_trade", "market-data", "import", str(FIXTURE),
            "--source", "Fixture", "--venue", "Synthetic Mimir demo",
            "--source-ref", "offline-demo", "--precision", "3", "--synthetic",
        ], cwd=ROOT, env=env))
        with (stage / "server.log").open("w+") as log:
            server = subprocess.Popen([
                sys.executable, "-m", "uvicorn", "services.api.main:app",
                "--host", "127.0.0.1", "--port", str(port),
            ], cwd=ROOT, env=env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 20
                while True:
                    if server.poll() is not None or time.monotonic() >= deadline:
                        log.seek(0)
                        raise RuntimeError(f"Demo did not start on port {port}:\n{log.read()}")
                    try:
                        if json.loads(request(port, "/health")) == {"status": "ok"}:
                            break
                    except (URLError, TimeoutError, json.JSONDecodeError):
                        pass
                    time.sleep(0.2)
                smoke(port, token, feed)
                if not args.check:
                    print(f"\nOpen http://127.0.0.1:{port} on this computer.")
                    print(f"Choose Unlock API and enter the temporary token: {token}")
                    print("Synthetic data only. Ctrl+C closes the lab and deletes the demo state.", flush=True)
                    if server.wait() != 0:
                        log.seek(0)
                        raise RuntimeError(f"Demo server stopped unexpectedly:\n{log.read()}")
            except KeyboardInterrupt:
                pass
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait()


if __name__ == "__main__":
    main()
