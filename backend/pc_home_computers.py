"""여러 컴퓨터 가운데 호출 하나가 갈 곳과, 안 될 때 할 말(D870). 원격 게이트웨이에서만 돈다 - 연결된 컴퓨터의 기록은 `pc_home` · `pc_home_links` 의 것이다.

- **갈 곳.** 앱이 `computer` 를 적으면 연결된 컴퓨터 가운데 그것이고, 적지 않으면 그 앱이 고른 컴퓨터나 그 사람의 기본 컴퓨터다. 이미 있는 대화 · 스레드 · 맡은 프로젝트(`item`)에 대한 호출은
  그것이 있는 컴퓨터로 간다 - 먼저 간 컴퓨터가 모른다고 하거나 답하지 못하면 연결된 다른 컴퓨터에 읽기로 물어 찾는다. **새 일을 시작하는 호출은 말없이 옮기지 않는다.**
- **할 말.** 어느 컴퓨터가 왜 못 하는지, 거기서 무엇을 누르면 되는지, 지금 대신 할 수 있는 컴퓨터가 무엇인지를 글과 칸(`code` · `computer` · `other_computers`)으로 말한다.
- 연결되지 않은 컴퓨터는 여기 서지 않는다 - 앱이 적은 이름이 연결된 것에 없으면 그런 컴퓨터가 있는지 말하지 않는다.
- 한 대만 연결된 사람의 답과 오류는 전과 같다. 옛 앱의 안내(`computer_outdated`)만 언제나 컴퓨터의 이름을 댄다.
"""
from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from backend import pa_questions, pc_home, pc_home_links as links, tasks

PING_SECONDS = 5.0
ASK_SECONDS = 2.5                    # 다른 컴퓨터에 켜져 있는지 · 할 수 있는지 묻는 시간
SEEK_SECONDS = 6.0                   # 다른 컴퓨터에서 대화 하나를 찾는 시간
REMEMBERED = 2048
COMPUTER_CHARS = 128

UPDATE_HOW = ("To update it, press the update mark in Nabla on that computer, then Update and restart, or open Settings › About › Check for updates")
LINK_HOW = ("To link another one, your owner opens Settings › Computers in Nabla on it, turns on Make this computer reachable and presses Use this computer "
            "(an older Nabla needs an update first). You can ask for one with pc_pair")
AGAIN_HOW = "To use it again, your owner presses Use this computer in Nabla there (Settings › Computers; an older Nabla needs an update first)"
NEW_MAIN_HOW = "To make another one the main computer, they press Make this the main computer on that one"
NOT_HERE = "This connection works on this computer only. Call the tool again without computer"

_PLACES: "OrderedDict[tuple[str, str], str]" = OrderedDict()      # (사람, 대화 · 스레드) → 그것이 있는 컴퓨터. 길잡이일 뿐이라 프로세스와 함께 사라져도 된다
_PLACES_LOCK = threading.Lock()


def closed(answer: Any) -> bool:
    """주인이 그 컴퓨터에서 짝을 끊었거나 원격 앱을 껐다는 거절인가. 잠깐 답하지 못한 것과 가른다 - 이때는 먼저 읽어 둔 것도 앱에 주지 않는다."""
    return isinstance(answer, (pc_home.LinkRefused, pc_home.SwitchedOff)) or (
        isinstance(answer, tasks.TaskError) and (getattr(answer, "extra", None) or {}).get("code") == "computer_unlinked")


def _refusal(kind: type[tasks.TaskError], text: str, **extra: Any) -> tasks.TaskError:
    exc = kind(text)
    exc.extra = {key: value for key, value in extra.items() if value not in (None, [], "")}
    return exc


