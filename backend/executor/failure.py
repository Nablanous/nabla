"""어댑터 실패 분류와 기존 재시도·폴백 판정."""
from __future__ import annotations

import re
from typing import Literal

from backend.usage_limit import is_usage_limit_error

FailureClass = Literal["usage_limit", "auth", "provider", "transport", "permission", "validation", "unknown"]


# 쿼터/레이트리밋 성격 에러 판별(대소문자 무시) — 모델 폴리백 트리거.
# CLI 마다 제각각인 실패 문구를 잡되, timeout 은 쿼터가 아니므로 제외. 예전의 맨 낱말(`429`·`insufficient`·
# `exhausted`·`credit`·`limit exceeded`)은 넓기만 해서 `error at line 1429`·`Insufficient permissions`·
# `context window exhausted`·`max retries exhausted` 까지 쿼터로 읽고 재시도를 건너뛰었다(T-3, 2026-09-25).
# 그래서 쿼터·레이트리밋을 **말하는 모양**만 잡는다.
# 상태 코드 숫자는 트레이스백의 줄 번호(`File "x.py", line 429`)와 겹친다 — `line ` 뒤의 숫자는 코드가 아니다(2차 감사 V2-A-7).
_NOT_A_LINE_NO = r"(?<!line )(?<!lines )"
_QUOTA_ERROR_RE = re.compile(
    r"rate[ _-]?limit|usage[ _-]?limit|billing (?:hard )?limit|" + _NOT_A_LINE_NO + r"\b429\b|too many requests"
    r"|quota(?!tion)|resource[ _-]?exhausted"
    r"|credit balance|out of credits?|credits? (?:exhausted|depleted)|insufficient[ _](?:quota|credits?|balance|funds)"
    r"|잔량|한도|토큰 제한",
    re.IGNORECASE,
)
# 인증 실패 — 같은 모델로 다시 불러도 똑같이 실패한다(로그인 만료·키 없음·권한 없음). kimi 의 403
# `provider.auth_error`(D116 의 실모델 실행), claude 의 `Please run /login`, kimi 의 `auth.login_required` 등.
_AUTH_ERROR_RE = re.compile(
    r"/login\b|please (?:re-?)?log ?in|not (?:logged|signed) in|login[ _.-]?required"
    r"|auth(?:entication)?[ _.-]?(?:error|failed|required|expired)|not authenticated|unauthori[sz]ed"
    r"|" + _NOT_A_LINE_NO + r"\b401\b|" + _NOT_A_LINE_NO + r"\b403\b|forbidden|invalid[ _-]?api[ _-]?key"
    r"|api key (?:is )?(?:invalid|missing|not set)"
    r"|(?:access|refresh)[ _]token (?:was |is )?(?:expired|already used|invalid|could not be refreshed)"
    r"|refresh token was already used|credentials? (?:expired|invalid|missing)",
    re.IGNORECASE,
)


def is_quota_error(err: str | None) -> bool:
    """에러 문자열이 쿼터 소진/레이트리밋 성격인지 — 폴리백·재시도 중단 판정용."""
    if not err:
        return False
    if err.strip().lower() == "timeout":
        return False  # 타임아웃은 쿼터 문제가 아님(재시도 정책도 별개)
    if _QUOTA_ERROR_RE.search(err):
        return True
    return is_usage_limit_error(err)


def is_auth_error(err: str | None) -> bool:
    """에러 문자열이 인증 실패(로그인 만료·키 없음·권한 없음)인지. 같은 모델 재시도는 똑같이 실패한다."""
    if not err or err.strip().lower() == "timeout":
        return False
    return bool(_AUTH_ERROR_RE.search(err))


# ── 종량 비용 문의 거절(Nebula N1 design §6.4) ───────────────────────────
# 시작 뒤에 짝을 바꾸는 길(노드의 폴백 · 풀의 실행 중 배정)이 비용 승인을 비껴 가지 못하게, 러너의 보내는 자리 하나가 호출마다 판정하고 보내지 않은 호출을 이 오류로 끝낸다.
# 상태 어휘는 늘리지 않는다(불변식 6) - 노드 상태는 `failed` 이고 `reason` 에 싣는다. 이 셋은 `approval_hook_missing` 처럼 **재시도도 폴백도 하지 않는다** - 예산이 바닥난 뒤
# 다른 짝(구독 짝도)으로 넘어가지 않는다. 고정 접두 `api: spend limit reached` 는 쿼터 · 레이트리밋 낱말(`is_quota_error`)과 겹치지 않는다(시험이 잠근다).
NEEDS_COST_APPROVAL = "needs_cost_approval"
COST_BOUND_UNAVAILABLE = "cost_bound_unavailable"
SPEND_LIMIT_PREFIX = "api: spend limit reached"
COST_REFUSALS = (NEEDS_COST_APPROVAL, COST_BOUND_UNAVAILABLE, SPEND_LIMIT_PREFIX)


