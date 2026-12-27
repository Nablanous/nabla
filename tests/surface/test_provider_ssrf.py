"""`local`·`custom` 프로바이더 목록의 나가는 GET 경계(감사 S-20, 2026-09-27).

`GET /api/registry/providers/custom/models?base_url=` 는 요청이 준 주소로 GET 을 보낸다. 브라우저발은 D117 가드가 막지만 tailnet
피어·로컬 프로세스는 부를 수 있어서, 예전엔 이 GET 이 클라우드 메타데이터(169.254.169.254)·링크-로컬·0.0.0.0 을 그대로 두드렸고
DNS 이름은 검사 없이 httpx 가 풀었다. 지금: 이름을 한 번 풀어 **모든** 주소를 검사하고(막힌 주소가 하나라도 있으면 거절), 검사한
주소에 그대로 붙으며(Host·SNI 는 원래 이름), 리다이렉트를 따르지 않고 환경 프록시를 쓰지 않는다. 루프백·사설 LAN·tailnet 은 연다.

DNS 는 가짜(`providers_api._resolve` 를 갈아끼운다)이고 전송은 `httpx.MockTransport` 다 — 실 네트워크·실 DNS 0.
"""
from __future__ import annotations

import socket

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from backend import providers_api
from backend.main import create_app


@pytest.fixture
def dns(monkeypatch):
    """이름 → 주소 표. 값이 호출 가능하면 부를 때마다 답을 새로 낸다(재바인딩). 표에 없는 IP 리터럴은 그대로, 이름은 못 푼다."""
    table: dict = {}
    calls: list[str] = []

    def fake(host, port):
        calls.append(host)
        if host in table:
            ans = table[host]
            return list(ans() if callable(ans) else ans)
        if providers_api._is_ip(host):
            return [host]
        raise socket.gaierror(11001, "getaddrinfo failed")

    monkeypatch.setattr(providers_api, "_resolve", fake)
    return table, calls


class Upstream:
    """가짜 상류 — 받은 요청을 적고 모델 둘을 낸다. `refuse` 에 든 주소는 연결 실패, `redirect` 면 302."""

    def __init__(self, *, refuse=(), redirect: str | None = None):
        self.seen: list[httpx.Request] = []
        self.refuse = set(refuse)
        self.redirect = redirect

    def transport(self) -> httpx.MockTransport:
        def handler(req: httpx.Request) -> httpx.Response:
            self.seen.append(req)
            if req.url.host in self.refuse:
                raise httpx.ConnectError("connection refused", request=req)
            if self.redirect:
                return httpx.Response(302, headers={"Location": self.redirect})
            return httpx.Response(200, json={"data": [{"id": "m-a"}, {"id": "m-b"}]})
        return httpx.MockTransport(handler)


REFUSED = [
    ("http://169.254.169.254/latest/meta-data", "link-local"),            # 클라우드 메타데이터의 주소 그 자체
    ("http://[fe80::1]:8080/v1", "link-local"),
    ("http://0.0.0.0:11434/v1", "unspecified"),                           # 리눅스에서 루프백으로 붙는다
    ("http://0.1.2.3/v1", "unspecified"),
    ("http://224.0.0.1/v1", "multicast"),
    ("http://[ff02::1]/v1", "multicast"),
    ("http://255.255.255.255/v1", "broadcast"),
    ("http://[::ffff:169.254.169.254]/v1", "link-local"),                 # IPv6 에 실린 IPv4
    ("http://[64:ff9b::a9fe:a9fe]/v1", "link-local"),                     # NAT64 로 실린 169.254.169.254
    ("http://[fd00:ec2::254]/latest", "metadata"),                        # AWS IMDS 의 IPv6 — ULA(사설) 대역 안
    ("http://100.100.100.200/latest", "metadata"),                        # 알리바바 — CGNAT 대역 안
    ("http://168.63.129.16/", "metadata"),                                # Azure WireServer
]