@dataclass
class Route:
    """호출 하나가 가는 컴퓨터(`home`)와 그 사람에게 연결된 컴퓨터 모두(`linked`, `pc_home.computers` 의 줄)."""
    conn: dict[str, Any]
    home: dict[str, Any]
    linked: list[dict[str, Any]]
    asked: bool = False                                           # 앱이 이름이나 id 로 골랐다
    spent: dict[str, bool] = field(default_factory=lambda: {"charged": False})

    # ── 컴퓨터의 이름 ──
    @property
    def several(self) -> bool:
        return len(self.linked) > 1

    @property
    def label(self) -> str:
        return links.label(self.home, self.linked)

    @property
    def quoted(self) -> str:
        return links.quoted(self.home, self.linked)

    def rest(self) -> list[dict[str, Any]]:
        return [row for row in self.linked if row["device"] != self.home["device"]]

    def told(self, answer: Any, *, listing: bool = False) -> Any:
        """답에 컴퓨터의 이름을 단다 - 여러 대가 연결됐거나 앱이 컴퓨터를 골랐을 때만이다. 사람에게 물을 말에도 어느 컴퓨터인지 들어간다. `listing` 은 다른 컴퓨터도 보라고 이름을 함께 준다."""
        if not isinstance(answer, dict) or not (self.asked or self.several):
            return answer
        out = {**answer, "computer": self.label}
        if listing and self.several:
            out["other_computers"] = [links.label(row, self.linked) for row in self.rest()]
        # 할 일의 제목에도 같은 문구가 들어갈 수 있다. 컴퓨터 표시는 첫 줄에서만 찾는다.
        if (answer.get("confirmation_required") is True and isinstance(answer.get("question"), str)
                and isinstance(answer.get("question_ko"), str) and 'Computer: "' not in answer["question"].partition("\n")[0]):
            out["question"], out["question_ko"] = pa_questions.on_computer((answer["question"], answer["question_ko"]), self.home.get("name") or self.home["device"])
        return out

    def key(self) -> dict[str, str]:
        """사람의 허락이 묶이는 컴퓨터 - 한 컴퓨터에서 하라는 "예" 로 다른 컴퓨터에서 시작하지 못한다. 한 대뿐이면 묶을 것이 없다."""
        return {"computer": self.home["device"]} if self.several else {}

    # ── 부르기 ──
    async def call(self, op: str, args: dict[str, Any], *, item: Optional[str] = None, request_id: Optional[str] = None,
                   bot: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """그 컴퓨터에 시키고 답을 준다. `item` 은 이미 있는 대화 · 스레드 · 맡은 프로젝트의 id 다."""
        if item is not None and not self.asked and self.several:
            with _PLACES_LOCK:
                known = _PLACES.get((self.home["person"], item))
            self.home = next((row for row in self.linked if row["device"] == known), self.home)
        try:
            result = await self._send(op, args, request_id=request_id, bot=bot)
        except (tasks.NotFound, pc_home.HomeOffline, pc_home.LinkRefused) as exc:
            missing = await self._find(op, item) if item is not None and not self.asked else None
            if missing is not None:
                raise await self.why(exc, op, missing=missing) from None
            if item is None or self.asked:
                raise await self.why(exc, op) from None
            try:
                result = await self._send(op, args, request_id=request_id, bot=bot)
            except tasks.TaskError as again:
                raise await self.why(again, op) from None
        except tasks.TaskError as exc:
            if isinstance(exc, pc_home.RemoteExecutionUnavailable) and op in pc_home.OPS_READ:
                # 읽은 답을 보내던 중에 주인이 끊어도 이 오류로 온다(PC 의 503). 잠깐 바쁜 것인지 끊은 것인지 한 번 묻는다.
                alive = await self.ask(self.home, "ping", {})
                exc = alive if closed(alive) else exc
            raise self._named(exc, op) from None
        if not op.startswith("project_"):                        # 프로젝트의 id 는 폴더의 길에서 나와 두 컴퓨터에서 같을 수 있다 - 기억하지 않고 기본 컴퓨터부터 본다
            self.remember(item)
        return result

    def remember(self, *items: Any) -> None:
        """이 컴퓨터에 있는 대화들 - 여러 대가 연결됐을 때만 기억한다."""
        if not self.several:
            return
        with _PLACES_LOCK:
            for item in items:
                if isinstance(item, str) and item:
                    _PLACES[(self.home["person"], item)] = self.home["device"]
                    _PLACES.move_to_end((self.home["person"], item))
            while len(_PLACES) > REMEMBERED:
                _PLACES.popitem(last=False)

    async def _send(self, op: str, args: dict[str, Any], **more: Any) -> dict[str, Any]:
        used: dict[str, Any] = {}
        try:
            stay = self.asked or op in pc_home.OPS_PROJECT_TODOS
            return await pc_home.call_home(self.conn, op, args, target_home=self.home, used_home_out=used, _budget_state=self.spent, stay=stay, **more)
        finally:
            if used and used["home"] != self.home["home"]:       # 기본 컴퓨터가 짝을 끊었고 사람이 새로 승인한 컴퓨터가 있다
                self.linked = await asyncio.to_thread(pc_home.computers, used["person"], used["tenant"])
                self.home = next((row for row in self.linked if row["home"] == used["home"]), used)
            _heard(self.home, used)

    async def ask(self, row: dict[str, Any], op: str, args: dict[str, Any], seconds: float = ASK_SECONDS, **more: Any) -> dict[str, Any] | tasks.TaskError:
        """연결된 컴퓨터 하나에 읽기로 묻는다 - 답이거나, 답하지 못한 까닭이다. 한 대가 조용해도 나머지를 기다리게 하지 않는다."""
        used: dict[str, Any] = {}
        try:
            async with asyncio.timeout(seconds):
                return await pc_home.call_home(self.conn, op, args, target_home=row, used_home_out=used, stay=True, **more)
        except TimeoutError:
            return pc_home.HomeTimeout("This computer did not answer in time")
        except tasks.TaskError as exc:
            if op == "ping" and isinstance(exc, pc_home.LinkRefused):
                await asyncio.to_thread(pc_home.forget, row)
            return exc
        finally:
            _heard(row, used)

    async def ask_rest(self, op: str, args: dict[str, Any], seconds: float = ASK_SECONDS) -> list[tuple[dict[str, Any], dict[str, Any] | tasks.TaskError]]:
        rows = self.rest()
        return list(zip(rows, await asyncio.gather(*(self.ask(row, op, args, seconds) for row in rows))))

    async def computers(self, *, answered: bool = True) -> list[dict[str, Any]]:
        """연결된 컴퓨터마다 한 줄 - 켜져 있는지 나란히 묻는다. 방금 답한(`answered`) 이 컴퓨터에는 다시 묻지 않는다."""
        rows = [row for row in self.linked if not answered or row["device"] != self.home["device"]]
        state = dict(zip((row["device"] for row in rows), map(reach, await asyncio.gather(*(self.ask(row, "ping", {}) for row in rows)))))
        return [{**shown(row), **state.get(row["device"], {"online": True, "linked": True})} for row in self.linked]

    async def _find(self, op: str, item: str) -> Optional[list[dict[str, Any]]]:
        """그 대화가 있는 다른 컴퓨터로 옮겨 간다 → None. 어디에도 없으면 묻지 못한 컴퓨터들이다."""
        if op.startswith("project_"):
            read: tuple[str, dict[str, Any]] = ("project_status", {})      # 하나를 읽으면 주인의 말을 읽은 것으로 적는다 - 목록만 본다
        elif op.startswith("thread_"):
            read = ("thread_get", {"thread_id": item, "after": None, "wait": 0})
        else:
            read = ("chat_get", {"sid": item, "after": 0, "wait": 0})
        silent = []
        for row, answer in await self.ask_rest(*read, seconds=SEEK_SECONDS):
            if isinstance(answer, tasks.TaskError):
                silent += [row] if answer.status >= 500 or isinstance(answer, tasks.TooManyRequests) else []
            elif op.startswith("project_") and not any(one.get("project_id") == item for one in answer["data"].get("projects") or ()):
                continue
            else:
                self.home = row
                return None
        return silent

    # ── 안 될 때 할 말 ──
    def _named(self, exc: tasks.TaskError, op: str) -> tasks.TaskError:
        if isinstance(exc, (pc_home.HomeTimeout, pc_home.RemoteExecutionUnavailable)) and op not in pc_home.OPS_READ:
            # 쓰기를 마친 뒤 주인이 짝을 끊었을 수도 있다. 이름도, 다른 컴퓨터로 보내라는 안내도 붙이지 않는다.
            return _refusal(type(exc), "Do not resend this request. Check whether it was applied.", code="submission_unknown")
        if self.asked or self.several:
            exc.args = (str(exc).replace("Your owner's computer", self.quoted, 1),)
            exc.extra = {**exc.extra, "computer": self.label}
        return exc

    async def why(self, exc: tasks.TaskError, op: str, *, missing: Optional[list[dict[str, Any]]] = None) -> tasks.TaskError:
        """`missing` 은 이미 있는 대화를 다른 컴퓨터에서도 찾지 못했다는 뜻이고, 값은 묻지 못한 컴퓨터들이다."""
        if isinstance(exc, pc_home.LinkRefused):
            # 이 도구를 모르는 옛 앱도 짝이 끊긴 것과 같은 403 이다 - 짝이 살아 있으면 앱이 옛것이다
            alive = await self.ask(self.home, "ping", {}, seconds=PING_SECONDS)
            if not isinstance(alive, tasks.TaskError):
                return await self._outdated(op, starts=missing is None)
            if not isinstance(alive, pc_home.LinkRefused):
                return self._named(alive, "ping")
            if not self.several:
                return exc
            return await self._elsewhere(tasks.Conflict, "computer_unlinked", f"{self.quoted} refused the link to your owner's workspace. "
                                         f"It may have been disconnected in Nabla on that computer. {AGAIN_HOW}{'. ' + NEW_MAIN_HOW if self.home['main'] else ''}",
                                         starts=missing is None)
        if isinstance(exc, pc_home.HomeOffline) and self.several:
            return await self._elsewhere(pc_home.HomeOffline, "computer_offline", f"{self.quoted} is offline in Nabla Connect. Start Nabla on that computer and try again",
                                         starts=missing is None)
        if isinstance(exc, tasks.NotFound) and missing:
            names = ", ".join(links.quoted(row, self.linked) for row in missing)
            exc.args = (f"{str(exc).rstrip('.')}. It may be on {names}, which did not answer. Start Nabla there and try again",)
        return self._named(exc, op)

    async def _outdated(self, op: str, *, starts: bool) -> tasks.TaskError:
        version = self.home.get("version")
        label_op = "agent_create with turn_on" if op == "agent_create_live" else op
        has = f"Nabla {version}, which does not have {label_op} yet" if version else f"an older Nabla that does not have {label_op} yet"
        # project_status를 아는 0.7.9도 할 일은 못 쓴다. 다른 PC가 이 보드를 쓸 수 있다고 짐작하지 않는다.
        if op in pc_home.OPS_PROJECT_TODOS:
            return _refusal(tasks.Conflict, f"{self.quoted} has {has}. {UPDATE_HOW}",
                            code="computer_outdated", computer=self.label, computer_version=version)
        if op in ("team_create", "agent_create_live"):
            able = [
                row for row, answer in await self.ask_rest("overview", {})
                if isinstance(answer, dict) and op in ((answer.get("data") or {}).get("ops") or ())
            ]
            names = [links.label(row, self.linked) for row in able]
            text = f"{self.quoted} has {has}. {UPDATE_HOW}"
            if able and starts:
                listed = ", ".join(described(row, self.linked) for row in able)
                text += f'. On now and able to do this: {listed}. Pass computer "{names[0]}" to use it'
            return _refusal(tasks.Conflict, text, code="computer_outdated", computer=self.label, computer_version=version, other_computers=names)
        probe = ("project_status", {}) if op.startswith("project_") else ("thread_list", {"status": None, "limit": "1"}) if op.startswith("thread_") else ("ping", {})
        return await self._elsewhere(tasks.Conflict, "computer_outdated", f"{self.quoted} has {has}. {UPDATE_HOW}", probe=probe, version=version, starts=starts)

    async def _elsewhere(self, kind: type[tasks.TaskError], code: str, text: str, *, probe: tuple[str, dict[str, Any]] = ("ping", {}), version: Optional[str] = None,
                         starts: bool = True) -> tasks.TaskError:
        """거절에 지금 대신 할 수 있는 컴퓨터를 붙인다. 옮기는 것은 앱이 `computer` 를 적을 때뿐이다."""
        able = [row for row, answer in await self.ask_rest(*probe) if not isinstance(answer, tasks.TaskError)]
        names = [links.label(row, self.linked) for row in able]
        if able and starts:
            listed = ", ".join(described(row, self.linked) for row in able)
            text += f'. On now and able to do this: {listed}. Pass computer "{names[0]}" to use it'
        return _refusal(kind, text, code=code, computer=self.label, computer_version=version, other_computers=names)


def _heard(row: dict[str, Any], used: Mapping[str, Any]) -> None:
    """방금 온 답에 그 컴퓨터가 댄 이름과 버전(`call_home` 의 `used_home_out`) - 이 호출의 답과 오류에서 곧바로 쓴다."""
    row.update({key: used[key] for key in ("name", "os", "version") if used.get(key)})


def _facts(row: Mapping[str, Any]) -> list[str]:
    return [part for part in (row.get("os"), f"Nabla {row['version']}" if row.get("version") else None) if part]


def described(row: Mapping[str, Any], linked: list[dict[str, Any]]) -> str:
    """`"Laptop" (Windows, Nabla 0.7.1)`."""
    return links.quoted(row, linked) + (f" ({', '.join(_facts(row))})" if _facts(row) else "")


def reach(answer: Any) -> dict[str, Any]:
    """`ping` 의 답 → 봇이 읽는 `{online, linked}`. 제때 답하지 않은 컴퓨터는 꺼졌는지 모르므로 `online` 이 null 이다."""
    if not isinstance(answer, tasks.TaskError):
        return {"online": True, "linked": True}
    return {"online": False if isinstance(answer, pc_home.HomeOffline) else True if isinstance(answer, pc_home.LinkRefused) else None,
            "linked": not isinstance(answer, pc_home.LinkRefused)}


def shown(row: Mapping[str, Any]) -> dict[str, Any]:
    """봇이 읽는 컴퓨터 한 줄. 이름을 모르면 `name` 이 없다. `computer` 인자에는 `name` 이나 `id` 를 적는다."""
    return {**{key: row[key] for key in ("name", "os", "version") if row.get(key)}, "id": row["device"], "main": row["main"]}


async def route(conn: dict[str, Any], computer: Any = None) -> Optional[Route]:
    """이 호출이 갈 컴퓨터. 연결된 컴퓨터가 없으면 None 이고 부르는 쪽이 이 설치에서 한다. `computer` 를 적었는데 그리로 갈 수 없으면 까닭을 말하는 거절이다."""
    if computer is not None and (not isinstance(computer, str) or not computer.strip() or len(computer) > COMPUTER_CHARS):
        raise tasks.Invalid("computer is a linked computer's name or id")
    who = await asyncio.to_thread(pc_home.person_and_tenant, conn)
    if who is None:
        if computer is not None:
            raise tasks.Invalid(NOT_HERE)
        return None
    linked = await asyncio.to_thread(pc_home.computers, *who)
    if computer is not None and linked:
        return Route(conn, pick(computer, linked), linked, asked=True)
    if not linked and not await asyncio.to_thread(pc_home.has_home_or_pending, conn):
        if computer is not None:
            raise tasks.Conflict(pc_home.NOT_PAIRED)
        return None
    spent = {"charged": False}
    home = await pc_home.resolve_live_home(conn, _budget_state=spent)
    if home is None:
        if computer is not None:
            raise tasks.Conflict(pc_home.NOT_PAIRED)
        return None
    linked = await asyncio.to_thread(pc_home.computers, *who)
    if computer is not None:
        return Route(conn, pick(computer, linked), linked, asked=True, spent=spent)
    return Route(conn, next((row for row in linked if row["home"] == home["home"]), home), linked, spent=spent)


def pick(computer: str, linked: list[dict[str, Any]], others: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """앱이 적은 이름이나 id 의 연결된 컴퓨터. 없거나 여럿이면 되묻는 거절이다. `others` 는 연결을 청하는 `pc_pair` 만 준다 - 이 앱이 이름을 아는, 연결되지 않은 컴퓨터다."""
    found = links.find(linked, computer) or links.find(list(others), computer)
    if len(found) == 1:
        return found[0]
    if found:
        listed = ", ".join(f"{row['device']} ({', '.join([*_facts(row), 'not linked' if 'main' not in row else 'main' if row['main'] else 'not main'])})" for row in found)
        raise _refusal(tasks.Invalid, f"More than one {'linked ' if 'main' in found[0] else ''}computer has that name. Ask your owner which one, and pass its id: {listed}",
                       code="computer_ambiguous", other_computers=[row["device"] for row in found])
    names = [links.label(row, linked) for row in linked]
    raise _refusal(tasks.Invalid, "No linked computer has that name or id. Linked now: " + ", ".join(f'"{name}"' for name in names) + ". " + LINK_HOW,
                   code="computer_unknown", other_computers=names)
