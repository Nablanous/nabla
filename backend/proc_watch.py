"""도는 벤더 CLI 를 지켜보는 자리(D850) - 프로세스를 띄우는 두 곳(`cli_common.run_cli` · `acp.AcpConnection`)이 여기에만 알린다.

누가 `watching(watch)` 안에서 모델을 부르면 그동안 뜬 CLI 가 그 `Watch` 에 온다: 떴다, 첫 줄을 냈다, 끝났다. 하위 에이전트와 딸린 MCP 서버까지 든 프로세스 나무로 온다. 지켜보는 이가
없으면 아무 일도 하지 않는다 - 보통 노드와 Chat 은 예전 그대로 돈다. 띄우는 쪽은 누가 왜 보는지 모르고, 보는 쪽은 어떤 CLI 가 어떻게 뜨는지 모른다.

**CPU 의 양보는 OS 마다 다르다.** POSIX 의 nice 는 몫을 줄일 뿐이라 `gentle` 이면 띄우자마자 낮춘다. Windows 의 우선순위는 앞이 다 쓰면 뒤는 하나도 못 쓴다 - 다른 프로그램이 CPU 를 꽉 채운
PC 에서 낮춰 띄운 CLI 는 15초가 지나도 첫 줄을 못 냈다(보통이면 1 ~ 8초, 12-25 실측). 그래서 보통으로 띄우고, 언제 양보할지는 지켜보는 쪽이 정한다(`Proc.step_back`).

**한 프로세스를 여러 호출이 함께 쓸 수도 있다**(`Crowd`, D853). 그러면 저마다의 몫을 저마다를 지켜보는 이에게 보인다 - 보는 쪽에는 호출마다 프로세스가 하나씩 있는 것과 같다.

메모리는 나무 전체로 잰다. Windows 는 호출마다 있는 Job Object 가 그 수를 이미 세고 있고(커밋), Linux 는 `/proc` 을 한 번 훑는다(나눠 쓰는 쪽은 뺀다). macOS 는 `ps` 의 값이라 여럿이
나눠 쓰는 쪽이 겹쳐 든다 - 조금 크게 센다. 못 재면 없는 것이지 0 이 아니다.
"""
from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import sys
import threading
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterable, Iterator, NamedTuple, Optional

from backend import _winexec

log = logging.getLogger("nabla.proc_watch")

NICE = 5                            # POSIX 의 낮은 우선순위 - CPU 가 모자랄 때 보통의 3분의 1쯤을 받는다
PS_TIMEOUT_S = 5.0


class Use(NamedTuple):
    """나무 하나가 쓰는 것."""

    memory: int                         # 지금의 메모리(바이트)
    cpu: Optional[float] = None         # 지금까지 쓴 CPU 시간(초) - Windows 에서만 안다


class Watch:
    """지켜보는 쪽이 물려받는다. 모두 이벤트 루프에서 불리므로 막지 않는다. 한 호출이 CLI 를 여럿 띄울 수 있다(모델을 갈아타며 다시 부를 때)."""

    gentle = False                      # CPU 가 모자라면 사람이 쓰는 앱에 양보해도 되는 일이다

    def started(self, proc: "Proc") -> None:
        """CLI 가 떴다."""

    def spoke(self, proc: "Proc") -> None:
        """첫 줄을 냈다 - 켜지는 일이 끝났다."""

    def ended(self, proc: "Proc") -> None:
        """끝났다. 이때까지는 `peak` 를 읽을 수 있다."""


_watching: ContextVar[Optional[Watch]] = ContextVar("nabla_proc_watch", default=None)


@contextlib.contextmanager
def watching(watch: Optional[Watch]) -> Iterator[None]:
    token = _watching.set(watch)
    try:
        yield
    finally:
        _watching.reset(token)


