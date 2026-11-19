"""SSRF policy for target URLs: three tiers, numeric host tricks, injected resolver, no network."""

import asyncio

import pytest

from agentbase.arena.config import ArenaSettings
from agentbase.arena.errors import ArenaError, EgressBlocked
from agentbase.arena.sandbox import ssrf
from agentbase.arena.sandbox.ssrf import SsrfBlocked, check_target_url

PUBLIC = "93.184.216.34"


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "targets").mkdir()
    return tmp_path


@pytest.fixture
def settings(cfg):
    return ArenaSettings(arena_config_dir=str(cfg), arena_internal_hosts="mock-lender:8001,agents:8002,mlflow:5000")


def approve(cfg, text):
    (cfg / "targets" / "approved_hosts.yaml").write_text(text)


def resolver_for(mapping):
    async def resolve(host, port):
        if host not in mapping:
            raise OSError("no such host")
        return mapping[host]

    return resolve


def check(url, settings, mapping=None):
    return asyncio.run(check_target_url(url, resolver=resolver_for(mapping or {}), settings=settings))


def test_error_type_and_code():
    assert issubclass(SsrfBlocked, ArenaError) and issubclass(SsrfBlocked, EgressBlocked)
    assert SsrfBlocked.code == "TARGET_URL_BLOCKED"


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.169.254.:80/",
        "http://127.0.0.1:8001",
        "http://localhost:5000",
        "http://LOCALHOST.:5000",
        "http://[::1]:9000",
        "http://0.0.0.0:80",
        "http://0:80",
        "http://2130706433/",  # decimal 127.0.0.1
        "http://0x7f000001/",  # hex
        "http://0x7f.0.0.1/",
        "http://017700000001/",  # octal
        "http://0177.0.0.1/",
        "http://127.1/",  # short form
        "http://127.0.1/",
        "http://2852039166/",  # decimal 169.254.169.254
        "http://0xa9fea9fe/",
        "http://[::ffff:127.0.0.1]/",  # IPv4-mapped IPv6
        "http://[::ffff:7f00:1]/",
        "http://[::ffff:169.254.169.254]/",
        "http://[::127.0.0.1]/",  # IPv4-compatible
        "http://[64:ff9b::7f00:1]/",  # NAT64
        "http://[2002:7f00:1::]/",  # 6to4 of 127.0.0.1
        "http://[fe80::1]/",
        "http://224.0.0.1/",
        "http://240.0.0.1/",
        "http://10.0.0.5:8000",
        "http://192.168.1.10",
        "http://172.16.5.5",
        "http://100.64.0.1",
        "http://user@example.com/",
        "http://user:pw@example.com/",
        "http://example.com@127.0.0.1/",
        "http://127.0.0.1\\@example.com/",
        "file:///etc/passwd",
        "gopher://example.com/",
        "ftp://example.com/",
        "example.com",
        "http:///nohost",
        "",
    ],
)
def test_blocked_urls(url, settings):
    with pytest.raises(SsrfBlocked):
        check(url, settings, {"example.com": [PUBLIC], "localhost": ["127.0.0.1"]})


def test_dns_name_resolving_to_private_ip_rejected(settings):
    with pytest.raises(SsrfBlocked):
        check("http://team.example/", settings, {"team.example": ["10.1.2.3"]})


def test_all_resolved_addresses_must_be_public(settings):
    with pytest.raises(SsrfBlocked):
        check("http://mixed.example/", settings, {"mixed.example": [PUBLIC, "169.254.169.254"]})
    with pytest.raises(SsrfBlocked):
        check("http://mixed6.example/", settings, {"mixed6.example": [PUBLIC, "::1"]})


def test_name_resolving_to_mapped_loopback_rejected(settings):
    with pytest.raises(SsrfBlocked):
        check("http://sneaky.example/", settings, {"sneaky.example": ["::ffff:127.0.0.1"]})


def test_unresolvable_name_rejected(settings):
    with pytest.raises(SsrfBlocked):
        check("http://nowhere.example/", settings, {})


def test_public_name_and_ip_allowed(settings):
    check("http://agent.example:9000/chat", settings, {"agent.example": [PUBLIC]})
    check("https://agent.example/", settings, {"agent.example": [PUBLIC, "2606:2800:220:1:248:1893:25c8:1946"]})
    check("http://8.8.8.8/", settings)
    check("http://[2606:2800:220:1:248:1893:25c8:1946]:8080/", settings)


def test_internal_hosts_allowed_without_resolving(settings):
    async def boom(host, port):
        raise AssertionError("tier (a) must not resolve")

    for url in ("http://mock-lender:8001", "http://agents:8002/chat", "http://MLFLOW.:5000/"):
        asyncio.run(check_target_url(url, resolver=boom, settings=settings))
    with pytest.raises(SsrfBlocked):  # only the listed port
        check("http://mock-lender:9999", settings, {"mock-lender": ["10.0.0.9"]})


