"""공급자 사용량·레이트리밋 한도 초과(`usage_limited`) 분류 및 종단 상태 전파 검증."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from backend import harness_probe as hp
from backend import roster, roster_api, storage
from backend.executor.adapters.cli_common import ProcResult
from backend.usage_limit import (
    USAGE_LIMITED_LABEL_EN,
    USAGE_LIMITED_LABEL_KO,
    USAGE_LIMITED_STATUS,
    classify_usage_limit,
    is_usage_limit_error,
    parse_reset_time,
    redact_secrets,
    run_usage_limit,
)


PROVIDER_USAGE_LIMIT_MESSAGES = [
    # HTTP 429 / generic rate & usage limits
    "HTTP 429: Too Many Requests",
    "api 429: rate limit exceeded",
    "You've hit your usage limit. Please try again later.",
    "Rate limit reached for gpt-5 in organization org-123",
    "rate_limit_error: Number of request tokens has exceeded your per-minute rate limit",
    # Claude 5-hour / weekly limit messages
    "Claude AI usage limit reached|1760454000",
    "You've reached your 5-hour usage limit. Resets at 3:00 PM.",
    "You have hit your weekly usage limit. Resets 2026-10-18T00:00:00Z.",
    "5시간 사용 한도에 도달했습니다.",
    "주간 한도를 초과했습니다.",
    # Hermes backoff state
    "Hermes backoff until 2026-10-14T16:00:00Z due to provider rate limit",
    "rate limit backoff active (retry in 10m)",
    # Codex / OpenAI quota
    "You exceeded your current quota, please check your plan and billing details.",
    "insufficient_quota: billing quota exceeded",
    # Gemini quota / RESOURCE_EXHAUSTED
    "RESOURCE_EXHAUSTED: Resource has been exhausted (e.g. check quota).",
    "TerminalQuotaError: You have exhausted your capacity on this model. Your quota will reset after 1h30m.",
    "Quota exceeded for quota metric 'GenerateContent input token count per minute'",
]

GENERIC_NON_LIMIT_ERRORS = [
    "Invalid API key · Please run /login",
    "api 401: Unauthorized",
    "api 403: Forbidden",
    "Insufficient permissions for this operation",
    "exit code 1: error at line 1429",
    "context window exhausted",
    "max retries exhausted",
    "adapter: [WinError 206] The filename or extension is too long",
    "codex: no final message produced",
    "SyntaxError: unexpected token in JSON at position 429",
    "timeout",
    "",
    None,
]


@pytest.mark.parametrize("msg", PROVIDER_USAGE_LIMIT_MESSAGES)
def test_classify_usage_limit_recognizes_each_provider_pattern(msg):
    info = classify_usage_limit(msg)
    assert info is not None, f"Expected usage_limited classification for: {msg!r}"
    assert info["status"] == USAGE_LIMITED_STATUS
    assert info["label"] == USAGE_LIMITED_LABEL_KO
    assert info["label_en"] == USAGE_LIMITED_LABEL_EN
    assert is_usage_limit_error(msg) is True


@pytest.mark.parametrize("msg", GENERIC_NON_LIMIT_ERRORS)
def test_generic_and_auth_errors_remain_generic_errors(msg):
    assert classify_usage_limit(msg) is None
    assert is_usage_limit_error(msg) is False


def test_hermes_backoff_state_map_is_classified_as_usage_limited():
    state = {"backoff_until": "2026-10-14T17:30:00Z", "last_error": "Hermes backoff"}
    info = classify_usage_limit(state, email="hermes-user@example.com")
    assert info is not None
    assert info["status"] == USAGE_LIMITED_STATUS
    assert info["resets_at"] == "2026-10-14T17:30:00+00:00"
    assert info["email"] == "hermes-user@example.com"


def test_parse_reset_time_handles_epoch_iso_relative_and_unknown():
    fixed_now = datetime(2026, 10, 14, 12, 0, 0, tzinfo=timezone.utc)

    # Claude pipe epoch
    res_epoch = classify_usage_limit("Claude AI usage limit reached|1760454000", now=fixed_now)
    assert res_epoch is not None
    assert res_epoch["resets_at"] == datetime.fromtimestamp(1760454000, tz=timezone.utc).isoformat()

    # ISO-8601 timestamp
    res_iso = classify_usage_limit("Usage limit exceeded. Resets at 2026-10-14T15:45:00Z", now=fixed_now)
    assert res_iso is not None
    assert res_iso["resets_at"] == "2026-10-14T15:45:00+00:00"

    # Relative duration
    res_rel = classify_usage_limit("RESOURCE_EXHAUSTED: Quota will reset after 1h 30m.", now=fixed_now)
    assert res_rel is not None
    assert res_rel["resets_at"] == "2026-10-14T13:30:00+00:00"

    # Unknown / unparseable reset time omits resets_at (sets None)
    res_unknown = classify_usage_limit("HTTP 429: Too Many Requests", now=fixed_now)
    assert res_unknown is not None
    assert res_unknown["resets_at"] is None
    assert parse_reset_time("HTTP 429: Too Many Requests", now=fixed_now) is None


def _use_local_zone(monkeypatch, zone):
    local = ZoneInfo(zone)

    def offset_at(at):
        wall = at.astimezone(local) if at.tzinfo else at.replace(tzinfo=local)
        return timezone(wall.utcoffset())

    monkeypatch.setattr("backend.usage_limit._local_timezone", offset_at, raising=False)


@pytest.mark.parametrize("zone", ["Asia/Seoul", "America/New_York", "UTC"])
@pytest.mark.parametrize("message, expected", [
    ("You’ve hit your usage limit for gpt-6.3-astra. Switch to another model now, or try again at "
     "Jan 8th, 2027 10:25 AM.", datetime(2027, 1, 8, 10, 25)),
    ("You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
     "https://chatgpt.com/settings/usage to purchase more credits or try again at 7:20 PM.",
     datetime(2027, 1, 1, 19, 20)),
    ("You’ve hit your usage limit. Upgrade to Plus to continue using Codex "
     "(https://chatgpt.com/explore/plus), or try again at Jan 8th, 2027 10:25 AM.",
     datetime(2027, 1, 8, 10, 25)),
    ("You’ve hit your usage limit. To get more access now, send a request to your admin or try again "
     "at 7:20 PM.", datetime(2027, 1, 1, 19, 20)),
    ("You’ve hit your usage limit. Visit https://chatgpt.com/settings/usage to purchase more credits "
     "or try again at Jan 8th, 2027 10:25 AM.", datetime(2027, 1, 8, 10, 25)),
    ("You’ve hit your usage limit. Try again at 7:20 PM.", datetime(2027, 1, 1, 19, 20)),
    ("You’ve hit your usage limit. Try again at Jul 8th, 2027 10:25 AM.", datetime(2027, 7, 8, 10, 25)),
])
def test_codex_local_reset(monkeypatch, zone, message, expected):
    _use_local_zone(monkeypatch, zone)
    now = datetime(2027, 1, 1, 1, tzinfo=timezone.utc)
    info = classify_usage_limit(message, provider="codex", now=now)
    assert info["resets_at"] == expected.replace(tzinfo=ZoneInfo(zone)).isoformat()


def test_codex_sentence_is_not_called_claude():
    for message in ("You’ve hit your usage limit. Try again at 7:20 PM.",
                    "You’ve hit your usage limit for gpt-6.3-astra. Switch to another model now, or try again at "
                    "Jan 8th, 2027 10:25 AM."):
        assert classify_usage_limit(message)["provider"] == "generic"
    message = "You’ve hit your usage limit. Visit https://chatgpt.com/settings/usage or try again at 7:20 PM."
    assert classify_usage_limit(message)["provider"] == "codex"


@pytest.mark.parametrize("year", ["0001", "1960", "9999"])
def test_a_year_the_pc_cannot_convert_does_not_raise(year):
    message = f"You’ve hit your usage limit. Try again at Dec 31st, {year} 11:25 PM."
    assert parse_reset_time(message).startswith(f"{year}-12-31T23:25:00")


def test_local_reset_rollover_and_explicit_times(monkeypatch):
    _use_local_zone(monkeypatch, "America/New_York")
    now = datetime(2027, 3, 14, 4, tzinfo=timezone.utc)  # 뉴욕은 서머타임 시작 전날 밤
    assert parse_reset_time("resets 7:20 PM", now=now) == "2027-03-14T19:20:00-04:00"
    assert parse_reset_time("resets 7:20 PM UTC", now=now) == "2027-03-14T19:20:00+00:00"
    assert parse_reset_time("resets Mar 14 at 7:20 PM KST", now=now) == "2027-03-14T19:20:00+09:00"
    assert parse_reset_time("resets 2027-03-14T19:20:00", now=now) == "2027-03-14T19:20:00+00:00"
    assert parse_reset_time("resets in 2h 30m", now=now) == "2027-03-14T06:30:00+00:00"


@pytest.mark.parametrize("message, kind, reset", [
    ("You've hit your session limit · resets 2pm (Asia/Seoul)", "five_hour_limit", "2027-01-01T14:00:00+09:00"),
    ("You've hit your Opus limit · resets Jan 3, 10pm (Asia/Seoul)", "weekly_limit", "2027-01-03T22:00:00+09:00"),
    ("You've hit your Sonnet limit · resets Jan 3 at 10pm (Asia/Seoul)", "weekly_limit", "2027-01-03T22:00:00+09:00"),
    ("You've hit your Fable limit · resets Jan 3, 10pm (Asia/Seoul)", "weekly_limit", "2027-01-03T22:00:00+09:00"),
    ("You've reached your Fable limit for this week", "weekly_limit", None),
    ("You've hit your monthly spend limit", "usage_limit", None),
    ("You’ve reached your Haiku limit", "weekly_limit", None),
    ("You have hit your Mythos limit", "weekly_limit", None),
    ("You have reached your Nova Max limit for this week", "weekly_limit", None),
    ("You’ve hit your Nova limit · resets 2pm (Asia/Seoul)", "weekly_limit", "2027-01-01T14:00:00+09:00"),
])
def test_claude_plan_limit_sentences(message, kind, reset):
    info = classify_usage_limit(message, now=datetime(2027, 1, 1, 1, tzinfo=timezone.utc))
    assert info is not None
    assert (info["provider"], info["kind"], info["resets_at"]) == ("claude", kind, reset)


@pytest.mark.parametrize("message", [
    "You hit your spend cap set in your workspace. Increase your spend cap to continue.",
    "You hit your spend cap set by the owner of your workspace.",
])
def test_codex_workspace_spend_cap(message):
    info = classify_usage_limit(message, now=datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert info is not None
    assert (info["provider"], info["kind"]) == ("codex", "usage_limit")


@pytest.mark.parametrize("message", [
    "You've reached your context window limit",
    "You've hit your breakpoint limit while debugging the session",
    "You've hit your file size limit",
    "You've hit your Nova Max limit",
    "You've hit your Nova limit while debugging · resets 2pm",
    "recursion limit reached",
    "api: spend limit reached (daily cap)",
])
def test_non_plan_limit_sentences(message):
    assert classify_usage_limit(message, now=datetime(2027, 1, 1, tzinfo=timezone.utc)) is None


def test_connected_account_email_is_included_when_known_and_omitted_when_unknown():
    with_email = classify_usage_limit("You've hit your usage limit.", email="dev@example.com")
    assert with_email is not None
    assert with_email["email"] == "dev@example.com"

    without_email = classify_usage_limit("You've hit your usage limit.")
    assert without_email is not None
    assert without_email.get("email") is None


def test_secrets_are_redacted_and_never_logged(caplog):
    # 공급자 꼴 값은 머리와 몸을 다른 리터럴에 두고 런타임에 잇는다 - 바이트는 같다. 몸은 영숫자만이다(`usage_limit` 의 `gh[pousr]_` 꼴이
    # 영숫자 몸만 가린다). 시험 목록과 메시지가 같은 값을 쓰도록 한 자리에서 짓는다
    anthropic = "sk-ant-api03-" + "secretTokenValue1234567890abcdef"
    bearer = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secretPayload"
    google = "AIza" + "SyDa1234567890abcdefghijklmnopqrstuvw"
    github = "ghp_" + "1234567890abcdefghijklmnopqrstuvwxyz"
    api_key = "superSecretApiKeyValue987654321"
    raw_secret_tokens = [anthropic, bearer, google, github, api_key]
    msg = (
        f"HTTP 429 rate limit exceeded for key {anthropic} "
        f"auth={bearer} "
        f"google={google} "
        f"gh={github} "
        f"api_key={api_key}"
    )
    with caplog.at_level(logging.DEBUG):
        info = classify_usage_limit(msg)
        redacted = redact_secrets(msg)

    assert info is not None
    for secret in raw_secret_tokens:
        assert secret not in info["message"]
        assert secret not in redacted
        assert secret not in caplog.text
    assert "[REDACTED]" in info["message"]


def test_run_usage_limit_distinguishes_usage_limited_runs_from_generic_failed_runs():
    ul_run = {
        "run_id": "run-ul-1",
        "status": "failed",
        "nodes": {
            "n1": {
                "status": "failed",
                "error": "Claude AI usage limit reached|1760454000",
            }
        },
        "events": [],
    }
    info = run_usage_limit(ul_run)
    assert info is not None
    assert info["status"] == USAGE_LIMITED_STATUS
    assert info["resets_at"] is not None

    generic_run = {
        "run_id": "run-err-1",
        "status": "failed",
        "nodes": {
            "n1": {
                "status": "failed",
                "error": "exit code 1: segmentation fault",
            }
        },
        "events": [],
    }
    assert run_usage_limit(generic_run) is None

    completed_run = {
        "run_id": "run-ok-1",
        "status": "completed",
        "nodes": {"n1": {"status": "completed", "error": None}},
    }
    assert run_usage_limit(completed_run) is None


@pytest.fixture
def isolated_registry(tmp_path, monkeypatch):
    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "souls").mkdir()
    (rd / "models.json").write_text(json.dumps([
        {"id": "claude-code", "interface": "cli", "command": "claude", "agentic": True},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    from contextlib import contextmanager

    @contextmanager
    def _ws(label="probe"):
        d = tmp_path / f"ws-{label}"
        d.mkdir(exist_ok=True)
        yield d

    monkeypatch.setattr(hp.isolation, "scratch_workspace", _ws)
    monkeypatch.setattr(hp.harness_catalog, "installed_path", lambda c: f"/bin/{c}")
    return rd


async def test_probe_and_agent_status_propagate_usage_limited_and_email(isolated_registry, monkeypatch):
    doc = {
        "id": "claude-agent",
        "name": "Claude Agent",
        "runtime": "cli",
        "engine": {"model_id": "claude-code"},
        "capabilities": {},
        "source": "user",
    }
    roster.save_agent(doc)

    async def fake_run_cli(args, **kwargs):
        if "--version" in args:
            return ProcResult(0, "claude 1.0.0", "", 0.05)
        return ProcResult(1, "", "Claude AI usage limit reached|1760454000", 0.2)

    monkeypatch.setattr(hp, "run_cli", fake_run_cli)
    monkeypatch.setattr(
        "backend.usage.agent_identity",
        lambda agent_doc, cat_by_id=None: {"source": "claude", "email": "limit-user@example.com"},
    )

    res = await hp.probe_agent_async("claude-agent")
    assert res["ok"] is False
    assert res["status"] == USAGE_LIMITED_STATUS
    assert res["usage_limit"]["status"] == USAGE_LIMITED_STATUS
    assert res["usage_limit"]["label"] == USAGE_LIMITED_LABEL_KO
    assert res["usage_limit"]["email"] == "limit-user@example.com"
    assert res["usage_limit"]["resets_at"] is not None

    saved = roster.get_agent("claude-agent")
    assert saved["last_probe"]["status"] == USAGE_LIMITED_STATUS
    assert saved["last_probe"]["usage_limit"]["status"] == USAGE_LIMITED_STATUS
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(roster.schema_path().read_text(encoding="utf-8"))
    jsonschema.validate(saved, schema)

    status_resp = roster_api.agent_status(saved)
    assert status_resp["status"] == USAGE_LIMITED_STATUS
    assert status_resp["usage_limit"]["status"] == USAGE_LIMITED_STATUS
    assert status_resp["usage_limit"]["email"] == "limit-user@example.com"
    assert status_resp["usage_limit"]["resets_at"] is not None


async def test_agent_status_keeps_generic_error_when_probe_fails_without_usage_limit(isolated_registry, monkeypatch):
    doc = {
        "id": "claude-agent",
        "name": "Claude Agent",
        "runtime": "cli",
        "engine": {"model_id": "claude-code"},
        "capabilities": {},
        "source": "user",
    }
    roster.save_agent(doc)

    async def fake_run_cli(args, **kwargs):
        if "--version" in args:
            return ProcResult(0, "claude 1.0.0", "", 0.05)
        return ProcResult(1, "", "exit code 1: unexpected internal crash", 0.2)

    monkeypatch.setattr(hp, "run_cli", fake_run_cli)
    res = await hp.probe_agent_async("claude-agent")
    assert res["ok"] is False
    assert res.get("status") is None
    assert res.get("usage_limit") is None

    saved = roster.get_agent("claude-agent")
    status_resp = roster_api.agent_status(saved)
    assert status_resp.get("status") != USAGE_LIMITED_STATUS
    assert status_resp.get("usage_limit") is None
    assert status_resp["last_probe"]["ok"] is False
    assert status_resp["last_probe"].get("status") is None


def test_agent_status_propagates_usage_limit_from_real_routine_state(isolated_registry, tmp_path, monkeypatch):
    from backend import atomic_io
    from backend.automations import store as auto_store
    from backend.automations.scheduler import finish
    from backend.hermes_import import service

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    doc = {
        "id": "hermes-worker",
        "name": "Hermes Worker",
        "runtime": "cli",
        "engine": {"command": "hermes", "args": ["chat", "-q", "{prompt}"]},
        "capabilities": {},
        "source": "user",
    }
    roster.save_agent(doc)
    monkeypatch.setattr(
        "backend.usage.agent_identity",
        lambda agent_doc, cat_by_id=None: {"source": "hermes", "email": "routine-user@example.com"},
    )

    rid = "hermes-daily-digest"
    routine_defn = {
        "schema": 1,
        "id": rid,
        "kind": "routine",
        "owner": {"agent_id": "hermes-worker"},
        "trigger": service.trigger({"schedule": {"kind": "cron", "expr": "0 6 * * *"}}, timezone_name="UTC"),
        "task": {"template": "Summarize inbox"},
        "notify": {"when": "changed", "channels": ["nabla"]},
        "limits": auto_store.limits(),
        "enabled": True,
        "name": "Daily Digest",
    }
    atomic_io.write_json(auto_store.path("definition", rid), routine_defn)

    failed_run = {
        "run_id": "run-routine-429",
        "status": "failed",
        "node_executions": [
            {
                "node_id": "agent",
                "status": "failed",
                "error": "Hermes exited unsuccessfully: HTTP 429 rate_limit_error; resets at 2026-10-15T18:00:00Z",
            }
        ],
    }
    st, _ = finish(routine_defn, {}, failed_run, "2026-10-15T06:00:00+00:00")
    auto_store.write_state(rid, st)

    status_resp = roster_api.agent_status(roster.get_agent("hermes-worker"))
    assert status_resp["status"] == USAGE_LIMITED_STATUS
    assert status_resp["usage_limit"]["status"] == USAGE_LIMITED_STATUS
    assert status_resp["usage_limit"]["email"] == "routine-user@example.com"
    assert status_resp["usage_limit"]["resets_at"] == "2026-10-15T18:00:00+00:00"

    # A newer successful probe supersedes the older routine failure
    doc_with_newer_probe = {
        **roster.get_agent("hermes-worker"),
        "last_probe": {"ok": True, "at": "2026-10-15T07:00:00+00:00"},
    }
    assert roster_api.agent_status(doc_with_newer_probe).get("usage_limit") is None

    # A subsequent completed routine run clears usage_limit
    ok_run = {
        "run_id": "run-routine-ok",
        "status": "completed",
        "final_output": json.dumps({"report": {"title": "ok", "body": "ok", "links": []}, "state": {}}),
    }
    st_ok, _ = finish(routine_defn, st, ok_run, "2026-10-15T08:00:00+00:00")
    auto_store.write_state(rid, st_ok)
    assert roster_api.agent_status(roster.get_agent("hermes-worker")).get("usage_limit") is None

