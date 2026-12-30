"""문제 신고를 이 PC 에 보관하고 사람이 확인한 글만 보낸다(D897)."""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import secrets
import socket
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Annotated, Callable, Literal, get_args
from uuid import uuid4

import httpx
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

from backend import atomic_io, filelock, model_catalog, redact, text_clean
from backend.private_paths import private_directory

_ORIGIN = "https://connect.nablanous.com"
_DAY = 86400
_SIX_HOURS = 6 * 3600
_EXCERPT = 16 * 1024
_REPORT = 32 * 1024
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:+-]{0,95}")
_WORD = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
_EMAIL = re.compile(r"""(?<![^\s@<>"',;])[^\s@<>"',;]+@[^\s@<>"',;]+""")
# 감사와 달리 홈·데이터 별칭 뒤의 파일 이름도 남기지 않는다.
_PATH = re.compile(r"""(?i)(?:[a-z]:[\\/]|\\\\|(?:<home>|<data>|<scratch>|~)[\\/]|(?<![:\w/])/(?!/))[^"'\n\t;,]*""")
_State = Literal["new", "planned", "fixed", "closed"]
_Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ReportRefusal(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def _strip(value):
    # 보이지 않는 글자와 방향을 바꾸는 글자도 걷는다. 사람이 카드에서 볼 수 없는 글은 나가지 않는다.
    return _CONTROLS.sub("", text_clean.strip(value)[0]) if isinstance(value, str) else value


def _name(value):
    # 제어 문자를 빼서 다른 도구나 내장 모델의 이름으로 만들지 않는다.
    return "" if isinstance(value, str) and _CONTROLS.search(value) else value


_Text = Annotated[str, BeforeValidator(_strip)]
_Identifier = Annotated[str, BeforeValidator(_name)]


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True, allow_inf_nan=False)


class _Settings(_Strict):
    reports: Literal["ask", "auto", "off"]
    with_account: bool


class _Agent(_Strict):
    provider: _Identifier
    model: _Identifier


class _App(_Strict):
    version: _Text
    commit: _Text
    os: _Text
    os_version: _Text
    arch: _Text
    surface: _Text
    lang: _Text


class _Labels(_Strict):
    by: Literal["agent", "person"]
    kind: Literal["bug", "missing"]
    area: Literal["chat", "agents", "teams", "routines", "workspace", "inbox", "studio", "apps",
                  "browser", "computer_use", "computers", "memory", "labs", "settings", "install", "update", "other"]
    severity: Literal["blocks", "slows", "minor"]


class _Fields(_Labels):
    title: _Text = Field(min_length=1, max_length=120)
    happened: _Text = Field(min_length=1, max_length=600)
    expected: _Text = Field(default="", max_length=300)
    steps: list[Annotated[_Text, Field(max_length=160)]] = Field(default_factory=list, max_length=6)
    workaround: _Text = Field(default="", max_length=300)
    tool: _Identifier | None = None
    code: _Identifier | None = None
    agent: _Agent | None = None


class _Draft(_Fields):
    thread_id: _Text | None = Field(default=None, max_length=256)
    excerpt: _Text | None = None


class _Body(_Fields):
    app: _App


class _Row(_Strict):
    id: str = Field(pattern=r"^rep_[0-7][0-9A-HJKMNP-TV-Z]{25}$")
    created_at: str
    status: Literal["waiting", "queued", "sent", "not_sent"]
    state: _State | None = None
    fixed_in: str | None = None
    thread_id: str | None
    body: _Body | _Labels
    excerpt: str | None
    include_excerpt: bool = False
    with_account: bool
    account_tag: _Digest | None = None
    approved: _Digest | None = None
    queued_at: float | None = None
    due: float | None = None
    attempts: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check(self):
        if not isinstance(self.body, _Body) and self.status != "not_sent":
            raise ValueError
        if (self.include_excerpt and not self.excerpt) or (self.excerpt and len(self.excerpt.encode()) > _EXCERPT):
            raise ValueError
        if self.status == "queued" and (not self.approved or self.due is None or self.queued_at is None):
            raise ValueError
        if (self.state is not None) != (self.status == "sent"):
            raise ValueError
        return self

    def summary(self) -> dict:
        info = self.model_dump(include={"id", "created_at", "status", "state", "fixed_in", "thread_id"})
        return {**info, **{k: getattr(self.body, k, "") for k in ("title", "kind", "area", "severity")}}

    def outgoing(self) -> str:
        if not isinstance(self.body, _Body):
            return ""
        data = {"schema": 1, "id": self.id, **self.body.model_dump(exclude_none=True)}
        if self.include_excerpt:
            data["excerpt"] = self.excerpt
        text = json.dumps(data, ensure_ascii=False, indent=2)
        if len(text.encode()) > _REPORT:
            raise ReportRefusal(413, "too_large")
        return text

    def digest(self, text: str, tag: str | None) -> str:
        who = json.dumps([self.with_account, tag])
        return hashlib.sha256(text.encode() + b"\0" + who.encode()).hexdigest()

    def ready(self, now: float) -> bool:
        return self.status == "queued" and min(self.due, self.queued_at + 30 * _DAY) <= now

    def queue(self, now: float, tag: str | None) -> None:
        self.approved = self.digest(self.outgoing(), tag)
        self.account_tag = tag
        self.status = "queued"
        self.queued_at = self.due = now


