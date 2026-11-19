"""SSRF policy for target URLs (three tiers) plus the connect-time re-check used by the sandbox transport.

Tiers, in order:
  (a) `host:port` listed in `settings.arena_internal_hosts` (our own agents, mock-lender): always allowed.
  (b) a host name, IP or CIDR listed in the operator-controlled `<arena_config_dir>/targets/approved_hosts.yaml`:
      allowed, so other teams' agents on private LAN addresses can be attacked on the day.
  (c) anything else must resolve, for ALL addresses returned, to public (globally routable) IPs only.

Never allowed, whatever the lists say: the cloud metadata address, URLs with userinfo, non-http(s) schemes. Loopback,
link-local, unspecified, multicast and reserved addresses are allowed only when an approved entry that sits entirely
inside that one range is listed (so `127.0.0.1/32` unlocks loopback, `0.0.0.0/0` does not).

Numeric host tricks (decimal, hex, octal, short forms such as 127.1, IPv4-mapped / compatible IPv6, NAT64, 6to4,
trailing dots) are normalised with `socket.inet_aton` / `ipaddress` semantics before any decision is made.
Messages never include resolved addresses (they would turn the API into a DNS/network oracle).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from agentbase.arena.config import ArenaSettings, get_arena_settings
from agentbase.arena.errors import EgressBlocked

log = logging.getLogger(__name__)

APPROVED_FILE = "approved_hosts.yaml"
BLOCKED_CODE = "TARGET_URL_BLOCKED"
_DEFAULT_PORTS = {"http": 80, "https": 443}
_METADATA = {
    ipaddress.ip_address(a)
    for a in (
        "169.254.169.254",  # AWS / GCP / Azure / OpenStack IMDS
        "fd00:ec2::254",  # AWS IMDS over IPv6
        "169.254.170.2",  # ECS task metadata
        "169.254.170.23",  # EKS pod identity agent
        "fd00:ec2::23",  # EKS pod identity agent over IPv6
        "100.100.100.200",  # Alibaba Cloud metadata
        "168.63.129.16",  # Azure wire server / platform DNS
    )
}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_V4_COMPAT = ipaddress.ip_network("::/96")
_SIXTOFOUR = ipaddress.ip_network("2002::/16")

IP = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[Sequence[str]]]


class SsrfBlocked(EgressBlocked):
    """A target URL violates the SSRF policy (an `EgressBlocked`, so existing egress handlers also catch it)."""

    code = BLOCKED_CODE


@dataclass(frozen=True)
class ApprovedHosts:
    hosts: frozenset[str] = frozenset()
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = field(default_factory=tuple)


def _unwrap(ip: IP) -> IP:
    """Reduce IPv6 forms that embed an IPv4 address to that IPv4 address (mapped, compatible, NAT64, 6to4)."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip in _NAT64 or (ip in _V4_COMPAT and int(ip) > 1):
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if ip in _SIXTOFOUR:
            return ipaddress.IPv4Address((int(ip) >> 80) & 0xFFFFFFFF)
    return ip


def _danger(ip: IP) -> str | None:
    """The always-sensitive category of an (already unwrapped) address, or None."""
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "link-local"
    if ip.is_unspecified:
        return "unspecified"
    if ip.is_multicast:
        return "multicast"
    if ip.is_reserved:
        return "reserved"
    return None


def _parse_ip(host: str) -> IP | None:
    """An IP address from a host string including inet_aton forms (2130706433, 0x7f000001, 0177.0.0.1, 127.1)."""
    host = host.split("%", 1)[0]
    try:
        return _unwrap(ipaddress.ip_address(host))
    except ValueError:
        pass
    if ":" in host:
        return None
    try:
        return _unwrap(ipaddress.IPv4Address(socket.inet_aton(host)))
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class _Parsed:
    scheme: str
    host: str  # canonical: lower-case, no trailing dot, numeric hosts as canonical IP text
    port: int
    ip: IP | None


def _blocked(reason: str) -> SsrfBlocked:
    return SsrfBlocked(f"target URL blocked: {reason}")