def is_cost_refusal(err: str | None) -> bool:
    """비용 문이 보내지 않은 호출의 오류인가 - `needs_cost_approval`(`: day_changed` 같은 꼬리 허용) · `cost_bound_unavailable` · `api: spend limit reached (…)`."""
    return bool(err) and str(err).startswith(COST_REFUSALS)


def cost_refusal_code(err: str | None) -> str | None:
    """노드 기록의 `reason` 으로 쓰는 짧은 낱말 - 비용 거절이 아니면 None."""
    if not is_cost_refusal(err):
        return None
    return "spend_limit_reached" if str(err).startswith(SPEND_LIMIT_PREFIX) else str(err).split(":", 1)[0]


#: PTY 가 승인·신뢰 대화상자에서 멈췄을 때의 오류 머리(`executor.sessions.PtySession`).
DIALOG_ERROR = "Waiting for terminal input."
_LEGACY_DIALOG_ERROR = "pty: waiting on a dialog"

# 전달 여부가 불명인 피드백을 재시도로 중복 주입하지 않는다. 사람이 터미널에서 확인한다.
FEEDBACK_ERROR = "Could not confirm message delivery. Check the terminal."
_LEGACY_FEEDBACK_ERROR = "pty: feedback delivery unconfirmed"


def is_dialog_error(err: str | None) -> bool:
    return bool(err) and str(err).startswith((DIALOG_ERROR, _LEGACY_DIALOG_ERROR))


def is_feedback_error(err: str | None) -> bool:
    return bool(err) and str(err).startswith((FEEDBACK_ERROR, _LEGACY_FEEDBACK_ERROR))


def is_trust_refusal(err: str | None) -> bool:
    """사람이 프로젝트를 믿기 전에는 시작하지 않는 에이전트의 거절인가(D890). 문장은 `backend.folder_trust` 가 짓는다."""
    return "trust the project in chat" in str(err or "").lower()


# 길이 끊겼다 · 저쪽 서버가 넘어졌다 — CLI 와 HTTP 클라이언트와 벤더가 저마다 다르게 말한다. 둘 다 그 호출의 탓이 아니라 같은 곳으로 가는 다른 호출도 지금은 같은 답을 듣는다
_LINK_DOWN = (
    r"connection (?:failed|refused|reset|closed|error|lost|aborted)|(?:unable|failed|could not) to connect|could(?: not|n't) connect|all connection attempts failed|"
    r"stream disconnected|server disconnected|socket hang up|forcibly closed|fetch failed|error sending request|getaddrinfo|network (?:is unreachable|error)|request timed out|"
    r"econn(?:refused|reset|aborted)|enotfound|eai_again|etimedout|enetunreach|ehostunreach|connectionrefused|failedtoopensocket"
)
_SERVER_DOWN = (
    r"overloaded(?:_error)?|internal server error|server had an error|bad gateway|gateway time-?out|(?:service|temporarily) unavailable|"
    r"(?:api error|status(?: code)?|http)[: ]+5\d{2}"
)
_OUTAGE_RE = re.compile(rf"\b(?:{_LINK_DOWN}|{_SERVER_DOWN})\b|^api 5\d{{2}}\b", re.IGNORECASE)
_TRANSPORT_ERROR_RE = re.compile(
    rf"\b(?:timed? out|timeout|broken pipe|unexpected eof|transport closed|{_LINK_DOWN})\b"
    r"|^(?:pty: the prompt never reached|acp: (?:could not start|the agent (?:exited|did not answer))|the agent exited)",
    re.IGNORECASE,
)
_VALIDATION_ERROR_RE = re.compile(
    r"\b(?:invalid[_ -](?:argument|request|json[_ -]schema)|unexpected argument|unrecognized arguments?|"
    r"context (?:window|length) (?:exhausted|exceeded)|context_length_exceeded)\b"
    r"|^(?:api (?:400|422)\b|parse_error\b)",
    re.IGNORECASE,
)
_PROVIDER_ERROR_RE = re.compile(
    rf"\bprovider[.: _-](?:error|unavailable|overloaded)\b|\b(?:server unavailable|{_SERVER_DOWN})\b"
    r"|^(?:api 5\d{2}\b|(?:api|acp): empty response|api: the model)",
    re.IGNORECASE,
)
_PERMISSION_ERROR_RE = re.compile(r"\b(?:permission[s]? (?:denied|refused)|insufficient permissions)\b", re.I)
# 깔린 판이나 사람의 설정이 그대로인 한 몇 번을 불러도 같은 답인 grok 의 실패(D862) - 되풀이하면 모델만 더 부른다. 문장은 어댑터 둘(`grok_cli` · `acp_cli`)과 `isolation` 이 짓는다
_GROK_LIMIT_RE = re.compile(r"^(?:Grok (?:Build )?was not started: |Editing files without full access needs Grok Build |acp: Grok .{1,40} cannot keep an agent to )")


