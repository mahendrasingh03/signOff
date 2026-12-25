"""Fetch public web pages without letting a URL reach internal systems (SSRF).

The host is resolved once, every address is checked, and the connection goes to that checked
address. Checking a name and then letting the client resolve it again would leave a gap for
DNS rebinding.
"""

import ipaddress
import socket
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx2

MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 4
USER_AGENT = "SignoffAI/1.0 (research agent)"


class FetchError(Exception):
    pass


@dataclass
class Page:
    url: str
    content_type: str
    body: bytes


def _public_address(host: str, port: int) -> str:
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError) as error:
        raise FetchError(f"Could not find the host {host}") from error
    for address in found:
        ip = ipaddress.ip_address(address)
        mapped = getattr(ip, "ipv4_mapped", None)
        # is_global is False for private, loopback, link-local and reserved ranges.
        if not (mapped or ip).is_global or ip.is_multicast:
            raise FetchError("That address is not on the public internet")
    return sorted(found, key=lambda a: ":" in a)[0]  # prefer IPv4


def fetch(url: str, timeout: float = 20.0) -> Page:
    deadline = time.monotonic() + timeout
    with httpx2.Client(trust_env=False, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            host = parts.hostname
            default_port = {"http": 80, "https": 443}.get(parts.scheme)
            if not host or default_port is None:
                raise FetchError("Only http and https addresses can be read")
            if parts.username or parts.port not in (None, default_port):
                raise FetchError("Credentials and custom ports are not allowed in addresses")
            address = _public_address(host, default_port)
            netloc = f"[{address}]" if ":" in address else address
            pinned = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchError("The page took too long to answer")
            try:
                with client.stream(
                    "GET",
                    pinned,
                    headers={"Host": host, "User-Agent": USER_AGENT},
                    # Keeps certificate checks on the real name, not the pinned address.
                    extensions={"sni_hostname": host},
                    timeout=remaining,
                ) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers["location"])
                        continue
                    if response.status_code != 200:
                        raise FetchError(f"The page answered HTTP {response.status_code}")
                    body = bytearray()
                    for block in response.iter_bytes():
                        body += block
                        if len(body) > MAX_BYTES:
                            raise FetchError("The page is too large to read")
                        if time.monotonic() > deadline:
                            raise FetchError("The page took too long to answer")
                    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    return Page(url, kind, bytes(body))
            except httpx2.HTTPError as error:
                raise FetchError(f"Could not read the page ({type(error).__name__})") from error
    raise FetchError("The page redirected too many times")
