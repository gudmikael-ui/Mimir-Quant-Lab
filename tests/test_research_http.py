from contextlib import contextmanager
from io import BytesIO
import socket

import pytest

from core.agents import research_http as http
from core.agents.swarm_tools import fetch_pdf


@pytest.mark.parametrize("url", [
    "http://research.example/",
    "https://research.example:8443/",
    "https://name:password@research.example/",
    "https://research.example/\r\n",
    "https://research.example\\unexpected",
])
def test_research_accepts_clean_public_https_urls_only(url):
    with pytest.raises(http.ResearchFetchError):
        http._destination(url)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "169.254.1.2", "100.64.0.1",
                                     "::1", "::ffff:192.168.0.1", "ff02::1", "64:ff9b::c000:201"])
def test_research_rejects_even_mixed_public_and_nonpublic_dns_answers(monkeypatch, address):
    def dns(*args, **kwargs):
        return [(socket.AF_INET, 1, 6, "", ("1.1.1.1", 443)),
                (socket.AF_INET6 if ":" in address else socket.AF_INET, 1, 6, "", (address, 443))]
    monkeypatch.setattr(http.socket, "getaddrinfo", dns)
    with pytest.raises(http.ResearchFetchError, match="non-public"):
        http._public_addresses("research.example")


class Response(BytesIO):
    def __init__(self, status=200, headers=None, data=b""):
        super().__init__(data)
        self.status = status
        self.headers = headers or {"Content-Type": "text/html"}

    def getheader(self, name, fallback=None):
        return self.headers.get(name, fallback)


def fake_transport(monkeypatch, responses):
    monkeypatch.setattr(http, "getproxies", dict)
    requests = []

    @contextmanager
    def connect(host, address, deadline):
        class Connection:
            def request(self, method, path, headers):
                requests.append((host, address, path))
                assert method == "GET"
                assert "Authorization" not in headers
                assert headers["Accept-Encoding"] == "identity"

            def getresponse(self):
                return responses.pop(0)

        yield Connection()

    monkeypatch.setattr(http, "_connection", connect)
    return requests


def test_every_redirect_is_resolved_and_public_connection_is_pinned(monkeypatch):
    def dns(host):
        if host == "rejected.example":
            raise http.ResearchFetchError("non-public")
        return ["1.1.1.1"] if host == "research.example" else ["8.8.8.8"]

    monkeypatch.setattr(http, "_public_addresses", dns)
    requests = fake_transport(monkeypatch, [
        Response(302, {"Location": "https://other.example/final"}),
        Response(data=b"valid"),
    ])
    assert http.download_research("https://research.example/", max_bytes=8, media_types={"text/html"}) == b"valid"
    assert requests == [("research.example", "1.1.1.1", "/"), ("other.example", "8.8.8.8", "/final")]
    requests = fake_transport(monkeypatch, [Response(302, {"Location": "https://rejected.example/"})])
    with pytest.raises(http.ResearchFetchError, match="non-public"):
        http.download_research("https://research.example/", max_bytes=8, media_types={"text/html"})
    assert len(requests) == 1


@pytest.mark.parametrize("headers,data", [
    ({"Content-Type": "text/html", "Content-Length": "9"}, b"test"),
    ({"Content-Type": "text/html"}, b"123456789"),
    ({"Content-Type": "text/html", "Content-Encoding": "gzip"}, b"test"),
    ({"Content-Type": "application/pdf"}, b"test"),
])
def test_response_limits_apply_before_extraction(monkeypatch, headers, data):
    monkeypatch.setattr(http, "_public_addresses", lambda _: ["1.1.1.1"])
    fake_transport(monkeypatch, [Response(headers=headers, data=data)])
    with pytest.raises(http.ResearchFetchError):
        http.download_research("https://research.example/", max_bytes=8, media_types={"text/html"})


def test_pdf_disabled_without_opening_network(monkeypatch):
    def prohibited(*args):
        pytest.fail("PDF tool started a network request")
    monkeypatch.setattr(socket, "getaddrinfo", prohibited)
    assert "PDF extraction is disabled" in fetch_pdf("https://documents.example/report.pdf")


def test_research_does_not_bypass_configured_egress_proxy(monkeypatch):
    monkeypatch.setattr(http, "getproxies", lambda: {"https": "http://proxy.example:8080"})
    def prohibited(*args):
        pytest.fail("Direct socket should not start in a proxied deployment")
    monkeypatch.setattr(http, "_public_addresses", prohibited)
    with pytest.raises(http.ResearchFetchError, match="proxy"):
        http.download_research("https://research.example/", max_bytes=8, media_types={"text/html"})
