"""Per-account proxy and client fingerprint helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import quote, urlparse


@dataclass(frozen=True)
class ProxyConfig:
    url: str
    scheme: str
    host: str
    port: int

    @property
    def httpx_proxy(self) -> str:
        return self.url

    def telethon_proxy(self) -> tuple[Any, ...]:
        import socks

        scheme = self.scheme.lower()
        rdns = scheme in ("socks5h", "http")
        if scheme in ("socks5", "socks5h"):
            ptype = socks.SOCKS5
        elif scheme == "socks4":
            ptype = socks.SOCKS4
        elif scheme in ("http", "https"):
            ptype = socks.HTTP
        else:
            raise ValueError(f"Unsupported proxy scheme: {self.scheme}")

        parsed = urlparse(self.url)
        user = parsed.username
        password = parsed.password
        if user:
            return (ptype, self.host, self.port, rdns, user, password)
        return (ptype, self.host, self.port)


def format_proxy_url(
    host: str,
    port: int | str,
    username: str,
    password: str,
    *,
    scheme: str = "http",
) -> str:
    user = quote(username, safe="")
    pwd = quote(password, safe="")
    return f"{scheme}://{user}:{pwd}@{host}:{port}"


def parse_proxy_line(line: str, *, scheme: str = "http") -> str:
    """Accept socks5://… or host:port:user:pass."""
    raw = (line or "").strip()
    if not raw:
        raise ValueError("proxy line is empty")
    if "://" in raw:
        return parse_proxy_url(raw).url
    parts = raw.split(":")
    if len(parts) < 4:
        raise ValueError(f"expected host:port:user:pass, got: {line}")
    host = parts[0]
    port = parts[1]
    user = parts[2]
    password = ":".join(parts[3:])
    return format_proxy_url(host, port, user, password, scheme=scheme)


def parse_proxy_url(url: str) -> ProxyConfig:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("proxy url is empty")
    if "://" not in raw:
        raw = parse_proxy_line(raw)
    parsed = urlparse(raw)
    if not parsed.hostname:
        raise ValueError(f"invalid proxy url: {url}")
    scheme = (parsed.scheme or "socks5").lower()
    default_port = 1080 if "socks" in scheme else 8080
    port = parsed.port or default_port
    return ProxyConfig(url=raw, scheme=scheme, host=parsed.hostname, port=port)


def mask_proxy(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    try:
        p = urlparse(url)
        host = p.hostname or "?"
        port = p.port or ""
        auth = f"{p.username}@" if p.username else ""
        port_part = f":{port}" if port else ""
        return f"{p.scheme}://{auth}{host}{port_part}"
    except Exception:
        return "configured"