class Proc:
    """지켜보는 CLI 하나 - 뿌리 프로세스와 그 나무."""

    among = 1                           # 이 프로세스를 나눠 쓰는 호출의 수

    def __init__(self, pid: int, tree: Any, watch: Watch):
        self.pid = pid
        self._tree = tree if hasattr(tree, "memory") else None
        self._watch: Optional[Watch] = watch
        self._quiet = True
        self._back = False
        self._lock = threading.Lock()       # 재는 스레드가 읽는 사이에 호출이 끝나 핸들이 닫히지 않게 한다

    def memory(self) -> Optional[tuple[int, int]]:
        """(지금, 가장 많았을 때) 바이트 - 나무를 세는 손잡이가 있을 때만."""
        with self._lock:
            return self._tree.memory() if self._tree is not None else None

    def peak(self) -> Optional[int]:
        got = self.memory()
        return got[1] if got is not None else None

    def use(self) -> Optional[Use]:
        with self._lock:
            got = self._tree.memory() if self._tree is not None else None
            return Use(got[0], self._tree.cpu_seconds()) if got is not None else None

    def step_back(self, back: bool) -> None:
        """CPU 를 사람이 쓰는 앱에 양보하거나 그만둔다 - 자손도 모두 따른다. Windows 에서만 한다."""
        with self._lock:
            if self._tree is not None and back != self._back:
                self._back = back
                self._tree.step_back(back)

    # ── 띄우는 쪽이 부른다 ──
    def spoke(self) -> None:
        if self._quiet:
            self._quiet = False
            self._tell("spoke")

    def end(self) -> None:
        """나무의 손잡이를 닫기 **전에** 부른다."""
        self._tell("ended")
        self._watch = None
        self.step_back(False)               # 에이전트가 켜 두고 간 프로그램이 양보하던 채로 남지 않는다
        with self._lock:
            self._tree = None

    def _tell(self, what: str) -> None:
        if self._watch is None:
            return
        try:
            getattr(self._watch, what)(self)
        except Exception as exc:  # noqa: BLE001 — 지켜보는 쪽의 고장이 모델 호출을 죽이지 않는다
            log.warning("a process watcher failed on %s: %s", what, exc)


