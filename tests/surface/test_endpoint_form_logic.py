"""Provider endpoint 폼의 판정 — `frontend/src/features/endpoints/endpointForm.js` 의 순수한 부분을 node 로 불러 잰다.

폼은 서버(`backend/model_catalog.build_registration`)가 판정의 주인인 규칙을 **미리** 알려 준다. 이 시험이 묶는 것:
  1. 키 칸은 변수 **이름**만 받는다 — 값처럼 보이는 글자(`sk-…`, 소문자, 하이픈)와 Nabla 가 쥔 비밀 이름은 서버에 가기 전에 막힌다. 서버가 거절하는 이름은
     화면도 모두 거절한다(화면이 더 엄격한 것은 괜찮고, 더 너그러운 것은 안 된다).
  2. 보내는 본문에는 키 값이 들어갈 자리가 없다 — 변수 이름, 주소, 모델, 단가뿐이다.
  3. 루프백 주소는 키 이름 없이 등록되고, 그 밖은 키 이름이 필요하다 — 서버 `register` 의 로컬 판정과 같다.
node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from backend import model_catalog as mc

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "features" / "endpoints" / "endpointForm.js"
MODELS = REPO_ROOT / "frontend" / "src" / "lib" / "models.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args) ?? null)))
"""


def _node() -> str:
    exe = shutil.which("node")
    if exe is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required but not on PATH")
        pytest.skip("node is not installed")
    return exe