@pytest.mark.parametrize("url, why", REFUSED, ids=[u for u, _ in REFUSED])
def test_special_addresses_are_refused_before_anything_is_sent(dns, url, why):
    up = Upstream()
    with pytest.raises(ValueError, match=f"{why}.*refused"):
        providers_api.list_models("custom", base_url=url, transport=up.transport())
    assert up.seen == [], "the GET went out"


def test_every_resolved_address_is_checked(dns):
    """좋은 주소와 메타데이터 주소를 섞어 내는 이름 — 하나라도 막히면 거절한다(첫 주소만 보면 통과한다)."""
    table, _ = dns
    table["mixed.lan.test"] = ["10.0.0.5", "169.254.169.254"]
    up = Upstream()
    with pytest.raises(ValueError, match="169.254.169.254"):
        providers_api.list_models("custom", base_url="http://mixed.lan.test:8080/v1", transport=up.transport())
    assert up.seen == []


@pytest.mark.parametrize("host", ["metadata.google.internal", "Metadata.Google.Internal.", "metadata", "instance-data",
                                  "metadata.goog"])
def test_metadata_names_are_refused_by_name(dns, host):
    """이름이 공인 주소로 풀려도(이 기계의 DNS 가 무엇을 답하든) 메타데이터 서비스의 이름이면 묻지도 않고 거절한다."""
    table, calls = dns
    table[host] = ["203.0.113.9"]
    up = Upstream()
    with pytest.raises(ValueError, match="cloud metadata name"):
        providers_api.list_models("custom", base_url=f"http://{host}/v1", transport=up.transport())
    assert calls == [] and up.seen == []


@pytest.mark.parametrize("host, addrs", [
    ("localhost", ["::1", "127.0.0.1"]),                 # 로컬 Ollama
    ("nas.lan.test", ["192.168.0.10"]),                  # 사설 LAN
    ("gpu.lan.test", ["10.1.2.3"]),
    ("box.tailnet.test", ["100.101.102.103"]),           # tailnet(CGNAT 대역)
    ("v6.lan.test", ["fd12:3456::7"]),                   # IPv6 사설(ULA)
])
def test_loopback_lan_and_tailnet_stay_open(dns, host, addrs):
    table, _ = dns
    table[host] = addrs
    up = Upstream()
    out = providers_api.list_models("custom", base_url=f"http://{host}:11434/v1", transport=up.transport())
    assert out == {"ok": True, "models": ["m-a", "m-b"], "error": None}
    req = up.seen[0]
    assert req.url.host == addrs[0] and req.headers["host"] == f"{host}:11434"   # 검사한 주소로, 이름은 Host 로
    assert "authorization" not in req.headers                                    # 키는 여전히 안 실린다


def test_the_connection_goes_to_the_checked_address_without_resolving_again(dns):
    """DNS 재바인딩 — 첫 물음에는 LAN 주소, 다음 물음에는 메타데이터 주소를 답하는 이름. 한 번만 묻고 그 답으로 붙는다."""
    table, calls = dns
    answers = iter([["192.168.1.20"], ["169.254.169.254"]])
    table["rebind.test"] = lambda: next(answers)
    up = Upstream()
    out = providers_api.list_models("custom", base_url="http://rebind.test:8080/v1", transport=up.transport())
    assert out["ok"] and calls == ["rebind.test"]
    assert [r.url.host for r in up.seen] == ["192.168.1.20"] and up.seen[0].headers["host"] == "rebind.test:8080"


def test_a_redirect_is_not_followed(dns):
    """상류가 메타데이터로 302 를 내도 따라가지 않는다 — 요청은 하나이고 결과는 `api 302`."""
    table, _ = dns
    table["lan.test"] = ["10.0.0.8"]
    up = Upstream(redirect="http://169.254.169.254/latest/meta-data/iam")
    out = providers_api.list_models("custom", base_url="http://lan.test/v1", transport=up.transport())
    assert out == {"ok": False, "models": [], "error": "api 302"}
    assert len(up.seen) == 1


