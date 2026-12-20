"""Mobile reachability discovery (Tailscale-first, en0 LAN, anti-TUN) and Secure Context checks."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit

from .session_handoff import is_loopback_host

TAILSCALE_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
TUN_FAKE_IP_V4 = ipaddress.ip_network("198.18.0.0/15")
LINK_LOCAL_V4 = ipaddress.ip_network("169.254.0.0/16")


def is_tun_fake_ip(host_or_ip: str) -> bool:
    """Return True when ``host_or_ip`` lies in ``198.18.0.0/15`` (VPN TUN Fake-IP)."""
    cleaned = (host_or_ip or "").strip().strip("[]")
    if ":" in cleaned and cleaned.count(":") == 1:
        cleaned = cleaned.split(":", 1)[0]
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return isinstance(addr, ipaddress.IPv4Address) and addr in TUN_FAKE_IP_V4


def evaluate_secure_context(endpoint: str) -> dict[str, Any]:
    """Assess whether ``endpoint`` gives mobile browsers a Secure Context.

    Mobile browsers disable ``window.crypto.subtle`` and ``navigator.mediaDevices.getUserMedia``
    on plain HTTP LAN origins; only HTTPS (e.g. Tailscale Serve/Funnel ``*.ts.net`` or a
    public TLS tunnel) unlocks hardware-bound WebCrypto keys and microphone streaming.
    """
    raw = (endpoint or "").strip()
    if not raw:
        return {
            "endpoint": "",
            "is_secure_context": False,
            "crypto_subtle_ready": False,
            "microphone_ready": False,
            "tailscale_https": False,
            "transport": "none",
            "warning": "No reachable mobile endpoint configured or discovered.",
        }
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return {
            "endpoint": raw,
            "is_secure_context": False,
            "crypto_subtle_ready": False,
            "microphone_ready": False,
            "tailscale_https": False,
            "transport": "invalid",
            "warning": "Invalid endpoint URL.",
        }

    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").rstrip(".").lower()
    if is_tun_fake_ip(hostname):
        return {
            "endpoint": raw,
            "is_secure_context": False,
            "crypto_subtle_ready": False,
            "microphone_ready": False,
            "tailscale_https": False,
            "transport": "tun_fake_ip",
            "warning": "198.18.0.0/15 is a local VPN TUN Fake-IP address and is unreachable from mobile.",
        }
    if scheme == "https":
        return {
            "endpoint": raw,
            "is_secure_context": True,
            "crypto_subtle_ready": True,
            "microphone_ready": True,
            "tailscale_https": hostname.endswith(".ts.net"),
            "transport": "https",
            "warning": "",
        }
    if is_loopback_host(hostname):
        return {
            "endpoint": raw,
            "is_secure_context": True,
            "crypto_subtle_ready": True,
            "microphone_ready": True,
            "tailscale_https": False,
            "transport": "loopback",
            "warning": "Loopback endpoints only work on this machine, not on a mobile device.",
        }
    return {
        "endpoint": raw,
        "is_secure_context": False,
        "crypto_subtle_ready": False,
        "microphone_ready": False,
        "tailscale_https": False,
        "transport": "http_lan",
        "warning": (
            "Plain HTTP LAN origins are not a browser Secure Context: mobile "
            "crypto.subtle and microphone getUserMedia require HTTPS (Tailscale *.ts.net or tunnel)."
        ),
    }


def _run_probe(cmd: list[str], timeout: float = 1.5) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return proc.stdout if proc.returncode == 0 else ""
    except Exception:  # noqa: BLE001 - best-effort host interface probe
        return ""


def _detect_tailscale_status() -> dict[str, Any]:
    ts_bin = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if not ts_bin or not Path(ts_bin).exists():
        return {"running": False, "dns_name": "", "ipv4": ""}

    raw_status = _run_probe([ts_bin, "status", "--json"], timeout=1.5)
    if raw_status:
        try:
            data = json.loads(raw_status)
            running = str(data.get("BackendState") or "") == "Running"
            self_node = data.get("Self") or {}
            dns_name = str(self_node.get("DNSName") or "").strip().rstrip(".")
            ipv4 = ""
            for ip_item in self_node.get("TailscaleIPs") or []:
                try:
                    addr = ipaddress.ip_address(str(ip_item).strip())
                except ValueError:
                    continue
                if isinstance(addr, ipaddress.IPv4Address) and addr in TAILSCALE_V4:
                    ipv4 = str(addr)
                    break
            if running or ipv4:
                return {"running": running, "dns_name": dns_name, "ipv4": ipv4}
        except (ValueError, TypeError):
            pass

    raw_ip = _run_probe([ts_bin, "ip", "-4"], timeout=1.5)
    for line in raw_ip.splitlines():
        candidate = line.strip()
        try:
            addr = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if isinstance(addr, ipaddress.IPv4Address) and addr in TAILSCALE_V4:
            return {"running": True, "dns_name": "", "ipv4": str(addr)}
    return {"running": False, "dns_name": "", "ipv4": ""}


def _detect_en0_ipv4() -> str:
    if sys.platform != "darwin":
        return ""
    out = _run_probe(["ipconfig", "getifaddr", "en0"], timeout=1.5).strip()
    try:
        addr = ipaddress.ip_address(out)
    except ValueError:
        return ""
    if (
        isinstance(addr, ipaddress.IPv4Address)
        and not addr.is_loopback
        and addr not in LINK_LOCAL_V4
        and addr not in TUN_FAKE_IP_V4
        and addr not in TAILSCALE_V4
    ):
        return str(addr)
    return ""


def _detect_default_route_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])
    except OSError:
        return ""
    finally:
        sock.close()


def _detect_interface_ipv4s() -> tuple[list[str], list[str]]:
    """Return ``(lan_ips, tun_ips)`` discovered from local network interfaces."""
    lan_ips: list[str] = []
    tun_ips: list[str] = []
    seen: set[str] = set()

    def _classify(ip_text: str) -> None:
        if ip_text in seen:
            return
        seen.add(ip_text)
        try:
            addr = ipaddress.ip_address(ip_text)
        except ValueError:
            return
        if not isinstance(addr, ipaddress.IPv4Address):
            return
        if addr.is_loopback or addr in LINK_LOCAL_V4 or addr in TAILSCALE_V4:
            return
        if addr in TUN_FAKE_IP_V4:
            tun_ips.append(str(addr))
            return
        if addr.is_private:
            lan_ips.append(str(addr))

    if sys.platform == "darwin":
        raw = _run_probe(["ifconfig"], timeout=2.0)
        for match in re.finditer(r"^\s+inet\s+(\d+\.\d+\.\d+\.\d+)\b", raw, re.MULTILINE):
            _classify(match.group(1))
    else:
        raw = _run_probe(["ip", "-4", "-o", "addr", "show"], timeout=2.0)
        for match in re.finditer(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/", raw):
            _classify(match.group(1))

    if not lan_ips:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                _classify(str(info[4][0]))
        except OSError:
            pass

    return lan_ips, tun_ips


def _format_origin(scheme: str, host: str, port: int) -> str:
    if (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def discover_mobile_endpoints(
    *,
    frontend_port: int | None = None,
    public_api_base: str = "",
) -> dict[str, Any]:
    """Discover reachable mobile endpoints (Tailscale first, then en0 LAN; stripping 198.18.0.0/15)."""
    from .qr_pairing import QRPairingError, validate_pairing_endpoint

    if frontend_port is None:
        from deeptutor.services.config import load_system_settings

        frontend_port = int(load_system_settings().get("frontend_port") or 3782)

    tailscale = _detect_tailscale_status()
    en0_ip = _detect_en0_ipv4()
    other_lan_ips, iface_tun_ips = _detect_interface_ipv4s()
    default_route_ip = _detect_default_route_ip()

    rejected_tun_ips = set(iface_tun_ips)
    if default_route_ip and is_tun_fake_ip(default_route_ip):
        rejected_tun_ips.add(default_route_ip)
    tun_hijack_detected = bool(rejected_tun_ips)

    candidates: list[dict[str, Any]] = []
    seen_origins: set[str] = set()

    def _add_candidate(origin: str, kind: str, label: str) -> None:
        cleaned = origin.strip().rstrip("/")
        if not cleaned or cleaned in seen_origins:
            return
        try:
            canonical = validate_pairing_endpoint(cleaned, allow_private_overlay=True)
        except QRPairingError:
            return
        if canonical in seen_origins:
            return
        seen_origins.add(canonical)
        candidates.append(
            {
                "origin": canonical,
                "kind": kind,
                "label": label,
                "secure_context": evaluate_secure_context(canonical),
            }
        )

    configured = (public_api_base or "").strip()
    if configured:
        try:
            scheme = urlsplit(configured).scheme.lower()
        except ValueError:
            scheme = ""
        if scheme == "https":
            _add_candidate(configured, "public_https", "Configured public HTTPS")

    if tailscale["running"] and tailscale["dns_name"]:
        _add_candidate(f"https://{tailscale['dns_name']}", "tailscale_https", "Tailscale HTTPS")
    if tailscale["ipv4"]:
        _add_candidate(
            _format_origin("http", tailscale["ipv4"], frontend_port),
            "tailscale_ip",
            "Tailscale IPv4",
        )
    if en0_ip:
        _add_candidate(
            _format_origin("http", en0_ip, frontend_port),
            "lan_en0",
            "Wi-Fi LAN (en0)",
        )
    for lan_ip in other_lan_ips:
        if lan_ip != en0_ip:
            _add_candidate(
                _format_origin("http", lan_ip, frontend_port),
                "lan_other",
                "Private LAN",
            )
    if configured:
        _add_candidate(configured, "public_http", "Configured origin")

    recommended = candidates[0]["origin"] if candidates else ""
    secure_context = candidates[0]["secure_context"] if candidates else evaluate_secure_context("")
    return {
        "recommended_endpoint": recommended,
        "frontend_port": frontend_port,
        "candidates": candidates,
        "tailscale": tailscale,
        "wifi_en0_ip": en0_ip,
        "tun_hijack_detected": tun_hijack_detected,
        "rejected_tun_ips": sorted(rejected_tun_ips),
        "secure_context": secure_context,
    }


__all__ = [
    "LINK_LOCAL_V4",
    "TAILSCALE_V4",
    "TAILSCALE_V6",
    "TUN_FAKE_IP_V4",
    "discover_mobile_endpoints",
    "evaluate_secure_context",
    "is_tun_fake_ip",
]