class _Book(_Strict):
    rows: list[_Row] = Field(max_length=200)
    poll_at: float

    @model_validator(mode="after")
    def _check_ids(self):
        if len({row.id for row in self.rows}) != len(self.rows):
            raise ValueError
        return self

    def find(self, report_id: str) -> _Row:
        for row in self.rows:
            if row.id == report_id:
                return row
        raise ReportRefusal(404, "not_found")


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _load(path, model, default):
    try:
        return model.model_validate(json.loads(atomic_io.read_text(path), object_pairs_hook=_unique))
    except FileNotFoundError:
        return default
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ReportRefusal(503, "unavailable") from None


def _save(path: Path, doc: _Strict) -> None:
    atomic_io.write_json(path, doc.model_dump(), indent=None, mode=0o600)


def _report_id(now: float) -> str:
    # ULID 상위 48비트는 밀리초, 아래 80비트는 무작위다.
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    value = (int(now * 1000) << 80) | secrets.randbits(80)
    return "rep_" + "".join(alphabet[(value >> shift) & 31] for shift in range(125, -1, -5))


def _local_names() -> re.Pattern:
    names = {socket.gethostname(), os.getenv("COMPUTERNAME"), os.getenv("HOSTNAME"),
             os.getenv("USERNAME"), os.getenv("USER")}
    try:
        names.add(getpass.getuser())
    except (OSError, KeyError):
        pass
    return re.compile("|".join(re.escape(n) for n in sorted(filter(None, names), key=len, reverse=True)) or r"(?!)", re.I)


def _clean(root: Path, draft: _Draft, app: _App) -> _Body:
    local = _local_names()

    def clean(text: str) -> str:
        text = redact.audit_text(text, data_root=root)
        text = redact._RE_EXTRA_TOKENS.sub("<redacted>", text)
        text = _PATH.sub("<path>", text)
        if redact.carries_local_path(text):
            return "<path>"
        if "@" in text:
            text = _EMAIL.sub("<redacted>", text)
        return local.sub("<redacted>", text)

    for field, limit in (("title", 120), ("happened", 600), ("expected", 300), ("workaround", 300)):
        setattr(draft, field, clean(getattr(draft, field))[:limit])
    draft.steps = [clean(step)[:160] for step in draft.steps]
    if draft.thread_id and clean(draft.thread_id) != draft.thread_id:
        draft.thread_id = None
    if draft.excerpt:
        draft.excerpt = clean(draft.excerpt).encode()[:_EXCERPT].decode("utf-8", "ignore")
    for field in ("tool", "code"):
        value = getattr(draft, field)
        if value is not None and (not _WORD.fullmatch(value) or "__" in value or clean(value) != value):
            setattr(draft, field, None)
    if draft.agent:
        from backend.automations.agent_authoring import _ENGINE_DRIVER_TO_ROSTER

        catalog = model_catalog.load(use_user=False)
        agent = draft.agent
        # 엔진의 기본 이름(claude 등)은 카탈로그의 하네스 이름(claude-code 등)과 다르다.
        known = agent.provider in catalog.harnesses or agent.provider in _ENGINE_DRIVER_TO_ROSTER.values()
        if not known or not _NAME.fullmatch(agent.provider) or local.search(agent.provider):
            agent.provider = "custom"
        if (not _NAME.fullmatch(agent.model) or local.search(agent.model)
                or not any(c["model"] == agent.model for c in catalog.combos)):
            agent.model = "custom"
    for field, value in app.model_dump().items():
        value = clean(value)
        if field == "commit":
            value = value if re.fullmatch(r"[A-Za-z0-9._-]{0,64}", value) else ""
        elif field == "os_version":
            value = value[:96]
        elif not _NAME.fullmatch(value):
            value = "unknown"
        setattr(app, field, value)
    return _Body(**draft.model_dump(exclude={"thread_id", "excerpt"}), app=app)


