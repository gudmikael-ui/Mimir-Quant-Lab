"""Credential-free HTTPS retrieval for untrusted research URLs."""

from contextlib import closing, contextmanager
from http.client import HTTPSConnection
from ipaddress import ip_address, ip_network
import socket
import ssl
from threading import BoundedSemaphore, Timer
from time import monotonic
from urllib.parse import urljoin, urlsplit
from urllib.request import getproxies

from core.agents.request_budget import request_budget

MAX_REDIRECTS = 3
HTML_LIMIT = 512 * 1024
REDIRECTS = {301, 302, 303, 307, 308}
TLS = ssl.create_default_context()
# Transition ranges can reach IPv4 addresses with different routing rules.
BLOCKED_IPV6_NETWORKS = tuple(map(ip_network, ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")))
_download_slots = BoundedSemaphore(4)


class ResearchFetchError(ValueError):
    pass


def _destination(url: str) -> tuple[str, str]:
    if not url or len(url) > 4096 or "\\" in url or any(ord(char) < 33 or ord(char) == 127 for char in url):
        raise ResearchFetchError("Invalid research URL.")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.port not in {None, 443}
                or parsed.username is not None or "%" in parsed.hostname):
            raise ResearchFetchError("Research requires public HTTPS on port 443 without credentials.")
        host = parsed.hostname.encode("idna").decode("ascii")
        path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
        path.encode("ascii")
        return host, path
    except (UnicodeError, ValueError) as exc:
        raise ResearchFetchError("Invalid or unsupported research URL.") from exc


def _public_addresses(host: str) -> list[str]:
    if host.rstrip(".").lower() in {"localhost", "local"} or host.rstrip(".").lower().endswith(
        (".local", ".localhost", ".internal", ".home.arpa")
    ):
        raise ResearchFetchError("Local research destinations are blocked.")
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(record[4][0] for record in records))
    for address in addresses:
        ip = ip_address(address)
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or getattr(ip, "ipv4_mapped", None) is not None
                or any(ip in network for network in BLOCKED_IPV6_NETWORKS)):
            raise ResearchFetchError("Research destination resolves to a non-public address.")
    if not addresses:
        raise ResearchFetchError("Research destination has no public address.")
    return addresses


class PinnedHTTPSConnection(HTTPSConnection):
    def __init__(self, host: str, address: str, deadline: float):
        super().__init__(host, port=443, timeout=_remaining(deadline), context=TLS)
        self.address = address
        self.deadline = deadline
        self.timer: Timer | None = None

    def connect(self):
        # Dial only the validated numeric address. Verify TLS against the URL host.
        raw = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = TLS.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise
        sock = self.sock

        def interrupt():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        self.timer = Timer(max(0, self.deadline - monotonic()), interrupt)
        self.timer.daemon = True
        self.timer.start()

    def finish(self):
        # http.client may close its connection after headers while the response
        # still owns the receive stream. Cancel the watchdog only after reading.
        if self.timer:
            self.timer.cancel()
        self.close()


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ResearchFetchError("Research fetch time budget exceeded.")
    return min(remaining, 5)


@contextmanager
def _connection(host, address, deadline):
    connection = PinnedHTTPSConnection(host, address, deadline)
    try:
        yield connection
    finally:
        connection.finish()


def download_research(url: str, *, max_bytes: int, media_types: set[str]) -> bytes:
    proxies = getproxies()
    if proxies.get("https") or proxies.get("all"):
        raise ResearchFetchError("Direct research fetching is unavailable with an HTTPS proxy configured.")
    if not _download_slots.acquire(blocking=False):
        raise ResearchFetchError("Research download slots are busy.")
    try:
        return _download(url, max_bytes, media_types)
    finally:
        _download_slots.release()


def _download(url: str, max_bytes: int, media_types: set[str]) -> bytes:
    budget = request_budget.get()
    deadline = monotonic() + min(12, budget.remaining() if budget else 12)
    for hop in range(MAX_REDIRECTS + 1):
        _remaining(deadline)
        host, path = _destination(url)
        if budget:
            budget.reserve_network_attempt()
        addresses = _public_addresses(host)
        # Prefer IPv4 when both families exist for environments without IPv6.
        address = min(addresses, key=lambda ip: ":" in ip)
        with _connection(host, address, deadline) as connection:
            connection.request("GET", path, headers={
                "Accept": ", ".join(sorted(media_types)), "Accept-Encoding": "identity",
                "User-Agent": "Mimir-Quant-Lab-Research/1",
            })
            with closing(connection.getresponse()) as response:
                if response.status in REDIRECTS:
                    location = response.getheader("Location")
                    if not location or hop == MAX_REDIRECTS:
                        raise ResearchFetchError("Research redirect limit reached.")
                    if any(ord(char) < 33 or ord(char) == 127 for char in location):
                        raise ResearchFetchError("Invalid research redirect.")
                    url = urljoin(url, location)
                    continue
                if response.status != 200:
                    raise ResearchFetchError("Research server did not return a successful response.")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise ResearchFetchError("Compressed research responses are not accepted.")
                media = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                if media not in media_types:
                    raise ResearchFetchError("Research response type is not allowed.")
                size = response.getheader("Content-Length")
                if size is not None and (not size.isascii() or not size.isdecimal() or len(size) > 12 or int(size) > max_bytes):
                    raise ResearchFetchError("Research response exceeds the byte limit.")
                body = bytearray()
                while True:
                    _remaining(deadline)
                    chunk = response.read1(min(16_384, max_bytes + 1 - len(body)))
                    if not chunk:
                        _remaining(deadline)
                        return bytes(body)
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ResearchFetchError("Research response exceeds the byte limit.")
    raise ResearchFetchError("Research redirect limit reached.")
