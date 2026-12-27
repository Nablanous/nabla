"""등록 에이전트 전량·실측/추정/미상 분리·공식 Antigravity 한도 검증."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import roster, storage, usage, usage_ledger
from backend.executor.adapters import antigravity_cli
from backend.executor.adapters.cli_common import ProcResult

from _optional import has

#: 설계 어시스턴트(Del)가 있는 설치에서만 사용량 목록 끝에 그 행이 붙는다 - 공개판(Del 없음)에는 없다(D663)
DEL_ROW = ["del"] if has("backend.del_assistant") else []

@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("NABLA_USAGE_HISTORY_ROOT", raising=False)
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(usage_ledger, "_cache", {})
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "antigravity_account", lambda: {"status": "no_data"})
    for name in ("claude", "codex", "kimi", "grok", "antigravity"):
        monkeypatch.setattr(usage, name + "_usage", lambda force=False: {"status": "no_data", "windows": []})
    return tmp_path


def write_run(root, entries):
    path = root / "runs" / "2026-01-01" / "run_a" / "run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": "a", "timestamp": date.today().isoformat(),
                               "node_executions": entries}), encoding="utf-8")


def agent(ident, model="grok-cli", runtime="cli"):
    return {"id": ident, "name": ident.title(), "runtime": runtime, "engine": {"model_id": model}}


def test_all_roster_agents_and_unknown_tokens(isolated, monkeypatch, unsealed_usage_snapshot):
    docs = [agent("grok"), agent("hermes", "hermes"), agent("my-api", "custom", "openai_compat")]
    monkeypatch.setattr(roster, "list_agents", lambda: docs)
    write_run(isolated, [{"agent_id": "grok", "model": "grok-cli", "tokens": {}, "seconds": 2}])
    out = usage.snapshot()
    assert [row["id"] for row in out["agents"]] == [doc["id"] for doc in docs] + DEL_ROW
    first = out["agents"][0]
    assert first["local"]["today"]["tokens_total"] is None
    assert first["local"]["today"]["unknown_calls"] == 1
    assert first["quota"]["remaining_percent"] is None
    assert out["agents"][2]["provider_id"] is None
    assert out["agents"][1]["local"]["total"]["cost_usd"] is None


def test_measurements_do_not_sum_unknown_as_zero(isolated):
    write_run(isolated, [
        {"agent_id": "a", "model": "m", "tokens": {"input": 10, "output": 5}},
        {"agent_id": "a", "model": "m", "tokens": {"total": 8}, "tokens_estimated": True},
        {"agent_id": "a", "model": "m", "tokens": {}},
        {"agent_id": "a", "model": "m", "tokens": {"input": None, "output": None, "total": None}},
    ])
    total = usage_ledger.aggregate([agent("a", "m")])["by_agent"]["a"]["total"]
    assert (total["calls"], total["measured_tokens"], total["estimated_tokens"], total["unknown_calls"]) == (4, 15, 8, 2)
    assert total["cost_usd"] is None


def test_legacy_model_usage_is_not_duplicated_between_agents(isolated):
    write_run(isolated, [{"model": "shared", "tokens": {"total": 42}}])
    result = usage_ledger.aggregate([agent("a", "shared"), agent("b", "shared")])
    assert result["by_agent"] == {}
    assert result["by_model"]["shared"]["total"]["measured_tokens"] == 42


def test_ledger_refreshes_changed_runs_and_removes_deleted_records(isolated):
    write_run(isolated, [{"agent_id": "a", "model": "m", "tokens": {"total": 10}}])
    assert usage_ledger.aggregate([])["by_agent"]["a"]["total"]["tokens_total"] == 10
    write_run(isolated, [{"agent_id": "a", "model": "m", "tokens": {"total": 200}}])
    assert usage_ledger.aggregate([])["by_agent"]["a"]["total"]["tokens_total"] == 200
    next((isolated / "runs").rglob("run.json")).unlink()
    assert usage_ledger.aggregate([])["by_agent"] == {}


def test_cached_only_never_calls_provider(isolated, monkeypatch, unsealed_usage_snapshot):
    monkeypatch.setattr(roster, "list_agents", lambda: [agent("grok")])
    def forbidden(*args, **kwargs):
        pytest.fail("Chat attempted a remote usage query")
    for name in usage._TTL:
        from backend import usage_sources
        monkeypatch.setattr(usage_sources if name in ("cursor", "gemini") else usage, name + "_usage", forbidden)
    out = usage.snapshot(cached_only=True)
    assert out["agents"][0]["quota"]["known"] is False


@pytest.mark.parametrize("cached_only,disabled", [(True, False), (False, True)])
def test_cached_snapshot_and_disabled_agents_never_run_devin_auth_status(
        isolated, monkeypatch, unsealed_usage_snapshot, cached_only, disabled):
    from backend import agent_identity

    a = {**agent("devin", "devin"), "enabled": not disabled, "engine": {"command": "devin"}}
    monkeypatch.setattr(roster, "list_agents", lambda: [a])
    monkeypatch.setattr(usage, "_identity_sources", lambda: {"devin": isolated / "credentials.toml"})
    monkeypatch.setattr(agent_identity, "_status_cache", {})
    calls = []
    monkeypatch.setattr(agent_identity, "run_sync", lambda *a, **kw: calls.append(a))
    out = usage.snapshot(cached_only=cached_only)
    assert calls == []
    assert out["agents"][0]["email"] is None
    assert out["agents"][0]["identity_kind"] == "unknown"


def test_quota_freshness_and_unknown_windows():
    old = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
    stale = usage._quota({"status": "ok", "as_of": old, "windows": [{"percent": 97}]})
    assert stale["remaining_percent"] == 3 and stale["fresh"] is False
    assert usage._quota({"status": "ok", "as_of": usage._now_iso(), "windows": [{"percent": None}]})["known"] is False


def test_api_subscription_quotas_are_separate():
    api = agent("api", "claude-code", "anthropic")
    assert usage._provider_id(api, {}) is None


def test_antigravity_official_quota_parser(monkeypatch):
    monkeypatch.setattr(usage, "_fetch_antigravity_quota", lambda: {
        "status": "SUCCESS", "num_turns": 0, "command": {"name": "usage", "data": {"groups": [
            {"name": "Gemini Models", "buckets": [
                {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": .75, "reset_time": "2026-09-14T00:00:00Z"},
                {"id": "bad", "remaining_fraction": None},
            ]},
            {"name": "Claude and GPT models", "buckets": [
                {"id": "3p-5h", "window": "5h", "remaining_fraction": 0},
            ]},
        ]}}})
    account = usage.antigravity_account()
    assert account["status"] == "ok"
    assert [(window["label"], window["percent"]) for window in account["windows"]] == [("Weekly · Gemini", 25), ("5h · Claude and GPT", 100)]
    assert account["windows"][0]["scope_families"] == ["gemini"]
    assert account["windows"][1]["scope_families"] == ["claude", "gpt"]


def test_antigravity_quota_failure_never_exposes_credentials(monkeypatch):
    def boom():
        raise ValueError("Bearer secret-test-only")
    monkeypatch.setattr(usage, "_fetch_antigravity_quota", boom)
    result = usage.antigravity_account()
    assert result["status"] == "error"
    assert "secret-test-only" not in json.dumps(result)


@pytest.mark.parametrize("payload,expected,estimated", [
    ({"input_tokens": 100, "output_tokens": 30, "thinking_tokens": 10, "cache_read_tokens": 80, "total_tokens": 130}, 130, False),
    ({"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}, 0, False),
    ({"input_tokens": None, "output_tokens": None}, None, True),
])
def test_antigravity_adapter_reads_actual_tokens(tmp_path, monkeypatch, payload, expected, estimated):
    async def run(args, **kwargs):
        assert args[args.index("--output-format") + 1] == "json"
        return ProcResult(0, json.dumps({"status": "SUCCESS", "response": "Answer", "conversation_id": "conv",
                                         "usage": payload}), "", .1, False)
    monkeypatch.setattr(antigravity_cli, "run_cli", run)
    adapter = antigravity_cli.AntigravityCLIAdapter({"id": "antigravity", "command": "agy"})
    result = asyncio.run(adapter.call("question", {"harness_mode": "inherit"}, tmp_path))
    assert result.ok and result.text == "Answer" and result.session_token == "conv"
    assert result.tokens.get("total") == expected and result.tokens_estimated is estimated


def test_grok_missing_tokens_do_not_become_measured_zero(tmp_path, monkeypatch):
    log = tmp_path / "unified.jsonl"
    log.write_text(json.dumps({"ts": usage._now_iso(), "msg": "shell.turn.inference_done", "ctx": {}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_grok_log_paths", lambda: [log])
    result = usage.grok_usage()
    assert result["requests_today"] == 1
    assert result["tokens_today"] is None and result["unknown_token_calls_today"] == 1
    assert result["quota_known"] is False and result["resets_at"] is None


def test_history_read_only_deduplicated_and_platform_view(isolated, monkeypatch):
    history = isolated / "history"
    write_run(history, [{"agent_id": "a", "model": "m", "tokens": {"total": 999}}])
    historical = next((history / "runs").rglob("run.json"))
    original = historical.read_bytes()
    monkeypatch.setenv("NABLA_USAGE_HISTORY_ROOT", str(history))
    assert usage_ledger.aggregate([])["by_model"]["m"]["total"]["tokens_total"] == 999
    write_run(isolated, [{"agent_id": "a", "model": "m", "tokens": {"total": 20}}])
    primary = next((isolated / "runs").rglob("run.json"))
    doc = json.loads(primary.read_text(encoding="utf-8"))
    doc["platform_agent"] = "nabla"
    primary.write_text(json.dumps(doc), encoding="utf-8")
    result = usage_ledger.aggregate([])
    assert result["by_model"]["m"]["total"]["tokens_total"] == 20
    # 옛 Nabla 어시스턴트의 run 은 Del 로 센다(D136) — 기록 파일은 그대로다
    assert result["by_agent"]["del"]["total"]["tokens_total"] == 20
    assert "nabla" not in result["by_agent"]
    assert result["by_agent"]["a"]["total"]["tokens_total"] == 20
    assert historical.read_bytes() == original


def test_mock_tokens_are_excluded(isolated):
    write_run(isolated, [{"agent_id": "a", "model": "m", "tokens": {"total": 100}}])
    path = next((isolated / "runs").rglob("run.json"))
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["mock_run"] = True
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert usage_ledger.aggregate([])["by_model"] == {}


def test_missing_provider_percent_is_unknown():
    assert usage._claude_window({"kind": "weekly_all"})["percent"] is None
    assert usage._codex_window("primary", {})["percent"] is None


def test_visible_text_estimates_never_become_measured_or_billed(isolated):
    write_run(isolated, [{"agent_id": "hermes", "model": "hermes", "tokens": {},
                          "prompt_composed": "abcdefgh", "output_raw": "abcd"}])
    total = usage_ledger.aggregate([])["by_agent"]["hermes"]["total"]
    assert total["measured_tokens"] == 0
    assert total["estimated_tokens"] == 3 and total["text_estimated_calls"] == 1
    assert total["cost_usd"] is None and total["unknown_calls"] == 0


@pytest.mark.parametrize("label,family", [("Fable", "claude-fable"), ("Sonnet", "claude-sonnet"),
                                          ("Claude Opus 5", "claude-opus"), ("Haiku", "claude-haiku")])
def test_claude_display_scope_maps_to_cli_model_family(label, family):
    window = usage._claude_window({"kind": "weekly_scoped", "percent": 100,
                                   "scope": {"model": {"display_name": label}}})
    assert window["scope_model"] == label
    assert window["scope_families"] == [family]


def test_elapsed_reset_is_not_fresh_exhausted_quota():
    now = datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc)
    provider = {"status": "ok", "as_of": now.isoformat(),
                "windows": [{"percent": 100, "resets_at": now.isoformat()}]}
    quota = usage._quota(provider, now=now)
    assert quota["windows"] == [] and quota["expired_window_count"] == 1
    assert not quota["known"] and not quota["fresh"] and quota["remaining_percent"] is None
    assert provider["windows"][0]["percent"] == 100  # 원본 공급자 관측값은 보존한다


@pytest.mark.parametrize("mode,source,remaining", [("isolated", None, 3), ("inherit", None, 3),
                                                   ("inherit", "cli", 80)])
def test_snapshot_quota_uses_the_actual_default_model(isolated, monkeypatch, unsealed_usage_snapshot, mode, source, remaining):
    doc = agent("my-claude", "claude-code")
    doc.update(harness_mode=mode, transport="headless", provenance={"source": "form"})
    if source:
        doc["engine"]["model_source"] = source
    monkeypatch.setattr(roster, "list_agents", lambda: [doc])
    entry = {"id": "claude-code", "interface": "cli", "command": "claude", "cli_model": "claude-fable-5-1",
             "default_submodel": "claude-fable-5-1"}
    monkeypatch.setattr(usage, "_catalog", lambda: {"claude-code": entry})
    monkeypatch.setattr(usage, "_cache", {"claude": (0, {"status": "ok", "as_of": usage._now_iso(), "windows": [
        {"id": "session", "percent": 10}, {"id": "weekly_all", "percent": 20},
        {"id": "weekly_scoped", "percent": 97, "scope_families": ["claude-fable"]}]})})
    quota = usage.snapshot(cached_only=True)["agents"][0]["quota"]
    assert quota["remaining_percent"] == remaining and quota["fresh"]
    assert ("weekly_scoped" in [w["id"] for w in quota["windows"]]) is (remaining == 3)


def test_broken_manifest_does_not_break_the_usage_snapshot(isolated, monkeypatch, unsealed_usage_snapshot):
    broken, good = agent("broken", "claude-code"), agent("good", "claude-code")
    broken["harness"] = "invalid manifest"
    monkeypatch.setattr(roster, "list_agents", lambda: [broken, good])
    result = usage.snapshot(cached_only=True)
    assert [row["id"] for row in result["agents"]] == ["broken", "good", *DEL_ROW]


def test_elapsed_window_does_not_hide_live_weekly_quota():
    now = datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc)
    provider = {"status": "ok", "as_of": now.isoformat(), "windows": [
        {"id": "session", "percent": 100, "resets_at": (now - timedelta(seconds=1)).isoformat()},
        {"id": "weekly", "percent": 20, "resets_at": (now + timedelta(days=1)).isoformat()},
    ]}
    quota = usage._quota(provider, now=now)
    assert quota["known"] and quota["fresh"] and quota["remaining_percent"] == 80
    assert [window["id"] for window in quota["windows"]] == ["weekly"]