class Crowd(Watch):
    """여러 호출이 함께 쓰는 프로세스 하나(D853) - 이것이 지켜보는 동안 뜬 것이 그 프로세스다. 거기 드는 호출은 저마다 `join` 으로 제 몫을 받는다."""

    gentle = True

    def __init__(self) -> None:
        self.proc: Optional[Proc] = None
        self._shares: list["Share"] = []
        self._given = 0.0                   # 이미 나눠 준 CPU 시간(초)
        self._dividing = threading.Lock()   # 재는 스레드가 나누는 사이에 누가 들고 나지 않게 한다

    def started(self, proc: Proc) -> None:
        self.proc = proc

    def ended(self, proc: Proc) -> None:
        self.proc = None

    def __len__(self) -> int:
        return len(self._shares)

    def join(self) -> Optional["Share"]:
        """지금 부르는 호출이 이 프로세스에 든다. 그 호출을 지켜보는 이가 없으면 None. 받은 것은 첫 줄에 `spoke`, 끝에 `end` 를 부른다."""
        watch = _watching.get()
        if watch is None or self.proc is None:
            return None
        share = Share(self, self.proc.pid, watch)
        with self._dividing:
            self._shares.append(share)
        share._tell("started")
        return share

    def leave(self, share: "Share") -> None:
        with self._dividing:
            self._shares = [s for s in self._shares if s is not share]

    def divide(self, share: "Share") -> Optional[Use]:
        """그 호출의 몫 - 메모리는 지금 든 수로 고르게 나눈 것이고, CPU 는 든 동안 쓴 것을 그때그때 나눠 쌓은 것이다. 나갔거나 프로세스가 끝났으면 None."""
        with self._dividing:
            used = self.proc.use() if self.proc is not None and any(s is share for s in self._shares) else None
            if used is None:
                return None
            if used.cpu is not None:
                for one in self._shares:
                    one.cpu += (used.cpu - self._given) / len(self._shares)
                self._given = used.cpu
            return Use(used.memory // len(self._shares), None if used.cpu is None else share.cpu)


class Share(Proc):
    """함께 쓰는 프로세스에서 호출 하나의 몫 - 지켜보는 이는 이것을 그 호출의 프로세스로 본다."""

    def __init__(self, crowd: Crowd, pid: int, watch: Watch):
        super().__init__(pid, None, watch)
        self._crowd = crowd
        self.cpu = 0.0
        self._most = 0

    @property
    def among(self) -> int:                 # type: ignore[override]
        return max(1, len(self._crowd))

    def use(self) -> Optional[Use]:
        used = self._crowd.divide(self)
        self._most = max(self._most, used.memory if used is not None else 0)
        return used

    def memory(self) -> Optional[tuple[int, int]]:
        used = self.use()
        return (used.memory, self._most) if used is not None else None

    def step_back(self, back: bool) -> None:
        """우선순위는 프로세스의 것이라 함께 쓰는 모두가 따른다."""
        if (proc := self._crowd.proc) is not None:
            proc.step_back(back)

    def end(self) -> None:
        """이 호출만 나간다 - 프로세스는 남은 호출들의 것이다."""
        self._tell("ended")
        self._watch = None
        self._crowd.leave(self)


def begin(pid: Optional[int], tree: Any = None) -> Optional[Proc]:
    """방금 띄운 CLI 를 지켜보는 이에게 알린다. 지켜보는 이가 없으면 None. 받은 것은 첫 줄에 `spoke`, 끝에 `end` 를 부른다."""
    watch = _watching.get()
    if watch is None or not pid:
        return None
    if watch.gentle and not _winexec.WINDOWS:
        with contextlib.suppress(OSError, AttributeError):       # 벌써 끝났거나 바꿀 수 없다 - 보통 우선순위로 돈다
            os.setpriority(os.PRIO_PROCESS, pid, max(NICE, os.getpriority(os.PRIO_PROCESS, pid)))       # 이미 더 낮은 것을 올리지 않는다
    proc = Proc(int(pid), tree, watch)
    proc._tell("started")
    return proc


# ── 재기 ─────────────────────────────────────────────────────────────────
def measure(procs: Iterable[Proc]) -> dict[Proc, Use]:
    """나무마다 지금 쓰는 것. 못 잰 것은 빠진다. 파일을 읽거나 `ps` 를 띄우니 이벤트 루프 밖에서 부른다."""
    rows = list(procs)
    if not rows:
        return {}
    if _winexec.WINDOWS:
        return {proc: got for proc in rows if (got := proc.use()) is not None}
    try:
        table = _table()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log.debug("process memory was not measured: %s", exc)
        return {}
    children: dict[int, list[int]] = {}
    for pid, (parent, _) in table.items():
        children.setdefault(parent, []).append(pid)
    return {proc: Use(_sum(table, children, proc.pid) // proc.among) for proc in rows if proc.pid in table}


def _table(platform: str = sys.platform, proc: Path = Path("/proc"), page: Optional[int] = None) -> dict[int, tuple[int, int]]:
    """이 PC 의 프로세스마다 (부모, 쓰는 바이트)."""
    out: dict[int, tuple[int, int]] = {}
    if platform.startswith("linux"):
        page = page or os.sysconf("SC_PAGE_SIZE")
        for folder in proc.iterdir():
            if not folder.name.isdigit():
                continue
            try:
                parent = (folder / "stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()[1]      # 이름 칸에는 괄호와 빈칸이 들 수 있다
                resident, shared = (folder / "statm").read_text(encoding="ascii").split()[1:3]
                out[int(folder.name)] = int(parent), max(0, int(resident) - int(shared)) * page
            except (OSError, ValueError, IndexError):           # 훑는 사이에 끝났다
                continue
    elif platform == "darwin":
        said = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True, timeout=PS_TIMEOUT_S, stdin=subprocess.DEVNULL, check=True)
        for line in said.stdout.splitlines():
            pid, parent, rss = line.split()
            out[int(pid)] = int(parent), int(rss) * 1024
    return out


def _sum(table: dict[int, tuple[int, int]], children: dict[int, list[int]], root: int) -> int:
    """`root` 와 그 자손이 쓰는 바이트의 합."""
    total, stack, seen = 0, [root], set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        total += table[pid][1]
        stack.extend(children.get(pid, ()))
    return total
