"""등록 자리의 API 키 — `/api/registry/credentials` (D105).

`/api/settings/api-keys` 와 **다른 물건이다.** 저쪽은 설정 화면에서 레포 `.env` 를
편집하고, 이쪽은 에이전트를 등록하면서 **그 런타임이 읽는 파일**에 넣는다.

여기서 잠그는 것은 셋이다: 라우트가 캐치올에 안 삼켜지나 · 값이 응답에 안 실리나 ·
경로가 화면에 나오나(사용자 홈이 편집될 수 있다).
"""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from backend.main import create_app


@pytest.fixture
def stores(tmp_path, monkeypatch):
    """두 저장소를 tmp 로 — 실 dotenv 를 건드리지 않는다."""
    from backend import credentials, storage

    nabla = tmp_path / "repo"
    nabla.mkdir()
    monkeypatch.setattr(storage, "root", lambda: nabla)
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    # `.env` 를 실제로 os.environ 에 올리는 경로가 있어 지운다(다른 테스트로 새면 안 된다)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return {"nabla": nabla / ".env", "dsh": tmp_path / "dsh-home" / ".env",
            "cr": credentials}


@pytest.fixture
async def client():
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def test_the_route_is_not_swallowed_by_the_registry_catch_all(stores, client):
    """`/registry/{kind}` 가 먼저 등록돼 있으면 'credentials' 를 kind 로 먹고 404 를 낸다."""
    r = await client.get("/api/registry/credentials",
                         params={"runtime": "dsh", "name": "ANTHROPIC_API_KEY"})
    assert r.status_code == 200, r.json()


async def test_a_subscription_cli_is_told_it_needs_no_key(stores, client):
    """'키가 없다'와 '키가 필요 없다'는 다른 말이다 — 섞으면 폼이 헛된 칸을 띄운다."""
    r = await client.get("/api/registry/credentials",
                         params={"runtime": "cli", "name": "ANTHROPIC_API_KEY"})
    assert r.json() == {"needed": False, "runtime": "cli"}


async def test_each_runtime_names_the_file_it_will_edit(stores, client):
    dsh = await client.get("/api/registry/credentials",
                           params={"runtime": "dsh", "name": "ANTHROPIC_API_KEY"})
    nab = await client.get("/api/registry/credentials",
                           params={"runtime": "openai_compat", "name": "ANTHROPIC_API_KEY"})
    assert dsh.json()["path"] == str(stores["dsh"])
    assert nab.json()["path"] == str(stores["nabla"])


async def test_saving_a_key_writes_it_and_never_echoes_it(stores, client):
    r = await client.post("/api/registry/credentials",
                          json={"runtime": "dsh", "name": "ANTHROPIC_API_KEY",
                                "value": "sk-ant-0123456789abcd"})
    assert r.status_code == 200
    assert "sk-ant-0123456789abcd" not in r.text
    assert r.json()["masked"].endswith("abcd")
    assert "ANTHROPIC_API_KEY=sk-ant-0123456789abcd" in stores["dsh"].read_text(encoding="utf-8")


async def test_an_empty_value_clears_the_key(stores, client):
    await client.post("/api/registry/credentials",
                      json={"runtime": "dsh", "name": "ANTHROPIC_API_KEY",
                            "value": "sk-ant-0123456789abcd"})
    r = await client.post("/api/registry/credentials",
                          json={"runtime": "dsh", "name": "ANTHROPIC_API_KEY", "value": ""})
    assert r.json()["configured"] is False
    assert "ANTHROPIC_API_KEY" not in stores["dsh"].read_text(encoding="utf-8")


async def test_a_runtime_that_uses_no_key_cannot_be_used_to_write_one(stores, client):
    """구독 CLI 를 통해 임의의 dotenv 를 편집하는 길을 만들지 않는다."""
    r = await client.post("/api/registry/credentials",
                          json={"runtime": "cli", "name": "ANTHROPIC_API_KEY", "value": "x"})
    assert r.status_code == 400


async def test_a_bad_env_name_is_refused_with_a_reason(stores, client):
    r = await client.post("/api/registry/credentials",
                          json={"runtime": "dsh", "name": "not a name", "value": "x"})
    assert r.status_code == 400
    assert "environment variable name" in r.json()["detail"]


def test_a_key_the_keyring_supplied_reads_as_keyring_and_shows_no_tail(stores, monkeypatch):
    """OS 키링이 이 프로세스에 올린 값(Settings › Connections · 에이전트 상세의 넣기, 기동의 hydrate)은 출처가 `keyring` 이고 꼬리를 내지
    않는다(D525) — `api_keys.list_keys` 와 같은 규칙. `.env` 에 줄이 남았으면 출처는 `file` 이고 꼬리는 그 줄의 것, 셸의 값은 예전처럼 `env` 다."""
    from backend import provider_keys

    cr = stores["cr"]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "keyring-value-not-real-wxyz")
    monkeypatch.setattr(provider_keys, "_SUPPLIED", {"ANTHROPIC_API_KEY"})
    st = cr.status(cr.STORE_NABLA, "ANTHROPIC_API_KEY")
    assert (st["configured"], st["source"], st["masked"]) == (True, "keyring", None)

    stores["nabla"].write_bytes(b"ANTHROPIC_API_KEY=file-value-not-real-abcd\n")
    st = cr.status(cr.STORE_NABLA, "ANTHROPIC_API_KEY")
    assert st["source"] == "file" and st["masked"].endswith("abcd")

    stores["nabla"].write_bytes(b"")
    monkeypatch.setattr(provider_keys, "_SUPPLIED", set())
    st = cr.status(cr.STORE_NABLA, "ANTHROPIC_API_KEY")
    assert st["source"] == "env" and st["masked"].endswith("wxyz")



def test_status_reads_the_value_and_its_source_as_one_pair(stores, monkeypatch):
    """상태는 값과 출처를 `provider_keys.process_copy` 한 짝으로 읽는다(#293 리뷰 — 따로 읽으면 겹친 끊기 · 넣기가 키링 값의 꼬리를 내게 한다).
    짝이 키링이라고 하면 꼬리가 없고, dsh 저장소는 이 프로세스의 환경을 보지 않으므로 짝 읽기도 부르지 않는다."""
    from backend import provider_keys

    cr = stores["cr"]
    asked = []
    monkeypatch.setattr(provider_keys, "process_copy", lambda name, **kw: asked.append(name) or ("keyring-value-not-real-wxyz", True))
    st = cr.status(cr.STORE_NABLA, "ANTHROPIC_API_KEY")
    assert asked == ["ANTHROPIC_API_KEY"]
    assert (st["configured"], st["source"], st["masked"]) == (True, "keyring", None)
    cr.status(cr.STORE_DSH, "ANTHROPIC_API_KEY")
    assert asked == ["ANTHROPIC_API_KEY"]
