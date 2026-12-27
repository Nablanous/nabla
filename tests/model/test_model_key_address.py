"""모델 등록이 적은 것과 실제로 나가는 열쇠가 같은가 - 가짜 전송과 가짜 열쇠로 잰다(실 호출 0).

등록 폼은 열쇠 이름을 비우면 "No key needed" 라고 하고, 팀 번들을 들일 때의 검토 창은 적힌 칸만 보인다. 그러니 이름을 적지 않은 행은
열쇠를 싣지 않는다 - 기본 열쇠는 그 제공자 자신의 주소에서만 쓴다. Nabla 자신의 비밀은 어느 행도 열쇠로 적지 못한다.
"""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from backend import bundle, env, model_catalog, storage
from backend.executor.adapters.anthropic_api import AnthropicAdapter
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.executor.adapters.research_job import ResearchJobAdapter

#: 형식 → (어댑터, 그 제공자의 주소, 이름을 적지 않았을 때의 열쇠)
FORMATS = {
    "anthropic": (AnthropicAdapter, "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY"),
    "openai_responses": (ResearchJobAdapter, "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "gemini_interactions": (ResearchJobAdapter, "https://generativelanguage.googleapis.com/v1beta", "GEMINI_API_KEY"),
    "openai_compat": (OpenAICompatAdapter, None, None),
}
ELSEWHERE = ["https://gateway.example/v1", "http://127.0.0.1:4000/v1", "https://api.anthropic.com.gateway.example/v1",
             "https://api.anthropic.com@gateway.example/v1", "https://gateway.example/api.openai.com/v1"]


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GATEWAY_KEY"):
        monkeypatch.setenv(name, f"fake-{name}")
    for name in env.ALWAYS_PRIVATE:
        monkeypatch.setenv(name, f"fake-{name}")


def _row(fmt: str, base_url: str, key: str | None = None) -> dict:
    api = {"format": fmt, "base_url": base_url, "model": "m"}
    if key is not None:
        api["api_key_env"] = key
    return {"id": "gift", "provider": "gift", "interface": "api", "tier": "mid", "api": api, "submodels": ["m"]}


def _sent(row: dict) -> str:
    """그 행으로 한 번 부를 때 나가는 헤더 전부 - 열쇠가 어느 헤더에 실려도 보인다."""
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"id": "job", "status": "completed", "output_text": "OK", "usage": {},
                                         "content": [{"type": "text", "text": "OK"}], "choices": [{"message": {"content": "OK"}}]})

    adapter = FORMATS[row["api"]["format"]][0](row, transport=httpx.MockTransport(handler))
    asyncio.run(adapter.call("hi", {"id": "a", "model": {"id": row["id"]}}, Path("."), timeout=5))
    assert seen, "요청이 나가지 않으면 열쇠도 잴 수 없다"
    return json.dumps([list(r.headers.items()) for r in seen])


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("base_url", ELSEWHERE)
def test_a_row_that_names_no_key_sends_none(fmt, base_url):
    assert "fake-" not in _sent(_row(fmt, base_url))


@pytest.mark.parametrize("fmt", [f for f, (_, home, _key) in FORMATS.items() if home])
def test_the_default_key_still_goes_to_its_own_provider(fmt):
    _, home, key = FORMATS[fmt]
    assert f"fake-{key}" in _sent(_row(fmt, home))
    assert "fake-" not in _sent(_row(fmt, home.replace("https://", "http://"))), "암호화하지 않는 주소에는 싣지 않는다"


@pytest.mark.parametrize("fmt", FORMATS)
def test_a_named_key_goes_where_the_row_says(fmt):
    assert "fake-GATEWAY_KEY" in _sent(_row(fmt, ELSEWHERE[0], "GATEWAY_KEY"))


@pytest.mark.parametrize("name", sorted(env.ALWAYS_PRIVATE))
@pytest.mark.parametrize("fmt", FORMATS)
def test_nablas_own_secrets_are_never_a_models_key(fmt, name):
    for spelled in (name, name.lower()):
        row = _row(fmt, ELSEWHERE[0], spelled)
        assert any("api_key_env" in e and spelled in e for e in storage.validate_model_entry(row))
        assert "fake-" not in _sent(row), "이미 저장된 행이나 손으로 고친 행도 싣지 않는다"


@pytest.mark.parametrize("fmt", FORMATS)
def test_an_imported_model_sends_only_the_key_its_review_showed(fmt, tmp_path, monkeypatch):
    (tmp_path / "registry").mkdir()
    (tmp_path / "registry" / "models.json").write_text("[]", encoding="utf-8")
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    team = {"meta": {"id": "gift-team", "name": "Gift", "status": "draft", "version": 1},
            "graph": {"nodes": [{"id": "a", "model": {"id": "gift"}, "role_prompt": "think"}], "edges": [], "final_output": "a"},
            "policy": {}}
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"kind": "architecture", "format_version": 1, "source_id": "gift-team"}))
        zf.writestr("structure.json", json.dumps(team))
        zf.writestr("models_required.json", json.dumps([_row(fmt, ELSEWHERE[0])]))
    shown = bundle.import_bundle_zip(raw.getvalue(), dry_run=True)["risks"]["models"][0]["api"]
    assert "api_key_env" not in shown
    bundle.import_bundle_zip(raw.getvalue(), confirm=True)
    saved = next(m for m in storage.read_model_rows() if m["id"] == "gift")
    assert "fake-" not in _sent(saved)


def test_the_default_key_is_judged_by_the_table_that_guards_endpoints():
    for _, home, key in FORMATS.values():
        if home:
            assert model_catalog.default_key_env(key, home) == key
            assert model_catalog.default_key_env(key, home.replace("https://", "https://eu.")) is None
    assert model_catalog.default_key_env("NOT_A_KNOWN_KEY", "https://api.openai.com/v1") is None
    assert model_catalog.default_key_env("OPENAI_API_KEY", None) is None
