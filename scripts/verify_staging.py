"""Smoke-test an already running synthetic staging instance."""

import argparse
import json
import os
from urllib.error import HTTPError

from lab import request, smoke


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    port = parser.parse_args().port
    token = os.environ["MIMIR_API_TOKEN"]
    feeds = json.loads(request(port, "/market-data/datasets", token))
    if len(feeds) != 1 or feeds[0]["synthetic"] is not True:
        raise RuntimeError("Expected exactly one synthetic feed.")
    smoke(port, token, feeds[0])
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
