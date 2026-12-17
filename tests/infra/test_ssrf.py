"""The SSRF guard's decisions (spec "Outbound integrations and protection"). Pure: no database,
no sockets. `vet` resolves and checks a URL without sending anything, and the fake resolver
answers every name.
"""

import ipaddress
import socket
from dataclasses import replace

import pytest

from autoworkflows.infra.http import (
    PERMISSIVE_POLICY,
    STRICT_POLICY,
    GuardedHttpClient,
    HttpTransportError,
    SsrfBlocked,
    SsrfPolicy,
    is_blocked_ip,
)
from tests.harness.http_server import FakeResolver

BLOCKED = [
    # IPv4: first and last address of each range, plus the next address outside it where it
    # is a boundary worth checking.
    "0.0.0.0",
    "0.255.255.255",
    "10.0.0.0",
    "10.255.255.255",
    "100.64.0.0",
    "100.127.255.255",
    "127.0.0.1",
    "127.255.255.255",
    "169.254.0.0",
    "169.254.169.254",
    "169.254.255.255",
    "172.16.0.0",
    "172.31.255.255",
    "192.168.0.0",
    "192.168.255.255",
    "198.18.0.0",
    "198.19.255.255",
    "224.0.0.0",
    "239.255.255.255",
    "240.0.0.0",
    "255.255.255.255",
    # IPv6
    "::",
    "::1",
    "fc00::",
    "fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
    "fe80::",
    "febf:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
    "ff00::",
    "ffff::1",
    "64:ff9b::",
    "64:ff9b::ffff:ffff",
    # IPv4-mapped IPv6 is unwrapped and checked as IPv4
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.5",
    "::ffff:169.254.169.254",
]

PUBLIC = [
    "1.1.1.1",
    "8.8.8.8",
    "93.184.216.34",
    # Just outside each IPv4 block
    "100.128.0.0",
    "100.63.255.255",
    "172.15.255.255",
    "172.32.0.0",
    "192.167.255.255",
    "198.17.255.255",
    "198.20.0.0",
    "169.253.255.255",
    "11.0.0.0",
    "9.255.255.255",
    # IPv6
    "2606:4700:4700::1111",
    "2001:db8::1",
    # Mapped public addresses are public
    "::ffff:8.8.8.8",
]


@pytest.mark.parametrize("address", BLOCKED)
def test_blocked_ranges(address: str) -> None:
    assert is_blocked_ip(ipaddress.ip_address(address)) is True


@pytest.mark.parametrize("address", PUBLIC)
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_blocked_ip(ipaddress.ip_address(address)) is False


def test_strict_policy_is_the_empty_policy() -> None:
    assert SsrfPolicy() == STRICT_POLICY
    assert STRICT_POLICY.test_allow == frozenset()
    assert STRICT_POLICY.resolver is None


async def test_the_permissive_policy_allows_private_addresses_and_any_port() -> None:
    client = GuardedHttpClient(replace(PERMISSIVE_POLICY, resolver=FakeResolver()))

    for url, address in [
        ("http://127.0.0.1:8080/", "127.0.0.1"),
        ("http://[::1]:9000/", "::1"),
        ("http://10.0.0.5:3000/", "10.0.0.5"),
        ("http://private.test:8443/", "10.0.0.5"),
        ("http://metadata.test/", "169.254.169.254"),
    ]:
        assert str((await client.vet(url)).address) == address


async def test_the_permissive_policy_still_refuses_what_is_not_a_plain_http_url() -> None:
    client = GuardedHttpClient(replace(PERMISSIVE_POLICY, resolver=FakeResolver()))

    for url in ["ftp://public.test/", "http://user:pw@public.test/", "http://bad_host!.test/"]:
        with pytest.raises(SsrfBlocked):
            await client.vet(url)


async def _vet(url: str, records: dict[str, list[str]] | None = None) -> str:
    resolver = FakeResolver(records) if records is not None else FakeResolver()
    policy = SsrfPolicy(resolver=resolver)
    target = await GuardedHttpClient(policy).vet(url)
    return str(target.address)


async def _refused(url: str, records: dict[str, list[str]] | None = None) -> str:
    """The SsrfBlocked message for a URL the guard must refuse."""
    with pytest.raises(SsrfBlocked) as info:
        await _vet(url, records)
    return str(info.value)


async def test_a_public_name_on_a_standard_port_is_allowed() -> None:
    assert await _vet("http://public.test/x") == "93.184.216.34"
    assert await _vet("https://public.test:443/") == "93.184.216.34"
    assert await _vet("http://public.test:80/") == "93.184.216.34"


@pytest.mark.parametrize(
    "url",
    [
        "ftp://public.test/",
        "file:///etc/passwd",
        "gopher://public.test/",
        "javascript:alert(1)",
        "httpx://public.test/",
    ],
)
async def test_schemes_other_than_http_and_https_are_refused(url: str) -> None:
    await _refused(url)


