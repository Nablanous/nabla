"""보고를 보낸 이(D900) - Inbox 의 `News` 는 보낸 이마다 한 줄이다.

한 에이전트나 팀이 여러 길로 보고한다: 제 Routine 의 회차(D868), Chat 의 `nabla_inbox_submit`, 맡은 프로젝트(D813). 길마다 적는 id 가 달라서 여기서 하나로 모은다.
`id` 는 화면이 그대로 돌려주는 열쇠다. `agent_id` 와 `team_id` 는 얼굴을 찾는 로스터 id 와 팀 id 이고, 이름은 지금의 이름이다. 지운 쪽은 보고에 적힌 이름으로 남는다.
"""
from __future__ import annotations

from functools import cached_property
from typing import Any, Iterable

from backend import chat_engine, chat_engine_leads, chat_engines
from backend.memory import names
from backend.project_managers import who as managers

_BASIC = chat_engine.BASIC_CALLER
_TEAM = chat_engine_leads.TEAM_AGENT_PREFIX


def _source(report: dict[str, Any]) -> dict[str, Any]:
    source = report.get("source")
    return source if isinstance(source, dict) else {}


def _said(report: dict[str, Any]) -> str:
    """보고에 적힌 보낸 이의 이름."""
    wrote = _source(report).get("sender")
    said = wrote.get("name") if isinstance(wrote, dict) else wrote
    return said if isinstance(said, str) else ""


class Senders:
    """한 읽기 안에서 쓴다 - 로스터와 팀은 물을 때 한 번만 읽는다."""

    def __init__(self) -> None:
        self._name = names.namer()
        self._accounts = chat_engines.InstanceReader()
        self._listed: dict[str, str] = {}

    @cached_property
    def _teams(self) -> dict[str, str]:
        return chat_engine_leads.team_ids()

    def key(self, report: dict[str, Any]) -> str:
        sent, source = str(report.get("personal_agent") or ""), _source(report)
        if source.get("kind") == "routine":
            team = source.get("team_id")
            owner = chat_engine_leads.team_agent_id(team) if team else source.get("agent_id")
            return f"agent:{owner}" if owner else sent
        if source.get("kind") == "engine":
            return f"agent:{self._agent(sent)}"
        # 원격 앱의 연결 하나를 여러 봇이 나눠 쓴다(D813) - 이름이 그 봇이다
        return f"personal:{sent}:{_said(report)}" if sent.startswith(managers.REMOTE) else f"personal:{sent}"

    def sent_by(self, report: dict[str, Any], sender: str) -> bool:
        """이 보고가 `sender`(줄의 `sender.id`)의 것인가. 원격 앱의 `personal:remote:<id>` 까지만 주면 그 앱의 봇 모두다."""
        key = self.key(report)
        return key == sender or key.startswith(f"{sender}:")

    def _agent(self, who: str) -> str:
        """기본 에이전트는 `basic:<instance>` 로 보고한다. 그 계정의 로스터 id 로 바꾸면 그 에이전트의 Routine 과 같은 이가 된다."""
        if not who.startswith(_BASIC):
            return who
        if who not in self._listed:
            self._listed[who] = self._accounts.agent(who.removeprefix(_BASIC)) or who
        return self._listed[who]

    def newest(self, reports: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """새것부터 놓인 보고에서 보낸 이마다 마지막 하나 - 그 하나의 상태가 그 줄의 상태라 앞의 것을 읽지 않았어도 안 읽음으로 세지 않는다."""
        last: dict[str, dict[str, Any]] = {}
        for report in reports:
            last.setdefault(self.key(report), report)
        return list(last.values())

    def view(self, report: dict[str, Any]) -> dict[str, Any]:
        """`{id, name, agent_id | team_id}`. 이름을 모르면 빈 글이고, 얼굴을 모르면 그 칸이 없다."""
        key = self.key(report)
        kind, _, who = key.partition(":")
        face = {}
        if who.startswith(_TEAM):
            face = {"team_id": self._teams[who]} if who in self._teams else {}
        elif kind == "agent" and not who.startswith(_BASIC):
            face = {"agent_id": who}
        return {"id": key, "name": self._name(who.removeprefix("connection:")) or _said(report), **face}

    def called(self, said: str) -> str:
        """카드에 적힌 에이전트 id 를 지금의 이름으로(D912). 이름이 적혀 있거나 모르는 id 면 적힌 그대로다."""
        return self._name(said) or said

    def for_instance(self, instance_id: Any) -> dict[str, Any]:
        """엔진 provider instance id → `{id, name, agent_id | team_id}`(D912). CLI 프로브 없이 로스터와 마지막으로 본 이름표만 읽는다(D864)."""
        if not isinstance(instance_id, str) or not instance_id.strip():
            return {"id": "", "name": ""}
        ident = instance_id.strip()
        if ident.startswith(chat_engine.NABLA_INSTANCE_PREFIX):
            who = ident.removeprefix(chat_engine.NABLA_INSTANCE_PREFIX)
            said = chat_engine.gone_agent_name(ident)
        else:
            who = f"{_BASIC}{ident}"
            said = chat_engine.basic_name(ident)
        return self.view({"personal_agent": who, "source": {"kind": "engine", "sender": said}})
