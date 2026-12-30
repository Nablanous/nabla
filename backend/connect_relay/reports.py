"""사람이 보내기로 한 신고와 하루 요약, 그 컴퓨터의 목록과 삭제(D897)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import sqlite3
from asyncio import sleep
from collections import Counter, OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, AsyncIterator, Callable, Literal, TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.requests import ClientDisconnect

from backend.connect_protocol import b64url_decode, b64url_encode
from backend.connect_relay.config import RelayConfig
from backend.connect_relay.hooks import _source
from backend.connect_relay.insights_store import DAY, InsightsStore, Refused

MAX_SOURCES = 4096
MAX_BODIES = 32
MAX_PER_SOURCE = 4
MAX_PENDING = 16
MAX_PER_MINUTE = 600
BODY_TIMEOUT = 10
CLEAN_INTERVAL = 3600
CLEAN_RETRY = 60
_ResultT = TypeVar("_ResultT")

# 이름의 목록은 보내는 앱이 안다. 새 모델과 기능이 생겨도 릴레이를 먼저 올릴 필요가 없다.
Name = Annotated[str, Field(max_length=96, pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.:+-]*$")]
Text = Annotated[str, Field(pattern=r"^[^\x00-\x08\x0b-\x1f\x7f-\x9f]*$")]
Count = Annotated[int, Field(ge=0, le=10**9)]
Tokens = Annotated[int, Field(ge=0, le=10**12)]
Area = Literal["chat", "agents", "teams", "routines", "workspace", "inbox", "studio", "apps", "browser",
               "computer_use", "computers", "memory", "labs", "settings", "install", "update", "other"]


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class _App(_Strict):
    version: Name
    commit: Annotated[str, Field(max_length=64, pattern=r"^[A-Za-z0-9._-]*$")]
    os: Name
    os_version: Annotated[Text, Field(max_length=96)]
    arch: Name
    surface: Name
    lang: Name


class _Agent(_Strict):
    provider: Name
    model: Name


class _Envelope(_Strict):
    version: int = Field(alias="schema", ge=1, le=1)
    app: _App


class Report(_Envelope):
    id: str = Field(pattern=r"^rep_[0-7][0-9A-HJKMNP-TV-Z]{25}$")
    by: Literal["agent", "person"]
    kind: Literal["bug", "missing"]
    area: Area
    severity: Literal["blocks", "slows", "minor"]
    title: Text = Field(min_length=1, max_length=120)
    happened: Text = Field(min_length=1, max_length=600)
    expected: Text = Field(default="", max_length=300)
    steps: list[Annotated[Text, Field(max_length=160)]] = Field(default_factory=list, max_length=6)
    workaround: Text = Field(default="", max_length=300)
    tool: Name | None = None
    code: Name | None = None
    agent: _Agent | None = None
    excerpt: Text | None = None

    @field_validator("excerpt")
    @classmethod
    def _short_excerpt(cls, value: str | None) -> str | None:
        if value is not None and len(value.encode("utf-8")) > 16 * 1024:
            raise ValueError("too_long")
        return value


class _Open(_Strict):
    starts: Count
    minutes: Count
    start_ms: Count


class _Have(_Strict):
    agents: Count
    teams: Count
    routines: Count
    projects: Count
    organizations: Count
    computers: Count
    apps: Count


class _Result(_Strict):
    done: Count
    failed: Count


class _Turns(_Agent, _Result):
    stopped: Count
    tokens_in: Tokens
    tokens_out: Tokens
    seconds: Count


class _Runs(_Strict):
    team: _Result
    routine: _Result
    swarm: _Result


class _First(_Strict):
    agent_signed_in: bool
    answer: bool


class _Problem(_Strict):
    code: Name
    area: Area
    count: Count


class _Update(_Strict):
    previous: Name = Field(alias="from")
    ok: bool


class Summary(_Envelope):
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    open: _Open
    have: _Have
    turns: list[_Turns] = Field(max_length=32)
    runs: _Runs
    used: list[Name] = Field(max_length=64)
    first: _First
    problems: list[_Problem] = Field(max_length=64)
    update: _Update | None = None


_INSTALL = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})\.([A-Za-z0-9_-]{43})=?", re.ASCII | re.IGNORECASE)


def _identity(request: Request) -> tuple[str, bytes]:
    values = request.headers.getlist("x-nabla-install")
    match = _INSTALL.fullmatch(values[0]) if len(values) == 1 else None
    if not match:
        raise Refused(400, "bad_install")
    install, encoded = match.groups()
    key = b64url_decode(encoded)
    if b64url_encode(key) != encoded:
        raise Refused(400, "bad_install")
    return install.lower(), hashlib.sha256(key).digest()


def _answer(status: int, **content) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if status in (429, 503):
        headers["Retry-After"] = "3600" if content.get("detail") == "full" else "60"  # 하루의 몫은 1분 뒤에 비지 않는다.
    return JSONResponse(content, status, headers)


async def _body(request: Request, limit: int) -> bytearray:
    size = request.headers.get("content-length")
    if size and (len(size) > 10 or not size.isascii() or not size.isdigit() or int(size) > limit):
        raise Refused(413, "too_large")
    data = bytearray()
    try:
        async with asyncio.timeout(BODY_TIMEOUT):
            async for chunk in request.stream():
                if len(data) + len(chunk) > limit:
                    raise Refused(413, "too_large")
                data.extend(chunk)
    except (TimeoutError, ClientDisconnect):
        raise Refused(408, "too_slow") from None
    return data


def _validate(data: bytearray, model: type[Report] | type[Summary], now: int) -> Report | Summary | JSONResponse:
    try:
        item = model.model_validate_json(data)
    except ValidationError as exc:
        # 모르는 칸 이름도 바깥에서 온 글이다. 계약에 있는 맨 위 칸만 가리킨다.
        names = {field.alias or name for name, field in model.model_fields.items()}
        fields = {loc[0] if loc and loc[0] in names else "body"
                  for loc in (e["loc"] for e in exc.errors(include_input=False, include_context=False, include_url=False))}
        return _answer(422, detail="invalid", fields=sorted(fields))
    if isinstance(item, Summary):
        today = datetime.fromtimestamp(now, timezone.utc).date()
        try:
            if not -30 <= (date.fromisoformat(item.day) - today).days <= 1:
                raise ValueError
        except ValueError:
            return _answer(422, detail="invalid", fields=["day"])
    return item


class _Sources:
    """로그인과 별개인 두 이동창. 하루 동안 쓰지 않았거나 표가 차면 가장 오래 쓰지 않은 주소부터 잊는다."""

    def __init__(self):
        self.hits: OrderedDict[str, deque[int]] = OrderedDict()
        self.all: deque[int] = deque(maxlen=MAX_PER_MINUTE)

    def take(self, source: str, now: int) -> deque[int]:
        while self.hits:
            oldest, times = next(iter(self.hits.items()))
            if times and times[-1] > now - DAY:
                break
            del self.hits[oldest]
        if source not in self.hits:
            if len(self.hits) >= MAX_SOURCES:
                self.hits.popitem(last=False)
            self.hits[source] = deque()
        times = self.hits[source]
        self.hits.move_to_end(source)
        while times and times[0] <= now - DAY:
            times.popleft()
        if len(times) >= 300 or (len(times) >= 30 and times[-30] > now - 60):
            raise Refused(429, "rate_limited")
        # 주소가 아무리 많아도 신고가 터널의 몫을 빼앗지 않는다. 다시 보낸 것도 세고, 제 몫을 넘긴 주소의 것은 위에서 돌아가 남의 몫을 쓰지 않는다.
        if len(self.all) == MAX_PER_MINUTE and self.all[0] > now - 60:
            raise Refused(503, "busy")
        self.all.append(now)
        times.append(now)
        return times


class _Worker:
    """SQLite 연결은 이 일꾼 안에서만 열고 쓰고 닫는다."""

    def __init__(self, folder: Path, clock: Callable[[], float]):
        self.folder = folder
        self.clock = clock
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="insights")
        self.store: InsightsStore | None = None
        self.pending = 0

    def _open(self) -> InsightsStore:
        # 뜰 때 열지 못했어도 다음 일이 다시 연다.
        if self.store is None:
            self.store = InsightsStore(self.folder)
        return self.store

    def _prune(self) -> None:
        self._open().prune(int(self.clock()))

    async def clean(self) -> bool:
        try:
            await asyncio.get_running_loop().run_in_executor(self.pool, self._prune)
            return True
        except (sqlite3.Error, OSError, Refused):
            logging.getLogger(__name__).warning("Could not clean the insights store")
            return False

    async def keep(self) -> None:
        while True:
            await sleep(CLEAN_INTERVAL if await self.clean() else CLEAN_RETRY)

    async def run(self, work: Callable[..., _ResultT], *args, **kwargs) -> _ResultT:
        if self.pending >= MAX_PENDING:
            raise Refused(503, "busy")
        future = asyncio.get_running_loop().run_in_executor(self.pool, lambda: work(self._open(), *args, **kwargs))
        self.pending += 1

        def done(result: asyncio.Future) -> None:
            self.pending -= 1
            if not result.cancelled():
                result.exception()  # 요청이 먼저 끊겼을 때도 예외가 로그에 흘러가지 않는다.

        future.add_done_callback(done)
        try:
            # 연결이 끊겨도 일꾼이 마칠 때까지 그 자리를 센다.
            return await asyncio.shield(future)
        except (sqlite3.Error, OSError):
            raise Refused(503, "busy") from None

    def _close(self) -> None:
        if self.store is not None:
            self.store.close()

    async def close(self) -> None:
        try:
            await asyncio.get_running_loop().run_in_executor(self.pool, self._close)
        finally:
            self.pool.shutdown(wait=False)


@asynccontextmanager
async def reports_kept(app: FastAPI, config: RelayConfig, clock: Callable[[], float]) -> AsyncIterator[None]:
    if not config.insights:
        yield
        return
    worker = app.state.insights = _Worker(config.data_dir, clock)
    # 터널은 이 저장소가 열리고 정리되기를 기다리지 않는다.
    task = asyncio.create_task(worker.keep())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await worker.close()
        app.state.insights = None


async def _account(request: Request, require_account: Callable) -> tuple[str | None, str]:
    headers = request.headers.getlist("authorization")
    if not headers:
        return None, ""
    if len(headers) != 1:
        raise Refused(401, "sign_in_again")
    try:
        account = await require_account(request, check_entitlement=False)
    except HTTPException as exc:
        if exc.status_code >= 500 or exc.status_code == 429:
            raise Refused(503, "busy") from None
        raise Refused(401, "sign_in_again") from None
    if "@" in account.user_id:  # 메일을 sub 로 내주는 로그인은 함께 보낼 수 없다.
        raise Refused(401, "sign_in_again")
    return account.user_id, account.email


def install_reports(app: FastAPI, require_account: Callable) -> None:
    sources = _Sources()
    held: Counter[str] = Counter()
    app.state.insights = None

    async def share(request: Request, model: type[Report] | type[Summary] | None = None) -> JSONResponse:
        worker: _Worker | None = app.state.insights
        if worker is None:
            return _answer(404, detail="not_found")
        now, source = int(worker.clock()), _source(request)
        try:
            hits = sources.take(source, now)
            install, digest = _identity(request)
            if held.total() >= MAX_BODIES or held[source] >= MAX_PER_SOURCE:
                raise Refused(503, "busy")
            held[source] += 1
            try:
                if model is None:
                    await _account(request, require_account)
                    result = await worker.run(InsightsStore.mine, install, digest, request.method == "DELETE", now)
                else:
                    data = await _body(request, 32768 if model is Report else 8192)
                    item = _validate(data, model, now)
                    if isinstance(item, JSONResponse):
                        return item
                    user_id, email = await _account(request, require_account)
                    # 발췌는 30일 뒤에 따로 지울 수 있게 본문에서 뺀다.
                    body = item.model_dump_json(by_alias=True, exclude_unset=True, exclude={"excerpt"})
                    fields = ({"report_id": item.id, "excerpt": item.excerpt} if isinstance(item, Report)
                              else {"day": item.day})
                    result, replay = await worker.run(InsightsStore.save, install, digest, user_id, now,
                                                      body=body, email=email, **fields)
                    if replay and now in hits:
                        # 같은 컴퓨터의 재전송임을 확인한 뒤에만 그 요청의 자리를 돌려준다.
                        hits.remove(now)
            finally:
                held[source] -= 1
                if not held[source]:
                    del held[source]
            return _answer(200, **result)
        except Refused as exc:
            return _answer(exc.status, detail=exc.detail)

    @app.post("/v1/share/reports")
    async def reports(request: Request) -> JSONResponse:
        return await share(request, Report)

    @app.post("/v1/share/days")
    async def days(request: Request) -> JSONResponse:
        return await share(request, Summary)

    @app.get("/v1/share/mine")
    @app.delete("/v1/share/mine")
    async def mine(request: Request) -> JSONResponse:
        return await share(request)