async def test_credentials_in_the_url_are_refused() -> None:
    await _refused("http://user:secret@public.test/")


@pytest.mark.parametrize("port", [8080, 22, 8443, 3000, 0])
async def test_only_ports_80_and_443_are_allowed_on_a_public_name(port: int) -> None:
    await _refused(f"http://public.test:{port}/")


async def test_an_ip_literal_on_a_nonstandard_port_is_refused() -> None:
    await _refused("http://93.184.216.34:8080/")


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.1/",
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:10.0.0.5]/",
        "http://0.0.0.0/",
    ],
)
async def test_ip_literal_urls_into_blocked_ranges_are_refused(url: str) -> None:
    await _refused(url)


async def test_a_name_resolving_to_a_private_address_is_refused() -> None:
    message = await _refused("http://private.test/", {"private.test": ["10.0.0.5"]})
    assert "10.0.0.5" not in message


async def test_a_name_with_one_private_record_among_public_ones_is_refused() -> None:
    records = {"mixed.test": ["93.184.216.34", "10.0.0.1"]}
    await _refused("http://mixed.test/", records)
    # Order does not help: the private record is checked whichever comes first.
    records = {"mixed.test": ["10.0.0.1", "93.184.216.34"]}
    await _refused("http://mixed.test/", records)


async def test_a_name_resolving_to_an_ipv4_mapped_private_address_is_refused() -> None:
    await _refused("http://mapped.test/", {"mapped.test": ["::ffff:10.0.0.5"]})


async def test_a_name_resolving_to_an_inet_aton_alias_of_loopback_is_refused() -> None:
    """`http://2130706433/` is 127.0.0.1 to the system resolver. The guard sees what the
    resolver returns, so the alias is refused too."""
    await _refused("http://2130706433/", {"2130706433": ["127.0.0.1"]})


async def test_a_scoped_ipv6_address_is_refused() -> None:
    await _refused("http://scoped.test/", {"scoped.test": ["2606:4700::1111%eth0"]})


async def test_a_resolver_answer_that_is_not_an_address_is_refused() -> None:
    await _refused("http://odd.test/", {"odd.test": ["localhost"]})


async def test_an_unknown_name_is_nxdomain() -> None:
    with pytest.raises(HttpTransportError) as info:
        await _vet("http://nowhere.test/")
    assert info.value.kind == "dns_nxdomain"


async def test_a_resolver_failure_is_dns_failure() -> None:
    async def broken(host: str) -> list[str]:
        raise socket.gaierror(socket.EAI_AGAIN, "temporary failure")

    with pytest.raises(HttpTransportError) as info:
        await GuardedHttpClient(SsrfPolicy(resolver=broken)).vet("http://flaky.test/")
    assert info.value.kind == "dns_failure"


async def test_a_name_with_no_addresses_is_nxdomain() -> None:
    with pytest.raises(HttpTransportError) as info:
        await _vet("http://empty.test/", {"empty.test": []})
    assert info.value.kind == "dns_nxdomain"


@pytest.mark.parametrize("url", ["http://a%20b.test/", "http://under_score!.test/", "http:///x"])
async def test_host_text_that_is_not_a_hostname_is_refused(url: str) -> None:
    await _refused(url, {"under_score!.test": ["93.184.216.34"]})


async def test_test_allow_permits_only_the_exact_address_and_port() -> None:
    policy = SsrfPolicy(
        test_allow=frozenset({("127.0.0.1", 8080)}),
        resolver=FakeResolver({"api.test": ["127.0.0.1"]}),
    )
    client = GuardedHttpClient(policy)

    allowed = await client.vet("http://127.0.0.1:8080/")
    assert str(allowed.address) == "127.0.0.1"
    assert (await client.vet("http://api.test:8080/")).port == 8080

    for url in ("http://127.0.0.1:8081/", "http://127.0.0.2:8080/", "http://127.0.0.1/"):
        with pytest.raises(SsrfBlocked):
            await client.vet(url)


async def test_a_name_passes_only_if_every_address_is_permitted_on_that_port() -> None:
    records = {"mixed.test": ["93.184.216.34", "10.0.0.1"]}
    # On port 80 the public record is fine and 10.0.0.1 is test-allowed, so the name passes.
    on_80 = SsrfPolicy(test_allow=frozenset({("10.0.0.1", 80)}), resolver=FakeResolver(records))
    assert str((await GuardedHttpClient(on_80).vet("http://mixed.test/")).address) == (
        "93.184.216.34"
    )
    # On port 8080 the public record is off-port, so the whole name is refused.
    on_8080 = SsrfPolicy(test_allow=frozenset({("10.0.0.1", 8080)}), resolver=FakeResolver(records))
    with pytest.raises(SsrfBlocked):
        await GuardedHttpClient(on_8080).vet("http://mixed.test:8080/")