def _duplicate(row: _Row, draft: _Draft) -> bool:
    old = row.body
    if not isinstance(old, _Body) or not draft.thread_id or row.thread_id != draft.thread_id:
        return False
    return ((old.kind, old.area, old.title) == (draft.kind, draft.area, draft.title)
            or bool(draft.tool and draft.code and (old.tool, old.code) == (draft.tool, draft.code)))


def _tag(account: dict | None) -> str | None:
    if account:
        return hashlib.sha256(account["id"].encode()).hexdigest()
    return None


class _Install(_Strict):
    install: str = Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
    install_key: str = Field(pattern=r"^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$", repr=False)
    delivered: bool = False


def _retry_delay(value: str, now: float, attempts: int) -> float:
    try:
        seconds = int(value) if value.isascii() and value.isdigit() else parsedate_to_datetime(value).timestamp() - now
        return min(_DAY, max(1, seconds))
    except (ValueError, TypeError, OverflowError, OSError):
        return min(_SIX_HOURS, 60 * 2 ** min(attempts, 9))


def _reply(response: httpx.Response) -> dict:
    # 압축을 풀며 한꺼번에 큰 메모리를 잡는 일도 막는다. 상태 200건까지 받는다.
    if response.headers.get("content-encoding", "identity") != "identity":
        return {}
    data = bytearray()
    for chunk in response.iter_bytes():
        if len(data) + len(chunk) > 64 * 1024:
            return {}
        data.extend(chunk)
    try:
        doc = json.loads(data, object_pairs_hook=_unique)
        return doc if isinstance(doc, dict) else {}
    except (ValueError, RecursionError, OverflowError):
        return {}


def _open_rows(book: _Book) -> dict[str, _Row]:
    return {row.id: row for row in book.rows if row.status == "sent" and row.state not in ("fixed", "closed")}


