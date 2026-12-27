"""실행 호스트의 run 단위 계약 — 그래프 실행 엔진 `TeamRunner`와 구분한다.

꾸러미는 이동 가능한 입력만 담고, 경로·자격증명·콜백은 로컬 바인딩에 남는다.
이 직렬화는 향후 전송 경계의 계약이며 로컬 실행은 직렬화를 거치지 않는다.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from backend.local_exec_host import LocalRunBindings
    from backend.run_manager import RunHandle


_HOST_FIELDS = frozenset({
    "api_key", "api_token", "access_token", "authorization", "password", "secret",
    "env", "cwd", "workspace_meta", "attachments", "registry_dir",
    "runs_root", "run_dir", "session_token", "session_tokens", "resume_token",
})


def _portable(value: Any) -> None:
    """호스트 전용 필드·절대 경로는 조용히 누락하지 않고 전송을 거절한다.

    자유로운 산문 안의 비밀을 가리는 기능은 아니다. 원격 임대의 별칭·가림은
    붙는 러너 단계가 맡으며, 여기서는 구조적인 호스트 입력의 반출만 막는다.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower() in _HOST_FIELDS:
                raise ValueError("Run bundle contains host-only fields")
            _portable(item)
    elif isinstance(value, list):
        for item in value:
            _portable(item)
    elif isinstance(value, str):
        if PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute():
            raise ValueError("Run bundle contains an absolute host path")


@dataclass(frozen=True)
class RunBundle:
    """평탄화된 구조와 메시지. 원본 resume 기록·벤더 열쇠는 로컬 바인딩이다."""

    structure: dict[str, Any]
    query: str
    mode: str
    run_id: str
    permission: str = "full"
    # run 을 시작한 쪽의 네트워크 선택(D402) — 없으면 None. 노드의 `network` 가 안 정한 노드에 팀의 `policy.network` 보다 먼저 적용된다
    network: bool | None = None
    source: str | None = None
    platform_agent: str | None = None
    design_kind: str | None = None
    origin: dict[str, Any] | None = None
    chat_session_id: str | None = None
    # Chat 입력창의 Approve everything(D520) — `"all"` 이면 이 run 의 모든 행동이 사람 승인을 기다린다(전역 승인 정책을 이 run 에서만 좁힌다). 없으면 None
    approval_mode: str | None = None
    # Chat 입력창이 고른 칸(D520) — run.json 의 `chat_permission`(재개가 같은 판정을 다시 한다). 없으면 None
    chat_permission: str | None = None
    # `/` 명령 턴(D533) — raw 노드의 프롬프트가 질문 글 그대로다
    cli_command: bool = False
    # Chat 이 다시 실은 앞 대화의 글자 수(D535) — `query` 의 앞머리다. argv 어댑터가 명령줄이 넘칠 때 그 범위만 줄인다. 없으면 None
    replay_chars: int | None = None
    # 노드 id → MCP 를 잇지 못하는 폴백 후보에게 보낼 역할 프롬프트(D581) — 플랫폼 도구를 쥔 Del 턴의 Codex 폴백. 없으면 None
    fallback_prompts: dict[str, str] | None = None
    # 기억 주인(D580) — 이 run 의 개인 기억 열쇠(`memory_entries.owner_id`). None 은 이 설치의 로컬 주인이다
    memory_owner: str | None = None
    # 재개 요청 식별자 — 같은 재개 의도의 재전송을 한 실행으로 모으고 서로 다른 재개 의도를 추적한다
    resume_request_id: str | None = None
    # MPR1 범위 이음매: MP1/MP2가 workspace/org 범위를 여기로 넘긴다. 지금은 비어 있다.
    scope: dict[str, str] | None = None
    # 원격 임대가 내용을 채우는 자리. 지금 로컬 러너는 기존 디스크 해석을 그대로 쓴다.
    skills: dict[str, str] = field(default_factory=dict)
    memory: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """JSON 왕복 가능한 사본. 로컬 바인딩은 이 형식에 넣을 수 없다."""
        doc = json.loads(json.dumps(asdict(self), ensure_ascii=False))
        _portable(doc)
        return doc

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> RunBundle:
        _portable(doc)
        return cls(**json.loads(json.dumps(doc, ensure_ascii=False)))


@runtime_checkable
class ExecHost(Protocol):
    """run을 시작하고 사건·완료·결과 손잡이를 돌려주는 실행 호스트.

    로컬 바인딩은 이 프로세스의 주입점이며 전송 메시지가 아니다. 다른 구현은
    같은 손잡이를 채워야 하고, 시작 등록은 태스크를 띄우기 전에 수행해야 한다.
    """

    def capabilities(self) -> dict[str, bool]: ...

    def start(self, bundle: RunBundle, bindings: LocalRunBindings) -> RunHandle: ...

    def stop(self, handle: RunHandle) -> None: ...

    def input(self, handle: RunHandle, node: str, data: str) -> bool: ...

    def resize(self, handle: RunHandle, node: str, cols: int, rows: int) -> bool: ...