def call_js(tmp_path, calls: list, module=MODULE) -> list:
    runner, payload = tmp_path / "run.mjs", tmp_path / "calls.json"
    runner.write_text(RUNNER, encoding="utf-8")
    payload.write_text(json.dumps(calls), encoding="utf-8")
    out = subprocess.run([_node(), str(runner), str(module), str(payload)], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


def form(**kw):
    base = {"harness": "claude-code", "label": "My gateway", "id": "my-gateway", "idTouched": False,
            "base_url": "https://gw.example.com/anthropic", "api_key_env": "GW_API_KEY",
            "models": [{"model": "gw-large", "label": "", "context": "200000", "input": "1", "cached_input": "0.1", "output": "3"}]}
    return {**base, **kw}


NAMES = ["GW_API_KEY", "MY_GATEWAY_KEY", "X1_KEY", "sk-fake-abcdefghijkl", "my-key", "lowercase", "A", "NOTIFY_SLACK_URL", "NOTIFY_X",
         "NABLA_API_TOKEN", "NABLA_DATABASE_URL", "NABLA_TERMINAL_HOOK_KEY", "", "sk_test_ABC", "KEY WITH SPACE", "GW-KEY", "gw_key",
         "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GITHUB_TOKEN", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY",
         "PATH", "HOME", "PYTHONPATH", "PYTHONANYWHERE_API_TOKEN", "CODEX_HOME", "KUBECONFIG", "GOOGLE_APPLICATION_CREDENTIALS", "DEEPSEEK_API_KEY",
         "OPENAI_API_KEY", "OPENROUTER_GATEWAY_KEY"]


def test_the_form_and_the_server_agree_on_every_key_name(tmp_path):
    """서버가 `GET /api/registry/model-catalog` 의 `key_name_rules` 로 주는 표를 먹은 화면은 서버(`user_key_name_problem`)와 **같은** 판정을 낸다 - 양쪽 방향으로."""
    rules = mc.key_name_rules()
    got = call_js(tmp_path, [["keyNameProblem", [n, rules]] for n in NAMES])
    for name, problem in zip(NAMES, got):
        server = mc.user_key_name_problem(name) if name else None            # 빈 칸은 "키 없음" — 서버도 로컬 주소에서만 받는다
        assert bool(problem) == bool(server), (name, problem, server)
    assert got[NAMES.index("GW_API_KEY")] == "" and got[NAMES.index("MY_GATEWAY_KEY")] == ""
    assert "NAME" in got[NAMES.index("sk-fake-abcdefghijkl")]
    # 규칙을 아직 못 읽은 화면(첫 읽기 전 · 옛 서버)도 서버가 거절하는 것은 모두 막는다 - 더 엄격해도 된다
    fallback = call_js(tmp_path, [["keyNameProblem", [n]] for n in NAMES])
    for name, problem in zip(NAMES, fallback):
        if name and mc.user_key_name_problem(name) and name not in ("PATH", "HOME", "PYTHONPATH", "CODEX_HOME", "GITHUB_TOKEN", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY",
                                                                  "KUBECONFIG", "GOOGLE_APPLICATION_CREDENTIALS", "CLAUDE_CODE_GIT_BASH_PATH"):
            assert problem, f"{name!r}: the fallback rules let a name through that the server refuses"


def test_the_form_and_the_server_agree_on_which_host_may_get_a_known_providers_key(tmp_path):
    hosts = mc.known_key_hosts()
    cases = [("DEEPSEEK_API_KEY", "https://api.deepseek.com/anthropic"), ("DEEPSEEK_API_KEY", "https://gw.example.com/anthropic"),
             ("OPENAI_API_KEY", "https://gw.example.com/v1"), ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
             ("OPENROUTER_API_KEY", "https://other.example.com"), ("MY_OWN_KEY", "https://gw.example.com")]
    got = call_js(tmp_path, [["keyHostProblem", [n, u, hosts]] for n, u in cases])
    for (name, url), js in zip(cases, got):
        assert bool(js) == bool(mc.key_host_problem(name, url)), (name, url, js)
    [problems] = call_js(tmp_path, [["formProblems", [{"harness": "claude-code", "label": "x", "id": "gw", "idTouched": False, "base_url": "https://gw.example.com/v1",
                                                      "api_key_env": "OPENAI_API_KEY", "models": [{"model": "m", "label": "", "context": "", "input": "", "cached_input": "", "output": ""}]},
                                                     {"takenIds": [], "rules": mc.key_name_rules(), "keyHosts": hosts}]]])
    assert problems == ["OPENAI_API_KEY holds the key of api.openai.com, which would be sent to gw.example.com - "
                        "use a variable of its own for this endpoint's key"]


def test_the_request_carries_variable_names_and_never_a_key_value(tmp_path):
    secret = "sk-fake-SECRET-0123456789"
    f = form(api_key_env="GW_API_KEY", key_value=secret, api_key=secret, token=secret)       # 폼에 칸이 없는 값이 상태에 섞여도
    [req] = call_js(tmp_path, [["toRequest", [f]]])
    assert set(req) == {"harness", "id", "label", "base_url", "api_key_env", "models"}
    assert req["api_key_env"] == "GW_API_KEY" and secret not in json.dumps(req)
    assert req["models"] == [{"model": "gw-large", "context": 200000, "price": {"input": 1, "cached_input": 0.1, "output": 3}}]
    blank = {"model": "", "label": "", "context": "", "input": "", "cached_input": "", "output": ""}
    unpriced = form(models=[{**blank, "model": "m", "label": "M"}, dict(blank)])
    [no_price] = call_js(tmp_path, [["toRequest", [unpriced]]])
    assert no_price["models"] == [{"model": "m", "label": "M"}]                       # 단가를 안 적은 모델은 price 가 없다 — 모름이다. 빈 줄은 빠진다


@pytest.mark.parametrize("patch,expect", [
    ({}, None),
    ({"harness": ""}, "Pick a harness"),
    ({"id": ""}, "id is required"),
    ({"id": "My Gateway"}, "lowercase"),
    ({"id": "deepseek-anthropic"}, "already taken"),
    ({"id": "con"}, "reserved device name"),
    ({"id": "com3"}, "reserved device name"),
    ({"base_url": "gw.example.com"}, "Base URL"),
    ({"api_key_env": "sk-fake-abcdefghijkl"}, "NAME"),
    ({"api_key_env": ""}, "key variable name is required"),
    ({"api_key_env": "", "base_url": "http://localhost:11434/anthropic"}, None),
    ({"api_key_env": "", "base_url": "http://127.0.0.1:8080"}, None),
    ({"api_key_env": "", "base_url": "http://192.168.0.5:8080"}, "key variable name is required"),   # 사설 LAN 은 로컬이 아니다
    ({"models": []}, "at least one model"),
    ({"models": [{"model": "a"}, {"model": "a"}]}, "share a name"),
    ({"models": [{"model": "a", "input": "-1", "output": "1"}]}, "price"),
    ({"models": [{"model": "a", "input": "cheap", "output": "1"}]}, "price"),
    ({"models": [{"model": "a", "input": "1"}]}, "both input and output"),
    ({"models": [{"model": "a", "context": "1.5"}]}, "whole number"),
    ({"models": [{"model": "", "label": "orphan"}]}, "no name"),
])
def test_the_form_problems_are_the_ones_the_server_would_raise(tmp_path, patch, expect):
    blank = {"model": "", "label": "", "context": "", "input": "", "cached_input": "", "output": ""}
    extra = {"models": [{**blank, **m} for m in patch["models"]]} if "models" in patch else {}
    f = form(**{k: v for k, v in patch.items() if k != "models"}, **extra)
    [problems] = call_js(tmp_path, [["formProblems", [f, {"takenIds": ["deepseek-anthropic", "anthropic-subscription"]}]]])
    if expect is None:
        assert problems == []
    else:
        assert any(expect in p for p in problems), problems


@pytest.mark.parametrize("url,expected", [
    ("http://localhost:11434", True), ("http://127.0.0.1:9", True), ("http://[::1]:8080/x", True), ("https://LOCALHOST/", True),
    ("http://192.168.1.2", False), ("https://api.deepseek.com/anthropic", False), ("http://localhost.evil.example", False),
    ("not a url", False), ("", False),
])
def test_loopback_is_the_same_rule_as_the_servers_local_endpoint(tmp_path, url, expected):
    [got] = call_js(tmp_path, [["isLoopback", [url]]])
    assert got is expected
    # 서버: 키 이름 없이 등록 가능한 것은 루프백 주소뿐이다
    body = {"harness": "claude-code", "id": "probe-ep", "base_url": url, "models": [{"model": "m"}]}
    try:
        mc.build_registration(body, mc.load(use_user=False))
        accepted = True
    except mc.RegistrationError:
        accepted = False
    assert accepted is (expected and url.startswith(("http://", "https://")))


URLS = ["https://api.deepseek.com/anthropic", "http://localhost:11434/anthropic", "http://127.0.0.1:8080", "http://[::1]:9000/x", "https://gw.example.com/anthropic/",
        "http://gw.example.com", "http://192.168.0.5:8080", "https://user:pw@host.example.com", "https://tok@host.example.com",
        "https://host.example.com/a?key=abc", "https://host.example.com/a#frag", "https://host.example.com/a b", "https://host.example.com:notaport",
        "https:///nohost", "ftp://x", "gw.example.com", "https://host.example.com/a\nb", ""]


def test_the_address_rule_is_the_same_in_the_form_and_on_the_server(tmp_path):
    got = call_js(tmp_path, [["urlProblem", [u]] for u in URLS])
    for url, js in zip(URLS, got):
        assert bool(js) == bool(mc.url_problem(url)), (url, js, mc.url_problem(url))
    assert "credentials" in got[URLS.index("https://user:pw@host.example.com")] and "must use https" in got[URLS.index("http://gw.example.com")]
    # 서버가 거절하는 주소로는 등록도 거절된다
    for url in ("https://user:pw@host.example.com", "http://gw.example.com", "https://host.example.com/a?key=abc"):
        body = {"harness": "claude-code", "id": "url-probe", "base_url": url, "api_key_env": "GW_API_KEY", "models": [{"model": "m"}]}
        with pytest.raises(mc.RegistrationError):
            mc.build_registration(body, mc.load(use_user=False))


def test_the_id_suggestion_follows_the_servers_id_rule(tmp_path):
    labels = ["My gateway", "  DeepSeek (Anthropic)  ", "123 numbers first", "한글 이름", "A--B"]
    got = call_js(tmp_path, [["suggestId", [x]] for x in labels])
    assert got[0] == "my-gateway" and got[1] == "deepseek-anthropic" and got[2] == "numbers-first"
    for sid in got:
        assert sid == "" or mc._ENDPOINT_ID.fullmatch(sid), sid


# ── 에이전트 상세의 카탈로그 사실 - `lib/models.js` 의 `catalogFacts` · `billingMark` ───────────────────────
def _facts_for(entry: dict, sub: str | None):
    return [["catalogFacts", [entry, sub]], ["billingMark", [entry, sub]]]


def test_the_detail_view_says_pay_per_token_with_the_catalog_price_and_what_is_unverified(tmp_path):
    from backend import storage

    rows = {r["id"]: r for r in storage.list_models()}
    deepseek, sub = rows["claude-code-deepseek-anthropic"], "deepseek-flash"
    facts, mark = call_js(tmp_path, _facts_for(deepseek, sub), MODELS)
    assert mark == "pay per token"
    assert facts["billing"] == "Pay per token" and facts["metered"] is True
    assert facts["price"] == "$0.15 in · $0.003 cached · $0.60 out per 1M tokens"                    # 카탈로그 단가 그대로 - DeepSeek 는 재확인된 값이다
    assert facts["context"] == "1,000,000 tokens"
    assert facts["endpoint"] == {"label": "DeepSeek API (Anthropic format)", "base_url": "https://api.deepseek.com/anthropic", "key": "DEEPSEEK_API_KEY"}
    assert "efforts" in facts["unverified"]                                                              # 강도는 관측 못 해 모름으로 둔다


# ── Artificial Analysis 참고 가격 - `lib/models.js` 의 `referencePriceFacts`(서버 `backend/aa_prices.py` 가 얹는 칸) ───────────────
_AA = {"source": "artificialanalysis", "source_label": "Artificial Analysis", "source_url": "https://artificialanalysis.ai/",
       "fetched_at": "2026-10-28T00:00:00+00:00", "aa_model": "Test Model A"}


def _aa_entry(combo: dict, *, metered=True, auth="api_key") -> dict:
    return {"id": "test-api", "interface": "api", "api": {"model": "test-model-a"},
            "catalog": {"metered": metered, "auth_type": auth, "unattended_ok": True, "combos": {"test-model-a": combo}}}


def test_a_reference_price_is_drawn_apart_from_the_official_price_with_its_source(tmp_path):
    """공식 단가가 없는 종량 조합 - 공식 단가 줄은 그대로 "모른다"(비용도 모른다)이고, AA 의 참고 가격은 따로 출처 링크와 함께 나온다."""
    entry = _aa_entry({"price": None, "status": "active", "unverified": ["price"],
                       "reference_price": {"input": 1.25, "cached_input": None, "output": 2.5, **_AA}})
    facts, ref = call_js(tmp_path, [["catalogFacts", [entry, "test-model-a"]], ["referencePriceFacts", [entry, "test-model-a"]]], MODELS)
    assert facts["price"] == "Price unknown — cost shows as Unknown"
    assert ref == {"kind": "reference", "label": "Artificial Analysis", "url": "https://artificialanalysis.ai/", "asOf": "2026-10-28",
                   "model": "Test Model A", "text": "$1.25 in · $2.50 out per 1M tokens"}


def test_a_price_mismatch_is_flagged_with_its_source_and_a_match_draws_nothing(tmp_path):
    check = {"input": 5.0, "output": 25.0, **_AA, "official": {"input": 4.0, "output": 20.0},
             "diff_pct": {"input": 25.0, "output": 25.0}, "threshold_pct": 10.0, "mismatch": True, "fields": ["input", "output"]}
    flagged = _aa_entry({"price": {"input": 4.0, "cached_input": None, "output": 20.0}, "status": "active", "price_check": check})
    agreed = _aa_entry({"price": {"input": 4.0, "cached_input": None, "output": 20.0}, "status": "active",
                        "price_check": {**check, "mismatch": False, "fields": []}})
    endless = _aa_entry({"price": {"input": 0, "cached_input": None, "output": 0}, "status": "active",
                         "price_check": {**check, "diff_pct": {"input": None, "output": None}}})
    got = call_js(tmp_path, [["referencePriceFacts", [flagged, None]], ["referencePriceFacts", [agreed, None]],
                             ["referencePriceFacts", [endless, None]], ["catalogFacts", [flagged, None]]], MODELS)
    assert got[0] == {"kind": "mismatch", "label": "Artificial Analysis", "url": "https://artificialanalysis.ai/", "asOf": "2026-10-28",
                      "model": "Test Model A", "text": "$5.00 in · $25.00 out per 1M tokens", "gap": "25%"}
    assert got[1] is None and got[2]["gap"] == ""
    assert got[3]["price"] == "$4.00 in · $20.00 out per 1M tokens"                    # 공식 단가 줄은 공식 단가 그대로다


def test_a_row_not_billed_per_token_never_draws_artificial_analysis_numbers(tmp_path):
    """구독 · 로컬 행은 AA 칸이 실려 와도(옛 서버 · 잘못된 응답) 그리지 않는다 - 출처가 다른 칸 · 링크가 아닌 주소도 쓰지 않는다."""
    combo = {"price": None, "status": "active", "reference_price": {"input": 1.0, "output": 2.0, **_AA}}
    other = {"price": None, "status": "active", "reference_price": {"input": 1.0, "output": 2.0, **_AA, "source": "somewhere-else"}}
    odd_url = {"price": None, "status": "active", "reference_price": {"input": 1.0, "output": 2.0, **_AA, "source_url": "javascript:alert(1)"}}
    got = call_js(tmp_path, [["referencePriceFacts", [_aa_entry(combo, metered=False, auth="subscription"), None]],
                             ["referencePriceFacts", [_aa_entry(combo, metered=False, auth="none"), None]],
                             ["referencePriceFacts", [_aa_entry(other), None]],
                             ["referencePriceFacts", [_aa_entry(odd_url), None]]], MODELS)
    assert got[:3] == [None, None, None]
    assert got[3]["url"] == "https://artificialanalysis.ai/"


def test_a_subscription_row_shows_its_billing_alone_and_an_unpriced_model_says_unknown(tmp_path):
    from backend import storage

    rows = {r["id"]: r for r in storage.list_models()}
    facts, mark = call_js(tmp_path, _facts_for(rows["claude-code"], "claude-sonnet-5-5"), MODELS)
    assert mark == "" and facts["billing"] == "Subscription" and facts["metered"] is False
    assert "unattended" not in facts                                # 카탈로그의 `unattended_ok` 는 남고 화면의 표지만 걷었다
    assert facts["endpoint"] is None
    # 단가가 없는 종량 모델은 지어낸 숫자 대신 모른다고 말한다
    unpriced = json.loads(json.dumps(rows["claude-code-deepseek-anthropic"]))
    unpriced["catalog"]["combos"]["deepseek-flash"].pop("price", None)
    facts = call_js(tmp_path, [["catalogFacts", [unpriced, "deepseek-flash"]]], MODELS)[0]
    assert facts["price"] == "Price unknown — cost shows as Unknown"
    # 카탈로그 칸이 없는 사용자 행은 아무것도 내지 않는다
    nothing, = call_js(tmp_path, [["catalogFacts", [{"id": "mine", "interface": "cli"}, None]]], MODELS)
    assert nothing is None


@pytest.mark.parametrize("rid,billing", [("claude-code", "Subscription"), ("codex", "Subscription"), ("grok-cli", "Subscription"),
                                         ("antigravity", "Subscription"), ("hermes-acp", ""), ("opencode-acp", ""), ("qwen-local", "Local")])
def test_a_row_not_billed_per_token_draws_no_price_line_even_if_a_price_arrives(tmp_path, rid, billing):
    """구독 · 에이전트가 고르는 모델 · 로컬 행은 단가 줄을 아예 그리지 않는다 - 0 원 · unknown · 자리 표시 없이. 서버가 그 행의 조합 보기에서 단가 칸을 빼고
    (`model_catalog.public_view`), 화면도 스스로 지킨다: 옛 서버처럼 단가와 `unverified: price` 가 실려 와도 그리지 않는다.
    에이전트의 설정이 모델을 고르는 행(Hermes · OpenCode)은 어떻게 과금되는지 카탈로그가 모르므로 `Local` 이라고도 하지 않는다."""
    from backend import storage

    row = json.loads(json.dumps({r["id"]: r for r in storage.list_models()}[rid]))
    assert row["catalog"]["metered"] is not True
    names = list(row["catalog"]["combos"])
    shown = call_js(tmp_path, [["catalogFacts", [row, name]] for name in names], MODELS)
    for name, facts in zip(names, shown):
        assert facts["price"] == "" and "price" not in facts["unverified"] and facts["billing"] == billing, (rid, name)
    stale = json.loads(json.dumps(row))
    stale["catalog"]["combos"][names[0]].update(price={"input": 0, "cached_input": None, "output": 0}, unverified=["price", "efforts"])
    facts, = call_js(tmp_path, [["catalogFacts", [stale, names[0]]]], MODELS)
    assert facts["price"] == "" and facts["unverified"] == ["efforts"]


def test_a_metered_row_keeps_its_price_line_and_a_marker_reads_as_unknown(tmp_path):
    from backend import storage

    rows = {r["id"]: r for r in storage.list_models()}
    grok, fugu = call_js(tmp_path, [["catalogFacts", [rows["grok-api"], "grok-4.3"]], ["catalogFacts", [rows["sakana-api"], "fugu"]]], MODELS)
    assert grok["price"] == "$1.25 in · $0.20 cached · $2.50 out per 1M tokens"        # 맨 위(짧은 프롬프트) 단가 - 공식 페이지로 다시 확인했다
    assert fugu["metered"] is True and fugu["price"] == "Price unknown — cost shows as Unknown"   # 라우터가 고른 밑 모델의 단가 - 비용은 모른다


def test_a_form_counts_as_touched_only_when_a_field_holds_something(tmp_path):
    """Studio 의 Back · Studio · Close 가 제공 끝점 폼을 떠나기 전에 묻는 근거(D532) - 칸에 적은 것이 있을 때만 묻는다.
    하네스 고르기 · 빈 모델 줄 · 빈칸뿐인 글은 잃을 것이 아니라 묻지 않는다. 시험의 빈 폼은 JS 의 `emptyForm` 과 같은 모양이다."""
    blank_model = {"model": "", "label": "", "context": "", "input": "", "cached_input": "", "output": ""}
    empty = {"harness": "claude-code", "label": "", "id": "", "idTouched": False, "base_url": "", "api_key_env": "", "models": [blank_model]}
    cases = [
        (empty, False),
        ({**empty, "harness": "other-harness"}, False),
        ({**empty, "models": [blank_model, blank_model]}, False),
        ({**empty, "label": "   "}, False),
        ({**empty, "idTouched": True}, False),
        ({**empty, "label": "My gateway"}, True),
        ({**empty, "id": "my-gateway"}, True),
        ({**empty, "base_url": "https://gw.example.com/anthropic"}, True),
        ({**empty, "api_key_env": "GW_API_KEY"}, True),
        ({**empty, "models": [{**blank_model, "model": "gw-large"}]}, True),
        ({**empty, "models": [blank_model, {**blank_model, "output": "3"}]}, True),
        (form(), True),
    ]
    got = call_js(tmp_path, [["emptyForm", ["claude-code"]]] + [["formTouched", [f]] for f, _ in cases])
    assert got[0] == empty
    assert got[1:] == [want for _, want in cases]
