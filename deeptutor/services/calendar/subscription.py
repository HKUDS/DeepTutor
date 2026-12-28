"""SSRF-guarded HTTP fetcher for subscribed iCalendar (.ics / webcal://) feeds."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

from deeptutor.services import net_policy

from .ics_import import MAX_ICS_BYTES

MAX_REDIRECTS = 5
FETCH_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


@dataclass(frozen=True)
class FetchedFeed:
    """Result of fetching an external iCalendar subscription URL."""

    not_modified: bool
    content: str
    etag: str | None = None
    last_modified: str | None = None


def normalize_subscription_url(url: str) -> str:
    """Normalise ``webcal://`` / ``webcals://`` URLs to ``https://``."""
    cleaned = url.strip()
    lower = cleaned.lower()
    if lower.startswith("webcal://"):
        return "https://" + cleaned[len("webcal://") :]
    if lower.startswith("webcals://"):
        return "https://" + cleaned[len("webcals://") :]
    return cleaned


def validate_subscription_url(url: str) -> str:
    """Validate scheme, syntax and DNS resolution of a subscription URL.

    Honours :mod:`deeptutor.services.net_policy` so loopback, link-local,
    cloud-metadata and unassigned addresses are always refused, while private
    networks respect ``ssrf_protection_enabled`` and declared Fake-IP ranges.

    Raises:
        ValueError: If the URL is malformed or resolves to a disallowed host.
    """
    normalised = normalize_subscription_url(url)
    try:
        parsed = urlparse(normalised)
    except Exception as exc:
        raise ValueError("Invalid calendar subscription URL.") from exc

    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http, https, and webcal URLs are supported.")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid port in calendar subscription URL.") from exc

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Calendar subscription URL is missing a hostname.")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Calendar subscription URL must not contain credentials or fragments.")

    try:
        infos = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Cannot resolve calendar host: {hostname}.") from exc

    policy = net_policy.current_policy()
    resolved = False
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        resolved = True
        norm = net_policy.normalize_addr(addr)
        hard_blocked = (
            net_policy.is_always_refused(addr)
            or norm.is_loopback
            or norm.is_link_local
            or norm.is_multicast
            or norm.is_unspecified
        )
        is_private_or_cgnat = (
            norm.is_private
            or norm.is_reserved
            or (isinstance(norm, ipaddress.IPv4Address) and norm in _CGNAT)
        )
        synthetic = net_policy.is_synthetic_answer(addr, host=hostname, policy=policy)
        private_blocked = policy.protection_enabled and is_private_or_cgnat and not synthetic
        if hard_blocked or private_blocked:
            raise ValueError(f"Blocked calendar host {hostname}: resolves to a disallowed address.")

    if not resolved:
        raise ValueError(f"No usable address resolved for calendar host: {hostname}.")
    return normalised


async def fetch_subscription_ics(
    url: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
) -> FetchedFeed:
    """Fetch an external ``.ics`` feed with per-hop SSRF validation and size cap."""
    current = await asyncio.to_thread(validate_subscription_url, url)

    headers: dict[str, str] = {
        "Accept": "text/calendar, text/plain;q=0.9, */*;q=0.1",
        "User-Agent": "DeepTutor-Calendar/1.0",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=FETCH_TIMEOUT) as client:
            for hop in range(MAX_REDIRECTS + 1):
                req_headers = (
                    headers
                    if hop == 0
                    else {
                        k: v
                        for k, v in headers.items()
                        if k not in ("If-None-Match", "If-Modified-Since")
                    }
                )
                async with client.stream("GET", current, headers=req_headers) as response:
                    if response.status_code == 304 and hop == 0:
                        return FetchedFeed(
                            not_modified=True,
                            content="",
                            etag=response.headers.get("etag") or etag,
                            last_modified=response.headers.get("last-modified") or last_modified,
                        )
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise ValueError("Calendar feed returned an empty redirect.")
                        if hop >= MAX_REDIRECTS:
                            raise ValueError("Too many redirects while fetching calendar feed.")
                        target = urljoin(current, location)
                        current = await asyncio.to_thread(validate_subscription_url, target)
                        continue
                    if response.status_code >= 400:
                        raise ValueError(f"Calendar feed returned HTTP {response.status_code}.")

                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > MAX_ICS_BYTES:
                            raise ValueError("Calendar feed exceeds the 5 MB limit.")
                        chunks.append(chunk)

                    raw = b"".join(chunks)
                    next_etag = response.headers.get("etag")
                    next_modified = response.headers.get("last-modified")
                    break
            else:
                raise ValueError("Too many redirects while fetching calendar feed.")
    except httpx.TimeoutException as exc:
        raise ValueError("Timed out while fetching the calendar feed.") from exc
    except httpx.RequestError as exc:
        raise ValueError("Could not connect to the calendar feed host.") from exc

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return FetchedFeed(
        not_modified=False,
        content=text,
        etag=next_etag,
        last_modified=next_modified,
    )
