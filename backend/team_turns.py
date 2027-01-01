"""채팅 엔진의 차례가 어느 팀의 일인지 모은다(D671, D914).

원장은 맡긴 일의 `runId` 와 `attemptId` 를 가려 서로 다른 일 수백 개가 같은 번호가 된다.
`thread_id` 와 `parent_thread_id` 는 가려지지 않으므로, 이 모듈은 대화 계보만으로 차례를 팀에 잇는다.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from backend import chat_engine, chat_engine_leads

_UNSET: Any = object()


class TeamTurns:
    """보존 창의 엔진 차례에서 대화별 부모와 팀 소속을 한 번만 모아 푼다."""

    def __init__(
        self,
        turns: Iterable[dict[str, Any]] = (),
        *,
        saved_team_ids: Optional[dict[str, str]] = None,
        team_names: Optional[dict[str, str]] = None,
    ) -> None:
        self.saved_team_ids = chat_engine_leads.team_ids() if saved_team_ids is None else saved_team_ids
        self.team_names = chat_engine_leads.team_names() if team_names is None else team_names
        self.saved_team_set = set(self.saved_team_ids.values())
        self._parents: dict[str, str] = {}
        self._direct_team: dict[str, tuple[str, str]] = {}
        self._threads: set[str] = set()
        self._resolved: dict[str, Optional[tuple[str, str]]] = {}
        for turn in turns:
            self.observe(turn)

    def team_of_agent(self, agent: Optional[str]) -> Optional[tuple[str, str]]:
        """엔진 차례의 `agent_id` 가 팀 줄(`squad--<팀>` · `team--<팀>`)이면 `(team_id, team_name)`."""
        if not agent:
            return None
        listed = chat_engine_leads.listed_agent_id(agent)
        if listed in self.saved_team_ids:
            tid = self.saved_team_ids[listed]
            return tid, self.team_names.get(listed) or tid
        if listed.startswith(chat_engine_leads.TEAM_AGENT_PREFIX):
            token = listed.removeprefix(chat_engine_leads.TEAM_AGENT_PREFIX)
            if token:
                return token, chat_engine.gone_agent_name(agent)
        return None

    def observe(self, turn: dict[str, Any]) -> Optional[tuple[str, str]]:
        """차례 하나의 `thread_id` · `parent_thread_id` · 팀 줄을 계보에 더한다."""
        tid = turn.get("thread_id")
        direct = self.team_of_agent(turn.get("agent_id"))
        if isinstance(tid, str) and tid:
            self._threads.add(tid)
            pid = turn.get("parent_thread_id")
            changed = False
            if isinstance(pid, str) and pid and tid not in self._parents:
                self._parents[tid] = pid
                changed = True
            if direct is not None and tid not in self._direct_team:
                self._direct_team[tid] = direct
                changed = True
            if changed and self._resolved:
                self._resolved.clear()
        return direct

    def team_of_thread(self, tid: Optional[str]) -> Optional[tuple[str, str]]:
        """대화 id 에서 부모를 따라 올라가 팀 `(team_id, team_name)` 을 찾는다(고리는 안전하게 None)."""
        if not isinstance(tid, str) or not tid:
            return None
        if tid in self._resolved:
            return self._resolved[tid]
        path: list[str] = []
        visiting: set[str] = set()
        cur: Optional[str] = tid
        found: Optional[tuple[str, str]] = None
        while cur:
            if cur in self._resolved:
                found = self._resolved[cur]
                break
            if cur in self._direct_team:
                found = self._direct_team[cur]
                break
            if cur in visiting:
                found = None
                break
            visiting.add(cur)
            path.append(cur)
            cur = self._parents.get(cur)
        for node in path:
            self._resolved[node] = found
        if cur and cur in self._direct_team:
            self._resolved[cur] = found
        return found

    def team_of_turn(self, turn: dict[str, Any], *, direct: Any = _UNSET) -> Optional[tuple[str, str]]:
        """차례 하나가 속한 팀 `(team_id, team_name)`."""
        if direct is _UNSET:
            direct = self.team_of_agent(turn.get("agent_id"))
        return direct or self.team_of_thread(turn.get("thread_id")) or self.team_of_thread(turn.get("parent_thread_id"))

    def threads_of(self, team_id: str) -> set[str]:
        """이 팀에 속한 모든 대화 id(`engine_usage._atom` 꼴)."""
        found: set[str] = set()
        for tid in self._threads:
            info = self.team_of_thread(tid)
            if info is not None and info[0] == team_id:
                found.add(tid)
        return found
