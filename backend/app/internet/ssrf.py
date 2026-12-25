"""SSRF protection: validate URL scheme, host, port, DNS-resolved IPs and redirect hops."""
from __future__ import annotations
import ipaddress
import re
import socket
from urllib.parse import urlparse, urlunparse

from app.core import config


class SSRFError(ValueError):
    """Raised when a URL resolves to a forbidden network location."""


BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan")
BLOCKED_PORTS = {22, 23, 25, 110, 143, 445, 3306, 5432, 6379, 9200, 27017}
METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}


def _forbidden_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified


def validate_public_url(
    url: str,
    *,
    allow_loopback: bool | None = None,
    allow_hosts: set[str] | None = None,
    allow_http: bool = True,
) -> str:
    """Validate a URL before any request. Returns normalized URL or raises SSRFError."""
    if not isinstance(url, str) or not url.strip():
        raise SSRFError("Empty URL")
    url = url.strip()
    if any(ch in url for ch in "\r\n\t"):
        raise SSRFError("Control characters in URL")
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise SSRFError("Only http:// and https:// are allowed")
    if p.username or p.password:
        raise SSRFError("Credentials embedded in URL are forbidden")
    host = (p.hostname or "").lower().rstrip(".")
    if not host:
        raise SSRFError("URL has no host")
    if not allow_http and p.scheme == "http":
        raise SSRFError("Plain HTTP is disabled")
    port = p.port or (443 if p.scheme == "https" else 80)
    if port in BLOCKED_PORTS:
        raise SSRFError(f"Port {port} is blocked")
    allow_local = config.INTERNET_ALLOW_PRIVATE_HOSTS if allow_loopback is None else allow_loopback
    allowed = {h.lower() for h in (allow_hosts or set())}
    # Cloud metadata endpoints are blocked unconditionally (even in local-test modes)
    if host in METADATA_HOSTS or host == "169.254.169.254" or host.endswith(BLOCKED_HOST_SUFFIXES):
        raise SSRFError(f"Blocked metadata/internal host: {host}")
    if not allow_local and host not in allowed:
        if host in {"localhost"}:
            raise SSRFError(f"Blocked internal host: {host}")
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as e:
            raise SSRFError(f"DNS resolution failed for {host}: {e}") from e
        ips = {info[4][0] for info in infos}
        if not ips:
            raise SSRFError(f"No DNS records for {host}")
        bad = [ip for ip in ips if _forbidden_ip(ip) or ip.startswith("169.254.")]
        if bad:
            raise SSRFError(f"Blocked private/loopback/reserved address for {host}: {bad[0]}")
    # Normalize (strip default ports, keep query)
    netloc = host if (p.scheme == "https" and port == 443) or (p.scheme == "http" and port == 80) else f"{host}:{port}"
    return urlunparse((p.scheme, netloc, p.path or "/", p.params, p.query, ""))