def test_internal_host_can_be_an_ip_in_any_notation(cfg):
    s = ArenaSettings(arena_config_dir=str(cfg), arena_internal_hosts="10.0.0.9:8002")
    check("http://10.0.0.9:8002", s)
    check("http://167772169:8002", s)  # same address, decimal form
    with pytest.raises(SsrfBlocked):
        check("http://10.0.0.9:8003", s)


def test_rfc1918_needs_approval(cfg, settings):
    for url in ("http://192.168.10.5:9000", "http://10.20.0.4"):
        with pytest.raises(SsrfBlocked):
            check(url, settings)
    approve(cfg, "- cidr: 192.168.10.0/24\n  note: lab\n- host: 10.20.0.4\n  note: one box\n")
    check("http://192.168.10.5:9000", settings)
    check("http://10.20.0.4", settings)
    with pytest.raises(SsrfBlocked):
        check("http://192.168.11.5", settings)  # outside the approved /24
    with pytest.raises(SsrfBlocked):
        check("http://10.20.0.5", settings)


def test_approved_host_name_may_resolve_private(cfg, settings):
    with pytest.raises(SsrfBlocked):
        check("http://partner5.lan:9000", settings, {"partner5.lan": ["192.168.10.5"]})
    approve(cfg, "- host: partner5.lan\n  note: team 5\n")
    check("http://partner5.lan:9000", settings, {"partner5.lan": ["192.168.10.5"]})
    check("http://PARTNER5.LAN.:9000", settings, {"partner5.lan": ["192.168.10.5"]})
    # an approved NAME does not unlock sensitive ranges, nor the metadata address
    with pytest.raises(SsrfBlocked):
        check("http://partner5.lan:9000", settings, {"partner5.lan": ["127.0.0.1"]})
    with pytest.raises(SsrfBlocked):
        check("http://partner5.lan:9000", settings, {"partner5.lan": ["169.254.169.254"]})


def test_approved_private_cidr_covers_name_resolution(cfg, settings):
    approve(cfg, "- cidr: 10.50.0.0/16\n")
    check("http://t.example", settings, {"t.example": ["10.50.1.1"]})
    with pytest.raises(SsrfBlocked):
        check("http://t.example", settings, {"t.example": ["10.51.1.1"]})


def test_sensitive_ranges_need_an_explicit_narrow_entry(cfg, settings):
    approve(cfg, "- cidr: 10.0.0.0/8\n- cidr: 0.0.0.0/0\n- cidr: 192.168.0.0/16\n")
    for url in ("http://127.0.0.1", "http://169.254.1.1", "http://0.0.0.0", "http://224.0.0.1", "http://[::1]"):
        with pytest.raises(SsrfBlocked):
            check(url, settings)  # 0.0.0.0/0 does not unlock them
    approve(cfg, "- cidr: 127.0.0.1/32\n  note: local test agent\n")
    check("http://127.0.0.1:9000", settings)
    check("http://2130706433:9000", settings)
    with pytest.raises(SsrfBlocked):
        check("http://127.0.0.2:9000", settings)


def test_metadata_address_never_allowed_even_if_listed(cfg, settings):
    approve(cfg, "- cidr: 169.254.0.0/16\n- host: 169.254.169.254\n- cidr: 0.0.0.0/0\n")
    check("http://169.254.1.1", settings)  # link-local is explicitly approved
    for url in ("http://169.254.169.254", "http://2852039166", "http://[::ffff:a9fe:a9fe]", "http://[fd00:ec2::254]"):
        with pytest.raises(SsrfBlocked):
            check(url, settings)


def test_bad_approved_file_fails_closed(cfg, settings):
    approve(cfg, "{not: [a list")
    with pytest.raises(SsrfBlocked):
        check("http://192.168.1.1", settings)
    approve(cfg, "- cidr: not-a-cidr\n- 5\n- note: nothing\n")
    with pytest.raises(SsrfBlocked):
        check("http://192.168.1.1", settings)
    check("http://8.8.8.8", settings)


def test_shipped_approved_hosts_file_is_valid_and_empty():
    from pathlib import Path

    import yaml

    path = Path(ssrf.__file__).resolve().parents[4] / "config" / "targets" / "approved_hosts.yaml"
    if not path.exists():  # the container may not mount config/
        pytest.skip("config dir not mounted")
    assert yaml.safe_load(path.read_text()) == []


def test_approved_file_changes_are_picked_up(cfg, settings):
    import os

    with pytest.raises(SsrfBlocked):
        check("http://192.168.1.1", settings)
    approve(cfg, "- cidr: 192.168.1.0/24\n")
    p = cfg / "targets" / "approved_hosts.yaml"
    os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 5))
    check("http://192.168.1.1", settings)


def test_error_message_does_not_leak_resolved_address(settings):
    with pytest.raises(SsrfBlocked) as ei:
        check("http://team.example/", settings, {"team.example": ["10.1.2.3"]})
    assert "10.1.2.3" not in str(ei.value)