def classify_failure(error: str | None) -> tuple[FailureClass, bool]:
    """분류와 같은 모델 재시도 가능 여부. 실제 재시도는 실행 정책과 예산도 충족해야 한다."""
    err = (error or "").strip()
    if (err in {"permission_denied", "approval_hook_missing"} or is_cost_refusal(error) or is_dialog_error(error) or is_trust_refusal(error)
            or _GROK_LIMIT_RE.match(err)):
        return "permission", False
    if err in {"timeout", "stopped by user", "cancelled"} or is_feedback_error(error):
        return "transport", False
    if is_quota_error(error):
        return "usage_limit", False
    if is_auth_error(error):
        return "auth", False
    if _PERMISSION_ERROR_RE.search(err):
        return "permission", True  # 도구가 낸 오류 문구는 Nabla의 확정 거절과 구별한다.
    if _TRANSPORT_ERROR_RE.search(err):
        return "transport", True
    if _VALIDATION_ERROR_RE.search(err):
        return "validation", True
    if _PROVIDER_ERROR_RE.search(err):
        return "provider", True
    return "unknown", True


def is_outage_error(err: str | None) -> bool:
    """연결이 끊겼거나 저쪽 서버가 넘어져 답을 못 받았는가 — 이 호출의 탓이 아니고 잠깐 뒤면 풀린다. 정해 둔 시간을 다 쓴 것과 에이전트의 프로세스가 죽은 것은 아니다."""
    return classify_failure(err)[0] in ("transport", "provider") and bool(_OUTAGE_RE.search(err or ""))


# 잠깐의 호출 제한 — 분마다의 요청이나 토큰 수라 조금 쉬면 풀린다. 다 쓴 요금제와 잔액은 쉬어도 그대로다
_BRIEF_LIMIT_RE = re.compile(r"rate[ _-]?limit|too many requests|" + _NOT_A_LINE_NO + r"\b429\b", re.IGNORECASE)
_SPENT_RE = re.compile(
    r"usage[ _-]?limit|(?:spending|hour|weekly|daily|monthly|plan) limit|quota|credit|balance|billing|funds|exhausted|잔량|한도|토큰 제한", re.IGNORECASE)


def is_brief_limit(err: str | None) -> bool:
    """벤더가 잠깐 호출을 막은 것인가(429) — 다 쓴 사용량과 달리 조금 쉬었다 부르면 된다(D864)."""
    return classify_failure(err)[0] == "usage_limit" and bool(_BRIEF_LIMIT_RE.search(err or "")) and not _SPENT_RE.search(err or "")


def is_no_retry_error(err: str | None) -> bool:
    """기존 호출자를 위한 판정. 타임아웃과 취소는 각 호출부의 상태 분기가 처리한다."""
    if err in {"timeout", "stopped by user", "cancelled"}:
        return False
    return not classify_failure(err)[1]


def human_cli_error(
    provider: str,
    raw: str | None,
    *,
    returncode: int | None = None,
    empty_message: str | None = None,
) -> str:
    """CLI 어댑터의 raw stderr/종료 코드를 짧은 사람 말로 바꾼다(분류 · 재시도 판정은 `raw_error` 기준)."""
    text = (raw or "").strip()
    low = text.lower()
    if text:
        if text in {"stopped by user", "cancelled"}:
            return "Stopped."
        if text == "timeout":
            return "Request timed out. Try again."
        failure_class, _ = classify_failure(text)
        if failure_class == "usage_limit":
            return f"{provider} usage limit reached. Try again later."
        if failure_class == "auth":
            return f"{provider} authentication failed. Sign in and try again."
        if failure_class == "permission":
            return "Permission denied."
        if failure_class == "transport" or "stream disconnected" in low or "disconnected" in low:
            return "Connection failed. Try again."
        if failure_class == "validation":
            if "context" in low:
                return "Context length exceeded."
            return "Invalid request."
        if failure_class == "provider":
            return "Service unavailable. Try again later."
        if "max_turns" in low or "max turns" in low:
            return "Turn limit reached."
        if "empty response" in low or "empty screen" in low:
            return empty_message or "No response returned. Try again."
        if "stream ended without a result" in low:
            return "No response returned. Try again."
        if "exited with code" not in low:
            return f"{provider} failed. Try again."
    if returncode is not None and returncode != 0:
        return f"{provider} failed. Try again."
    return empty_message or "No response returned. Try again."


