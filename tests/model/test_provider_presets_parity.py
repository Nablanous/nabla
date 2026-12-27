"""HTTP 폼의 API 제공자 프리셋과 서버의 프리셋 표가 같은 제공자에 같은 주소 · 키 변수 · 형식을 적는지 잠근다.

Studio › Create an agent 의 HTTP 폼(`frontend/src/components/ExternalAgentForm.jsx` 의 `PRESETS`, 한 줄짜리
`apiPreset(...)` 호출 일곱)과 `backend/providers_api.PROVIDERS` 는 같은 일곱 제공자를 따로 적는다. 고정 호스트 프리셋에서
폼의 Load models 는 `base_url` 을 보내지 않아 서버 표의 호스트에 묻고, 저장되는 엔트리는 폼이 미리 채운 주소를 부른다.
그래서 두 표의 주소 · 키 변수 이름이 갈라지면 모델 목록과 실제 호출이 서로 다른 서비스를 가리킨다. 서버 표는
`model_catalog.known_key_hosts`("알려진 키 변수는 그 제공자의 호스트로만")에도 들어간다.

폼이 `GET /api/registry/providers` 로 서버 표를 읽게 하면 사본은 하나가 되지만 폼을 열 때 요청이 하나 늘어나는
동작 변경이라, 두 사본을 두고 둘이 같음만 잠근다(계획 A2-32. 선례는 `tests/model/test_model_catalog.py` 의
`test_the_http_form_presets_agree_with_the_catalog_endpoints` 로, 서버 표를 카탈로그 끝점과 잠근다).

견주는 칸은 셋이다: `base_url`(폼의 빈 글자 `''` 와 서버의 `None` 은 둘 다 "기본 주소 없음" 이라 None 으로 맞춘다), `api_key_env`, `format`.
두 표가 일부러 다르게 적는 칸은 견주지 않는다: 라벨(`Custom` 대 `Custom endpoint`), 폼에만 있는 `provider`(로고 id,
local · custom 은 `external`)와 local 의 `pricing`, 서버에만 있는 `allow_base_url`. 폼의 열쇠는 `PROVIDER_ID` 로
서버 id 에 잇는다(`custom_api` 는 `custom`).

폼은 소스 글자를 정규식으로 읽는다. 호출 하나를 여러 줄로 쪼개면 정규식이 그 행을 놓치므로, 견주기 전에 일곱 행을
다 읽었는지부터 단언한다(놓친 행이 조용히 빠지면 남은 행만 견주고 초록이 된다).
"""
from __future__ import annotations

import re

import pytest

from backend import providers_api

from _paths import REPO_ROOT

FORM = REPO_ROOT / "frontend" / "src" / "components" / "ExternalAgentForm.jsx"
API_PRESETS = 10   # 폼 `PRESETS` 의 HTTP 프리셋 수. 제공자를 더하거나 빼면 서버 표와 함께 이 수도 바꾼다

_Q = r"'([^'\\]*)'"    # 작은따옴표 글자 하나(이스케이프 없는 꼴만, 지금 일곱 줄이 그렇다)
# `<폼 열쇠>: apiPreset('<라벨>', '<provider>', '<base_url>', '<KEY>' 또는 null, '<format>'` 까지만 읽는다. 여섯째 인자(pricing)와 줄 끝 주석은 보지 않는다
PRESET_LINE = re.compile(
    r"^[ \t]*(\w+):[ \t]*apiPreset\(" + _Q + r",[ \t]*" + _Q + r",[ \t]*" + _Q + r",[ \t]*(?:" + _Q + r"|null),[ \t]*" + _Q + r"[ \t]*[,)]",
    re.M,
)
PRESET_CALL = re.compile(r"(?<!function )\bapiPreset\(")    # 정의(`function apiPreset(`)를 뺀 호출 자리
PROVIDER_ID_LINE = re.compile(r"^const PROVIDER_ID = \{([^}\n]*)\}", re.M)
PAIR = re.compile(r"(\w+):[ \t]*" + _Q)


def _form_text() -> str:
    return FORM.read_text(encoding="utf-8")


def _form_presets(text: str) -> dict[str, dict]:
    """폼 열쇠 → 견주는 세 칸. 같은 열쇠가 두 번 나오면 뒤의 것이 앞을 덮어 한쪽만 견주게 되므로 거기서 멈춘다."""
    rows: dict[str, dict] = {}
    for m in PRESET_LINE.finditer(text):
        key, _label, _provider, base_url, key_env, fmt = m.groups()
        assert key not in rows, f"form preset key {key} appears twice"
        rows[key] = {"base_url": base_url or None, "api_key_env": key_env, "format": fmt}
    return rows


def _provider_ids(text: str) -> dict[str, str]:
    m = PROVIDER_ID_LINE.search(text)
    assert m, "no one-line `const PROVIDER_ID = { ... }` in ExternalAgentForm.jsx"
    return dict(PAIR.findall(m.group(1)))


def _server_row(provider: str) -> dict:
    p = providers_api.PROVIDERS[provider]
    return {"base_url": p["base_url"] or None, "api_key_env": p["api_key_env"], "format": p["format"]}


def test_the_parser_reads_every_api_preset_call_in_the_form():
    """정규식이 놓친 호출이 없다: 호출 자리 수 = 읽힌 행 수 = 일곱. 줄을 쪼개거나 인자 꼴을 바꾸면 여기서 빨개진다."""
    text = _form_text()
    calls = len(PRESET_CALL.findall(text))
    rows = _form_presets(text)
    assert calls == API_PRESETS, calls
    assert len(rows) == calls, sorted(rows)


def test_every_form_preset_maps_to_exactly_one_server_provider():
    """`PROVIDER_ID` 가 폼의 열쇠 일곱을 서버 id 일곱에 하나씩 잇는다. 한쪽에만 있는 제공자도, 두 열쇠가 한 id 를 나눠 갖는 일도 없다."""
    text = _form_text()
    rows, ids = _form_presets(text), _provider_ids(text)
    assert set(ids) == set(rows)
    assert sorted(ids.values()) == sorted(providers_api.PROVIDERS)


@pytest.mark.parametrize("provider", sorted(providers_api.PROVIDERS))
def test_the_form_and_the_server_agree_on_url_key_and_format(provider):
    """제공자마다 `base_url`(빈 값은 None) · `api_key_env` · `format` 이 두 표에서 같다."""
    text = _form_text()
    rows, ids = _form_presets(text), _provider_ids(text)
    keys = [k for k, v in ids.items() if v == provider]
    assert len(keys) == 1 and keys[0] in rows, (provider, keys)
    assert rows[keys[0]] == _server_row(provider), provider