def test_a_refused_address_falls_through_to_the_next_one(dns):
    """이중 스택 — `localhost` 가 `::1` 먼저 풀려도 127.0.0.1 에만 붙는 서버에 닿는다(예전 httpx 가 하던 일)."""
    table, _ = dns
    table["localhost"] = ["::1", "127.0.0.1"]
    up = Upstream(refuse={"::1"})
    out = providers_api.list_models("local", base_url="http://localhost:11434/v1", transport=up.transport())
    assert out["ok"] and [r.url.host for r in up.seen] == ["::1", "127.0.0.1"]


def test_https_keeps_the_name_for_tls(dns):
    table, _ = dns
    table["models.lan.test"] = ["10.0.0.9"]
    up = Upstream()
    assert providers_api.list_models("custom", base_url="https://models.lan.test/v1", transport=up.transport())["ok"]
    req = up.seen[0]
    assert req.url.host == "10.0.0.9" and req.headers["host"] == "models.lan.test"
    assert req.extensions.get("sni_hostname") == "models.lan.test"            # 인증서는 이름으로 확인한다


def test_the_environment_proxy_is_not_used(dns, monkeypatch):
    """프록시가 이름을 대신 풀면 검사가 무의미하다 — 환경에 프록시가 있어도 요청은 검사한 주소로 곧장 간다.

    httpx 는 `transport=` 를 받으면 환경 프록시를 아예 안 본다 — 그래서 여기서는 가짜 전송을 주지 않고 실제 `HTTPTransport` 를
    만들게 둔 뒤, 만들어진 전송에 프록시가 붙었는지와 나간 요청(`handle_request` 를 갈아끼워 네트워크 0)을 본다."""
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(var, "http://proxy.invalid:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    table, _ = dns
    table["lan.test"] = ["10.0.0.8"]
    proxies: list = []
    sent: list[str] = []
    real_init = httpx.HTTPTransport.__init__

    def init(self, *a, **k):
        proxies.append(k.get("proxy"))
        real_init(self, *a, **k)

    def handle(self, request):
        sent.append(str(request.url))
        return httpx.Response(200, json={"data": [{"id": "m-a"}]}, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "__init__", init)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    out = providers_api.list_models("custom", base_url="http://lan.test/v1")
    assert out["ok"] and sent == ["http://10.0.0.8/v1/models"]
    assert proxies and all(p is None for p in proxies), f"a proxy transport was built: {proxies}"


def test_local_takes_only_loopback_addresses(dns):
    """`local` 은 이름뿐 아니라 풀린 주소도 루프백이어야 한다 — hosts 파일이 `localhost` 를 LAN 으로 돌려도 나가지 않는다."""
    table, _ = dns
    table["localhost"] = ["192.168.0.5"]
    up = Upstream()
    with pytest.raises(ValueError, match="loopback"):
        providers_api.list_models("local", base_url="http://localhost:11434/v1", transport=up.transport())
    assert up.seen == []


def test_an_unresolvable_name_is_a_connection_failure_not_a_refusal(dns):
    up = Upstream()
    out = providers_api.list_models("custom", base_url="http://nowhere.test/v1", transport=up.transport())
    assert out == {"ok": False, "models": [], "error": "api connection failed"} and up.seen == []


def test_a_malformed_or_hostless_url_is_a_400_not_a_500(dns):
    for bad in ("http://[::1/v1", "http:///v1"):
        with pytest.raises(ValueError):
            providers_api.list_models("custom", base_url=bad, transport=Upstream().transport())


async def test_the_route_answers_400_for_a_refused_address(dns):
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        r = await c.get("/api/registry/providers/custom/models", params={"base_url": "http://169.254.169.254/latest"})
    assert r.status_code == 400 and "refused" in r.json()["detail"]