class ProblemReports:
    """account 는 로컬의 {id, email}, login 은 전송 직전의 {id, token} 을 준다.
    로그아웃은 None, 잠시 확인할 수 없으면 예외다.
    """

    def __init__(self, root: Path, *, clock: Callable[[], float], app_info: Callable[[], dict],
                 account: Callable[[], dict | None], login: Callable[[], dict | None],
                 transport: httpx.BaseTransport | None = None,
                 offered: bool = False):
        self._root = Path(root)
        self._clock = clock
        self._app_info = app_info
        self._account_source = account
        self._login_source = login
        self._transport = transport
        self._offered = offered is True
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lifecycle = threading.Lock()
        self._worker: threading.Thread | None = None
        try:
            folder = private_directory(self._root / "config" / "share")
            self._settings = folder / "settings.json"
            self._reports = folder / "reports.json"
            self._install = folder / "install.json"
            self._transfer = folder / "share.lock"
            self._book_lock = folder / "book.lock"
            for path in (self._transfer, self._book_lock):
                if not path.exists():
                    try:
                        atomic_io.write_bytes(path, b"", mode=0o600, create_only=True)
                    except FileExistsError:
                        pass
        except OSError:
            raise ReportRefusal(503, "unavailable") from None

    @contextmanager
    def _locked(self, path: Path):
        try:
            with filelock.exclusive(path):
                yield
        except OSError:
            raise ReportRefusal(503, "unavailable") from None

    def _read(self) -> tuple[_Settings, _Book]:
        # 파일은 통째로 바뀐다. 보내는 동안 화면이 기다리지 않도록 읽기만 하는 부름은 잠그지 않는다.
        try:
            settings = _load(self._settings, _Settings, _Settings(reports="ask", with_account=True))
            book = _load(self._reports, _Book, _Book(rows=[], poll_at=0))
        except OSError:
            raise ReportRefusal(503, "unavailable") from None
        if not self._offered and settings.reports == "auto":
            settings.reports = "ask"
        return settings, book

    @contextmanager
    def _transaction(self):
        # 전송과 함께 잡을 때는 전송이 먼저다. 망을 기다리는 동안 이 잠금은 놓는다.
        with self._locked(self._book_lock):
            yield self._read()

    def _account(self, *, sending: bool = False) -> dict | None:
        try:
            account = self._login_source() if sending else self._account_source()
            if account is None:
                return None
            # 전송용 번호와 토큰은 한 번의 조회에서 함께 받는다.
            fields = ("id", "token") if sending else ("id", "email")
            current = {name: account[name] for name in fields}
            if all(isinstance(value, str) and value for value in current.values()):
                return current
        except Exception:
            pass
        raise ReportRefusal(503, "unavailable")

    def _preferences(self, settings: _Settings) -> dict:
        account = self._account()
        return {**settings.model_dump(), "account": account["email"] if account else None,
                "usage": {"offered": self._offered, "on": False}}

    def report_mode(self) -> str:
        """엔진의 주기적인 확인에는 계정이 필요 없다."""
        settings, _ = self._read()
        return settings.reports

    def settings(self) -> dict:
        settings, _ = self._read()
        return self._preferences(settings)

    def update_settings(self, **changes) -> dict:
        with self._locked(self._transfer), self._transaction() as (settings, book):
            try:
                settings = _Settings.model_validate({**settings.model_dump(), **changes})
            except ValidationError:
                raise ReportRefusal(422, "invalid") from None
            if settings.reports == "auto" and not self._offered:
                raise ReportRefusal(409, "not_offered")
            if settings.reports == "off":
                for row in book.rows:
                    if row.status in ("waiting", "queued"):
                        row.status = "not_sent"
                        row.body = _Labels(**row.body.model_dump(include=set(_Labels.model_fields)))
                        row.thread_id = row.excerpt = row.account_tag = row.approved = None
                        row.include_excerpt = False
                _save(self._reports, book)
            _save(self._settings, settings)
            return self._preferences(settings)

    def create(self, data: dict) -> dict:
        with self._transaction() as (settings, book):
            if settings.reports == "off":
                raise ReportRefusal(409, "off")
            auto = self._offered and settings.reports == "auto"
            try:
                draft = _Draft.model_validate(data)
                if auto:
                    draft.excerpt = None
                body = _clean(self._root, draft, _App.model_validate(self._app_info()))
            except ValidationError:
                raise ReportRefusal(422, "invalid") from None
            for row in book.rows:
                if _duplicate(row, draft):
                    return {"id": row.id, "status": row.status}
            if not auto and sum(r.status == "waiting" for r in book.rows) >= 20:
                raise ReportRefusal(429, "too_many_waiting")
            now = self._clock()
            created = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            row = _Row(id=_report_id(now), created_at=created, status="waiting", body=body,
                       thread_id=draft.thread_id, excerpt=draft.excerpt, with_account=settings.with_account)
            if auto:
                row.queue(now, self._current_tag(row))
            book.rows = [row, *book.rows]
            if len(book.rows) > 200:
                # 끝난 글부터 비운다. 끝난 글이 하나도 없을 때만 가장 오래된 글을 비운다.
                done = (i for i in range(200, 0, -1) if book.rows[i].status in ("sent", "not_sent"))
                del book.rows[next(done, 200)]
            _save(self._reports, book)
            if auto:
                self._wake.set()
            return {"id": row.id, "status": row.status}

    def list_reports(self) -> list[dict]:
        _, book = self._read()
        return [row.summary() for row in book.rows]

    def _current_tag(self, row: _Row):
        return _tag(self._account()) if row.with_account else None

    def _detail(self, row: _Row) -> dict:
        text = row.outgoing()
        account = self._account() if row.status == "waiting" and row.with_account else None
        tag = _tag(account) if row.status == "waiting" else row.account_tag
        return {**row.summary(), "outgoing": text, "digest": row.digest(text, tag),
                "excerpt": {"available": bool(row.excerpt), "on": row.include_excerpt},
                "with_account": row.with_account, "account": account["email"] if account else None}

    def get(self, report_id: str) -> dict:
        _, book = self._read()
        return self._detail(book.find(report_id))

    def update(self, report_id: str, **changes) -> dict:
        if changes.keys() - {"excerpt", "with_account"} or any(type(v) is not bool for v in changes.values()):
            raise ReportRefusal(422, "invalid")
        with self._transaction() as (_, book):
            row = book.find(report_id)
            if row.status != "waiting":
                raise ReportRefusal(409, "changed")
            row.include_excerpt = bool(row.excerpt) and changes.get("excerpt", row.include_excerpt)
            row.with_account = changes.get("with_account", row.with_account)
            detail = self._detail(row)
            _save(self._reports, book)
            return detail

    def send(self, report_id: str, digest: str) -> dict:
        with self._transaction() as (settings, book):
            if settings.reports == "off":
                raise ReportRefusal(409, "off")
            row = book.find(report_id)
            tag = self._current_tag(row)
            if digest != row.digest(row.outgoing(), tag):
                raise ReportRefusal(409, "changed")
            if row.status == "waiting":
                row.queue(self._clock(), tag)
                _save(self._reports, book)
                self._wake.set()
            elif row.status not in ("queued", "sent"):
                raise ReportRefusal(409, "changed")
            return {"id": row.id, "status": row.status}

    def dismiss(self, report_id: str) -> dict:
        with self._transaction() as (_, book):
            row = book.find(report_id)
            if row.status != "waiting":
                raise ReportRefusal(409, "changed")
            row.status = "not_sent"
            _save(self._reports, book)
            return {"id": row.id, "status": row.status}

    def _request(self, method: str, install: _Install, body: bytes | None = None,
                 token: str | None = None) -> tuple[int, dict, str]:
        path = "/v1/share/reports" if method == "POST" else "/v1/share/mine"
        headers = {"X-Nabla-Install": f"{install.install}.{install.install_key}", "Accept-Encoding": "identity"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            # 요청끼리 쿠키를 물려주지 않는다. 로그인 없이 다시 보내는 경우도 마찬가지다.
            with httpx.Client(transport=self._transport, trust_env=False, follow_redirects=False, timeout=10) as client:
                with client.stream(method, _ORIGIN + path, headers=headers, content=body) as response:
                    code = response.status_code
                    data = _reply(response) if code == 200 and method != "DELETE" else {}
                    return code, data, response.headers.get("retry-after", "")
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return -1, {}, ""     # 서버에 닿지 못했으니 나간 글이 없다
        except (httpx.HTTPError, httpx.StreamError, httpx.InvalidURL, OSError, ValueError):
            # 예외 문장과 응답 본문에는 열쇠나 로그인이 들어 있을 수 있다.
            return 0, {}, ""

    def _record(self, row: _Row) -> None:
        # 전송 잠금이 있는 동안 대기열의 이 줄을 바꾸는 것은 전송자뿐이다.
        # 그 사이 새로 생긴 줄은 보존하고, 보관 한도 밖으로 밀려난 줄은 되살리지 않는다.
        with self._transaction() as (_, book):
            for i, current in enumerate(book.rows):
                if current.id == row.id:
                    if row.status == "sent" and not _open_rows(book):
                        book.poll_at = max(book.poll_at, self._clock() + _SIX_HOURS)
                    book.rows[i] = row
                    _save(self._reports, book)
                    break

    def _deliver(self, row: _Row, now: float) -> None:
        text = row.outgoing()
        if now >= row.queued_at + 30 * _DAY or row.approved != row.digest(text, row.account_tag):
            row.status = "not_sent"
            return

        def anonymous():
            # 재시작해도 거절된 로그인이나 새로 로그인한 계정을 붙이지 않는다.
            row.with_account = False
            row.account_tag = None
            row.approved = row.digest(text, None)
            self._record(row)

        token = None
        if row.with_account:
            try:
                account = self._account(sending=True)
            except ReportRefusal:
                row.due = self._clock() + _retry_delay("", now, row.attempts)
                row.attempts += 1
                return
            if account and _tag(account) == row.account_tag:
                token = account["token"]
            else:
                anonymous()
        install = _load(self._install, _Install, None)
        if install is None:
            install = _Install(install=str(uuid4()), install_key=secrets.token_urlsafe(32))
            _save(self._install, install)
        if self._stop.is_set():
            return
        first = not install.delivered
        if first:
            # 답을 잃어도 서버에는 남았을 수 있다. 보내기 전에 적고, 서버가 받지 않은 것이 분명할 때만 되돌린다.
            install.delivered = True
            _save(self._install, install)
        code, reply, retry = self._request("POST", install, text.encode(), token)
        if code == 401 and token and not self._stop.is_set():
            anonymous()
            code, reply, retry = self._request("POST", install, text.encode())
        if first and code in (-1, 400, 401, 403, 404, 413, 422, 429):
            install.delivered = False
            _save(self._install, install)
        now = self._clock()
        if code == 200 and reply.get("id") == row.id and reply.get("state") in get_args(_State):
            row.status = "sent"
            row.state = reply["state"]
        elif code == 404:
            row.due = now + _SIX_HOURS
        elif code in (-1, 0, 200, 408, 429) or 500 <= code < 600:
            # 200 이라도 수신 확인이 깨졌으면 같은 번호로 다시 보낸다.
            row.due = now + _retry_delay(retry, now, row.attempts)
            row.attempts += 1
        else:
            row.status = "not_sent"

    def _poll(self, now: float) -> None:
        with self._transaction() as (settings, book):
            if settings.reports == "off" or now < book.poll_at or not _open_rows(book):
                return
            install = _load(self._install, _Install, None)
            if install is None:
                return
            # 도중에 앱이 닫히거나 닿지 않아도 여섯 시간 안에 다시 묻지 않는다.
            book.poll_at = now + _SIX_HOURS
            _save(self._reports, book)
        code, reply, _ = self._request("GET", install)
        if code != 200 or not isinstance(reply.get("reports"), list):
            return
        with self._transaction() as (_, book):
            opened = _open_rows(book)
            for item in reply["reports"][:200]:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                row = opened.get(item["id"])
                if row is None or item.get("state") not in get_args(_State):
                    continue
                row.state = item["state"]
                version = item.get("fixed_in")
                good = (isinstance(version, str) and len(version) <= 64 and install.install_key not in version
                        and re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.+-]+)?", version))
                row.fixed_in = version if good else None
            _save(self._reports, book)

    def delete_all(self) -> None:
        with self._locked(self._transfer):
            with self._transaction() as (_, book):
                deleting = {row.id for row in book.rows}
            install = _load(self._install, _Install, None)
            if install is not None:
                code, _, _ = self._request("DELETE", install)
                # 404 는 이 기능이 없는 서버다. 신고를 받은 적이 있으면 잠시 꺼 둔 것이라 거기 남은 글을 지웠다고 하지 않는다.
                if code != 200 and (code != 404 or install.delivered):
                    raise ReportRefusal(503, "try_again")
            with self._transaction() as (_, book):
                # 지우기를 청한 뒤에 새로 들어온 신고는 남긴다.
                book.rows = [row for row in book.rows if row.id not in deleting]
                if book.rows:
                    book.poll_at = 0
                    _save(self._reports, book)
                else:
                    atomic_io.unlink(self._reports, missing_ok=True)
                atomic_io.unlink(self._install, missing_ok=True)

    def run_once(self) -> None:
        """지금 보낼 한 묶음만 처리한다. 재시도까지 기다리지 않는다."""
        with self._locked(self._transfer):
            if self._stop.is_set():
                return
            self._poll(self._clock())
        with self._transaction() as (settings, book):
            if self._stop.is_set() or settings.reports == "off":
                return
            now = self._clock()
            ready = [r.id for r in reversed(book.rows) if r.ready(now)]
        for report_id in ready:
            # 건마다 전송 잠금을 다시 잡는다. 다른 프로세스가 먼저 보냈거나 사람이 껐을 수 있다.
            with self._locked(self._transfer):
                with self._transaction() as (settings, book):
                    if self._stop.is_set() or settings.reports == "off":
                        return
                    row = next((r for r in book.rows if r.id == report_id), None)
                    now = self._clock()
                if row and row.ready(now):
                    self._deliver(row, now)
                    if not self._stop.is_set():
                        self._record(row)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.run_once()
            except ReportRefusal:
                # 읽지 못한 문서는 덮어쓰지 않고 다음 차례에 다시 확인한다.
                pass
            if not self._stop.is_set():
                self._wake.wait(60)

    def start(self) -> None:
        """앱이 뜰 때 한 번 부른다. 이전 실행에서 남은 대기열도 읽는다."""
        with self._lifecycle:
            if self._worker is None and not self._stop.is_set():
                self._worker = threading.Thread(target=self._run, name="problem-reports", daemon=True)
                self._worker.start()

    def close(self) -> None:
        with self._lifecycle:
            self._stop.set()
            self._wake.set()
            if self._worker is not None:
                # 앱이 다른 일꾼도 닫을 시간을 남긴다. 확인하지 못한 신고는 같은 번호로 다음에 다시 보낸다.
                self._worker.join(timeout=1.0)