# 벤더 오류 화면의 줄 모양(V2-E-7). 스크랩한 답의 **모든 줄**에 분류기를 걸면 "API 호출 한도를 넘지 않게…"·"returns 403
# Forbidden…"·"Rate limiting middleware added (429…)"·트레이스백의 `line 429` 같은 정상 답이 실패가 됐다(2차 감사, 8줄 전부).
# 벤더의 오류 화면은 줄머리가 오류라고 말한다 — `Error:`·`API Error: 401`·벤더 코드(`provider.auth_error`)·몇몇 벤더의
# 고정 문구. 그런 줄에만 인증·쿼터 분류기를 건다.
_ERROR_LINE_RE = re.compile(
    r"^(?:api\s+)?error\s*(?:[:\[(-]|\d{3}\b)"
    r"|^claude ai usage limit reached|^invalid api key\b|^(?:oauth token|login|session) (?:has )?expired\b"
    r"|^you've hit your usage limit"
    # 벤더 코드는 `provider.auth_error`·`auth.login_required` 처럼 오류 낱말로 끝난다 — `provider.retry`·`auth.json` 같은
    # 코드 이름이 분류기 낱말과 한 줄에 있는 정상 답("The provider.retry option handles rate limit errors")을 오류 모양으로
    # 보지 않게(통합 검토에서 이 두 모양이 실패로 읽혔다).
    r"|\b(?:provider|auth)\.[a-z]+(?:_[a-z]+)*_(?:error|limit|limited|exceeded|expired|denied|forbidden"
    r"|unauthorized|invalid|required)\b",
    re.IGNORECASE,
)
# 화면의 마지막 줄이 이 모양이면 벤더가 턴을 오류로 닫은 것이다(`Error: model returned an empty response`) — 인증·쿼터가 아니어도.
_FINAL_ERROR_RE = re.compile(r"^(?:api\s+)?error\s*:", re.IGNORECASE)
# 줄머리의 TUI 표시 글리프(`⎿`·`●`·`■`·레일) — 오류 모양은 이것을 벗긴 뒤에 본다.
_LEAD_GLYPHS = re.compile(r"^[\s⎿●○■□▪•·✗✘×!>│┃|]+")


def screen_vendor_error(text: str) -> str | None:
    """스크랩한 답에 벤더의 오류 줄이 있으면 그 줄(200자까지), 없으면 None.

    스크랩은 저장소 리더가 답을 못 찾았을 때의 근사다 — 거기 오류 화면이 남아 있으면 답이 아니라 실패로 보는 편이 안전하다
    (D116: 실패가 성공으로 기록되지 않는다). 판정은 두 겹이다: 오류 모양의 줄(`_ERROR_LINE_RE`)이 인증·쿼터를 말하면
    (`is_auth_error`·`is_quota_error`) 어디 있든 실패이고, 마지막 줄이 `Error:` 로 시작하면 그 자체로 실패다.
    """
    lines = [s for s in (_LEAD_GLYPHS.sub("", ln).strip() for ln in (text or "").splitlines()) if s]
    for s in lines:
        if _ERROR_LINE_RE.search(s) and (is_auth_error(s) or is_quota_error(s)):
            return s[:200]
    if lines and _FINAL_ERROR_RE.match(lines[-1]):
        return lines[-1][:200]
    return None


_AUTH_HINT = re.compile(
    r"\b(not logged in|log[- ]?in|sign[- ]?in|unauthori[sz]ed|authenticat(?:e|ion)|no api key|"
    r"api[_ -]?key|credential)\b", re.I)


def probe_auth_hint(text: str) -> bool:
    """실패한 CLI 프로브의 로그인 안내에 쓸 단서."""
    return bool(_AUTH_HINT.search(text))


def trace_error_kind(error: str | None) -> str:
    """화면용 오류의 원문을 복사하지 않고 닫힌 분류만 고른다."""
    value = str(error or "").lower()
    if "timeout" in value:
        return "timeout"
    if "truncat" in value or "max_tokens" in value:
        return "truncated"
    if "refus" in value or "declin" in value:
        return "refused"
    if "parse" in value:
        return "parse"
    if "connection" in value:
        return "connection"
    if re.match(r"api \d{3}:", value):
        return "http"
    return "provider" if value.startswith("api error:") else "failed"
