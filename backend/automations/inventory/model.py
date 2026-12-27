"""WSL 파서의 내부 행. schedule·next_run·last_result·source·enabled와 식별·분류·상세를 가진다. 제품 응답은 automation_sources의 마지막 가림 문을 지난다."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, fields
from typing import Any, Literal

from .redact import is_sensitive_key, sanitize_field

Kind = Literal["routine", "service"]
Category = Literal["agent", "unknown", "non_agent"]
Source = Literal[
    "hermes",
    "hermes_gateway",
    "windows_task_scheduler",
    "wsl_crontab",
    "wsl_systemd_timer",
    "wsl_systemd_service",
]

# 화면 상태 표지로 매핑할 작은 결과 어휘다.
RESULT_STATUSES = ("ok", "error", "running", "skipped", "stopped", "never", "unknown")

# __post_init__ 정화에서 그대로 두는 필드: 규칙 파일이 정하는 열거·신뢰 값이라 비밀이 낄 자리가 없다
_TRUSTED_FIELDS = frozenset({"agent", "kind", "source", "enabled", "category"})


def stable_id(source: str, *parts: str) -> str:
    """가리기 전의 원본 식별자에서 결정론적 불투명 id 를 만든다 — 표시용 정화와 분리한다.

    가린 이름으로 id 를 지으면 서로 다른 작업이 같은 id 가 된다(두 메일 주소가 둘 다 *** 로,
    240 자 상한에서 꼬리가 잘린 두 긴 이름). 해시 앞 16 자리(64 비트)라 충돌은 사실상 없고,
    정화 패턴(32 자리 이상 hex)에도 걸리지 않아 출력 경계를 그대로 지난다. source 도 해시에
    넣어 익명 꼬리표(redact.anon_tag)와 같은 값이 나오지 않게 한다."""
    raw = "\x00".join((source, *parts)).encode("utf-8", "surrogatepass")
    return f"{source}:{hashlib.sha1(raw).hexdigest()[:16]}"


def _sanitize_key(key: Any) -> Any:
    """dict 키도 값과 같이 가린다 — 문자열 키만 가리고 그 외는 그대로."""
    return sanitize_field(key) if isinstance(key, str) else key


def _sanitize_dict(value: dict[Any, Any]) -> dict[Any, Any]:
    """dict 의 문자열 키와 값을 가린 새 dict 를 만든다.

    - 날 키가 민감 키(redact.is_sensitive_key — 글 속 key=value 판정과 같은 함수)면 값은
      내용 · 형태와 무관하게 "***" 로 통째로 바꾼다: "password": "TAILCANARY" 처럼 어떤 비밀
      패턴에도 안 걸리는 값도, dict · list 값도 키 이름 하나로 가린다
    - 가린 키가 같은 dict 안의 앞선 키와 겹치면 "#2", "#3" 꼬리를 달아 둘 다 남긴다 —
      서로 다른 키(예: 두 메일 주소)가 둘 다 "***" 로 가려져 뒤 값이 앞 값을 덮고
      조용히 사라지는 것을 막는다"""
    out: dict[Any, Any] = {}
    for k, v in value.items():
        sk = _sanitize_key(k)
        if isinstance(sk, str):
            base, n = sk, 2
            while sk in out:
                sk = f"{base}#{n}"
                n += 1
        if is_sensitive_key(k):
            out[sk] = "***"
        else:
            out[sk] = _sanitize_value(v)
    return out


def _sanitize_value(value: Any) -> Any:
    """문자열은 가리고 dict·list 안은 재귀로 내려간다 — 그 외 값은 그대로.
    dict 는 값뿐 아니라 문자열 키도 가리고 민감 키의 값은 통째로 지운다 (_sanitize_dict)."""
    if isinstance(value, str):
        return sanitize_field(value)
    if isinstance(value, dict):
        return _sanitize_dict(value)
    if isinstance(value, list):
        return [_sanitize_value(v) for v in value]
    return value


def last_result(
    status: str,
    at: str | None = None,
    code: str | None = None,
    detail: str | None = None,
) -> dict[str, Any]:
    if status not in RESULT_STATUSES:
        raise ValueError(f"unknown last_result status: {status}")
    return {"status": status, "at": at, "code": code, "detail": detail}


@dataclass
class Automation:
    # --- required fields (spike brief) ---
    agent: str | None
    kind: Kind
    schedule: str | None
    next_run: str | None  # ISO 8601 with UTC offset, or None
    last_result: dict[str, Any] | None
    source: Source
    enabled: bool | None  # None = the source has no notion of enabled/disabled
    # --- extras ---
    id: str = ""
    name: str = ""
    category: Category = "unknown"
    status: str | None = None  # raw-ish state from the source (scheduled, paused, Ready, active...)
    source_ref: str = ""  # task path / profile+job id / unit name
    details: dict[str, Any] = field(default_factory=dict)
    # 귀속에만 쓰는 원본 명령줄. 응답에는 넣지 않는다.
    _match_text: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        # 출력 경계(단일 정화 지점): 밖으로 나가는 공개 문자열 필드를 전부 여기서 가린다.
        # 필드마다 따로 가리면 새는 틈이 생기므로 생성 시 한 번에 처리한다.
        # - 밑줄 접두 필드(_match_text)는 내부 값이라 제외한다 (to_dict 에도 싣지 않는다)
        # - _TRUSTED_FIELDS 는 규칙 파일 출처의 신뢰 값이라 제외한다
        for f in fields(self):
            if f.name.startswith("_") or f.name in _TRUSTED_FIELDS:
                continue
            value = getattr(self, f.name)
            setattr(self, f.name, _sanitize_value(value))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent": self.agent,
            "kind": self.kind,
            "name": self.name,
            "schedule": self.schedule,
            "next_run": self.next_run,
            "last_result": self.last_result,
            "source": self.source,
            "source_ref": self.source_ref,
            "enabled": self.enabled,
            "status": self.status,
            "category": self.category,
            "details": self.details,
        }
