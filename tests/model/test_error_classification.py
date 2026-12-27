"""어댑터 오류 문구의 분류 — 쿼터·레이트리밋 · 인증 · 그 밖 (T-3, 2026-09-25 테스트 감사).

`is_quota_error` 는 폴백·재시도 중단의 근거다. 예전 정규식은 맨 낱말(`429`·`insufficient`·`exhausted`·
`credit`)이라 줄 번호·권한 오류·문맥 초과·재시도 소진까지 쿼터로 읽고 **재시도를 건너뛰었다**. 인증 실패는
반대로 쿼터가 아니어서 같은 모델로 한 번 더 불렀다 — 로그인이 만료됐으면 똑같이 실패한다.
"""
from __future__ import annotations

import pytest

from backend.executor.adapters.base import AdapterResult, FEEDBACK_ERROR, is_auth_error, is_no_retry_error, is_quota_error
from backend.executor.failure import is_outage_error

QUOTA = [
    "api 429: Too Many Requests",
    "429 rate limit exceeded",
    "Rate limit reached for gpt-5 in organization",
    "rate_limit_error: Number of request tokens has exceeded your per-minute rate limit",
    "You exceeded your current quota, please check your plan and billing details.",
    "insufficient_quota",
    "Insufficient balance",
    "Your credit balance is too low to access the Anthropic API",
    "Claude AI usage limit reached|1760000000",
    "You've hit your usage limit.",
    "RESOURCE_EXHAUSTED: Resource has been exhausted (e.g. check quota).",
    "api error: Rate limit exceeded (429)",
    "사용량 한도를 초과했습니다",
]
AUTH = [
    "Invalid API key · Please run /login",
    "auth.login_required",
    "403 provider.auth_error",
    "api 403: Forbidden",
    "api 401: Unauthorized",
    "You are not authenticated. Run `grok login`",
    "error getting token source: You are not logged into Antigravity.",
    "Your access token could not be refreshed because your refresh token was already used",
]
OUTAGE = [                                              # 길이 끊겼거나 저쪽 서버가 넘어졌다 — 같은 곳으로 가는 다른 호출도 지금은 같은 답을 듣는다(D851)
    "Connection failed. Try again.",
    "Service unavailable. Try again later.",
    "API Error: Connection error.",
    "API Error: 529 {\"type\":\"error\",\"error\":{\"type\":\"overloaded_error\",\"message\":\"Overloaded\"}}",
    "API Error: 500 Internal server error",
    "API Error: Unable to connect to API (ConnectionRefused)",
    "stream disconnected before completion: error sending request for url",
    "unexpected status 503 Service Unavailable",
    "api connection failed: All connection attempts failed",
    "api 502: Bad gateway",
    "getaddrinfo ENOTFOUND api.example.com",
    "read ECONNRESET",
]
NOT_OUTAGE = [                                          # 그 호출이나 그 일꾼의 일이다
    "timeout",
    "acp: the agent exited before it answered (code 1)",
    "the agent exited (code 1)",
    "Claude failed. Try again.",
    "No response returned. Try again.",
    "api: empty response",
    "api 400: messages: at least one message is required",
    "exit code 1: error at line 503",
    "stopped by user",
    "",
    None,
]
NEITHER = [
    "Insufficient permissions for this operation",
    "exit code 1: error at line 1429",
    "context window exhausted",
    "max retries exhausted",
    "adapter: [WinError 206] The filename or extension is too long",
    "codex: no final message produced",
    "api: empty response",
    "timeout",
    "",
    None,
]


@pytest.mark.parametrize("err", QUOTA)
def test_quota_and_rate_limit_messages_are_quota(err):
    assert is_quota_error(err) and is_no_retry_error(err)


@pytest.mark.parametrize("err", AUTH)
def test_auth_failures_are_not_quota_but_are_not_worth_a_same_model_retry(err):
    assert is_auth_error(err)
    assert not is_quota_error(err), "an auth failure labelled quota sends the user to check their balance"
    assert is_no_retry_error(err)


@pytest.mark.parametrize("err", NEITHER)
def test_ordinary_failures_are_neither(err):
    assert not is_quota_error(err) and not is_auth_error(err) and not is_no_retry_error(err)


@pytest.mark.parametrize("err", OUTAGE)
def test_a_broken_connection_or_a_fallen_server_is_an_outage(err):
    assert is_outage_error(err) and not is_quota_error(err) and not is_auth_error(err)


@pytest.mark.parametrize("err", [*QUOTA, *AUTH, *NOT_OUTAGE])
def test_what_belongs_to_the_call_or_the_account_is_not_an_outage(err):
    assert not is_outage_error(err)


@pytest.mark.parametrize("error", [FEEDBACK_ERROR, f"{FEEDBACK_ERROR}; 2 message(s) remain queued"])
def test_unconfirmed_feedback_is_not_replayed_by_an_automatic_retry(error):
    assert is_no_retry_error(error)
    assert not is_quota_error(error) and not is_auth_error(error)


@pytest.mark.parametrize("error, failure_class, retryable", [
    ("Claude AI usage limit reached|1760000000", "usage_limit", False),
    ("403 provider.auth_error", "auth", False),
    ("api 529: Overloaded", "provider", True),
    ("acp: the agent exited before it answered (code 1)", "transport", True),
    ("timeout", "transport", False),
    ("permission_denied", "permission", False),
    ("api 400: invalid_json_schema", "validation", True),
    ("codex: no final message produced", "unknown", True),
    (None, "unknown", True),
])
def test_failed_adapter_results_carry_classification(error, failure_class, retryable):
    result = AdapterResult(text="", duration=0.0, ok=False, error=error)
    assert (result.failure_class, result.retryable) == (failure_class, retryable)


def test_successful_answer_text_is_not_classified():
    result = AdapterResult(text="Check the 429 rate limit configuration", duration=0.0)
    assert result.failure_class is None and result.retryable is None