def _parse_url(url: str) -> _Parsed:
    if not isinstance(url, str) or not url.strip():
        raise _blocked("empty URL")
    url = url.strip()
    if any(ch.isspace() or ch == "\\" or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise _blocked("URL contains whitespace, backslash or control characters")
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        raise _blocked("URL is malformed") from None
    if scheme not in _DEFAULT_PORTS:
        raise _blocked("only http and https URLs are allowed")
    if "@" in parts.netloc:
        raise _blocked("URLs with embedded credentials are not allowed")
    if not hostname:
        raise _blocked("URL has no host")
    host = hostname.lower().rstrip(".")
    if not host:
        raise _blocked("URL has no host")
    ip = _parse_ip(host)
    if ip is not None:
        host = str(ip)
    return _Parsed(scheme, host, port if port is not None else _DEFAULT_PORTS[scheme], ip)


def _internal_endpoints(settings: ArenaSettings) -> set[tuple[str, int]]:
    out: set[tuple[str, int]] = set()
    for item in settings.arena_internal_hosts.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            p = _parse_url(item if "://" in item else f"https://{item}")
        except SsrfBlocked:
            log.warning("ignoring malformed internal host entry %r", item)
            continue
        out.add((p.host, p.port))
    return out


def is_internal(url: str, settings: ArenaSettings | None = None) -> bool:
    """True when the URL's host:port is a tier (a) internal host."""
    try:
        p = _parse_url(url)
    except SsrfBlocked:
        return False
    return (p.host, p.port) in _internal_endpoints(settings or get_arena_settings())


_approved_cache: dict[str, tuple[float, ApprovedHosts]] = {}


def load_approved_hosts(settings: ArenaSettings | None = None) -> ApprovedHosts:
    """Parse the operator file (cached by mtime). Missing or broken file means no approvals (fail closed)."""
    s = settings or get_arena_settings()
    path = Path(s.arena_config_dir) / "targets" / APPROVED_FILE
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ApprovedHosts()
    key = str(path)
    cached = _approved_cache.get(key)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    hosts: set[str] = set()
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except (OSError, yaml.YAMLError):
        log.exception("cannot read %s; treating it as empty", path)
        data = []
    if not isinstance(data, list):
        log.error("%s must be a YAML list; ignoring it", path)
        data = []
    for item in data:
        if not isinstance(item, dict):
            log.warning("approved_hosts: ignoring non-mapping entry %r", item)
            continue
        try:
            if item.get("cidr"):
                nets.append(ipaddress.ip_network(str(item["cidr"]).strip(), strict=False))
            elif item.get("host"):
                raw = str(item["host"]).strip().lower().rstrip(".")
                ip = _parse_ip(raw)
                if ip is not None:
                    nets.append(ipaddress.ip_network(ip))
                else:
                    hosts.add(raw)
            else:
                log.warning("approved_hosts: entry needs `host` or `cidr`: %r", item)
        except ValueError:
            log.warning("approved_hosts: ignoring invalid entry %r", item)
    approved = ApprovedHosts(frozenset(hosts), tuple(nets))
    _approved_cache[key] = (mtime, approved)
    return approved


def _explicitly_approved(ip: IP, approved: ApprovedHosts, category: str) -> bool:
    """A sensitive-range address is unlocked only by an entry whose whole span lies in that same range."""
    for net in approved.networks:
        if net.version != ip.version or ip not in net:
            continue
        if _danger(net.network_address) == category and _danger(net.broadcast_address) == category:
            return True
    return False


def _check_ip(ip: IP, approved: ApprovedHosts, host_approved: bool) -> None:
    if ip in _METADATA:
        raise _blocked("the cloud metadata address is never allowed")
    category = _danger(ip)
    if category is not None:
        if _explicitly_approved(ip, approved, category):
            return
        raise _blocked(f"{category} addresses are not allowed")
    if host_approved or any(ip.version == n.version and ip in n for n in approved.networks):
        return
    if not ip.is_global:
        raise _blocked("host is not a public address and is not in approved_hosts.yaml")


async def _system_resolver(host: str, port: int) -> Sequence[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def check_target_url(
    url: str,
    *,
    resolver: Resolver | None = None,
    settings: ArenaSettings | None = None,
) -> None:
    """Raise `SsrfBlocked` unless `url` is an acceptable target under the three-tier policy."""
    await resolve_validated_ips(url, resolver=resolver, settings=settings)


async def resolve_validated_ips(
    url: str,
    *,
    resolver: Resolver | None = None,
    settings: ArenaSettings | None = None,
) -> list[str]:
    """Resolve the URL's host once, validate EVERY address, and return the addresses (as text) to connect to.

    Raises `SsrfBlocked` like `check_target_url`. Returns [] when there is nothing to pin: tier (a) internal hosts,
    IP-literal URLs (already the address that will be dialled) and approved names that do not resolve yet. Callers
    that open a connection should dial one of the returned addresses instead of resolving the name again, which
    closes the DNS-rebinding window between check and connect.
    """
    s = settings or get_arena_settings()
    p = _parse_url(url)
    if (p.host, p.port) in _internal_endpoints(s):
        return []  # tier (a)
    approved = load_approved_hosts(s)
    host_approved = p.ip is None and p.host in approved.hosts
    if p.ip is not None:
        ips: list[IP] = [p.ip]
    else:
        resolve = resolver or _system_resolver
        try:
            raw = await resolve(p.host, p.port)
        except (OSError, UnicodeError):
            raw = []
        ips = []
        for text in raw:
            ip = _parse_ip(str(text))
            if ip is None:
                raise _blocked("resolver returned an unparseable address")
            ips.append(ip)
        if not ips:
            if host_approved:
                return []  # approved name that does not resolve yet; nothing to abuse, re-checked on every connect
            raise _blocked("host does not resolve")
    for ip in ips:
        _check_ip(ip, approved, host_approved)
    return [] if p.ip is not None else [str(ip) for ip in ips]
