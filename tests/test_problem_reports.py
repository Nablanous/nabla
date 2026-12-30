"""D897. 비어 있는 설치와 가짜 시계, 가짜 릴레이에서만 돌린다."""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from backend import problem_reports as reports
from backend.problem_reports import ProblemReports, ReportRefusal

APP = {"version": "0.7.10", "commit": "b3f702b12", "os": "windows", "os_version": "10.0.26300",
       "arch": "x64", "surface": "desktop", "lang": "ko"}
DRAFT = {"by": "agent", "kind": "bug", "area": "chat", "severity": "blocks", "title": "카드가 멈춤",
         "happened": "Nothing happened", "expected": "A reply", "steps": ["Click"], "workaround": "Reload",
         "tool": "nabla_routine_create", "code": "bad_limit", "thread_id": "thread-1",
         "agent": {"provider": "codex", "model": "gpt-6.3-astra"}, "excerpt": "private-excerpt"}
DAY = 86400


class Site:
    def __init__(self, root):
        self.root = root
        self.folder = root / "config" / "share"
        self.now = 1_800_000_000.0
        self.app = APP.copy()
        self.account = {"id": "acc_one", "email": "one@example.invalid", "token": "fake-login"}
        self.requests = []
        self.responses = []
        self.service = self.open()

    def open(self, offered=False):
        return ProblemReports(self.root, clock=lambda: self.now, transport=httpx.MockTransport(self.receive),
                              app_info=lambda: self.app, account=lambda: self.account,
                              login=lambda: self.account, offered=offered)

    def receive(self, request):
        self.requests.append(request)
        assert request.url.host == "connect.nablanous.com" and request.url.scheme == "https"
        if self.responses:
            return self.responses.pop(0)(request)
        assert request.method == "POST" and request.url.path == "/v1/share/reports"
        return httpx.Response(200, json={"id": json.loads(request.content)["id"], "state": "new"})

    def files(self, minimum):
        files = [p for p in self.folder.rglob("*") if p.is_file()]
        assert len(files) >= minimum
        return b"\n".join(p.read_bytes() for p in files)

    def queue(self, **changes):
        report_id = self.service.create({**DRAFT, **changes})["id"]
        view = self.service.get(report_id)
        self.service.send(report_id, view["digest"])
        return report_id


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(reports.getpass, "getuser", lambda: "김하늘")
    monkeypatch.setattr(reports.socket, "gethostname", lambda: "officebox")
    monkeypatch.setenv("USERNAME", "김하늘")
    monkeypatch.setenv("USER", "김하늘")
    monkeypatch.setenv("COMPUTERNAME", "officebox")
    monkeypatch.setenv("HOSTNAME", "officebox")
    return Site(tmp_path)


def refused(status, code, method, /, *args, **kwargs):
    with pytest.raises(ReportRefusal) as caught:
        method(*args, **kwargs)
    assert (caught.value.status, caught.value.code, str(caught.value)) == (status, code, code)


def test_preview_and_local_consent(site):
    s = site.service
    assert s.settings() == {"reports": "ask", "with_account": True, "account": site.account["email"],
                            "usage": {"offered": False, "on": False}}
    refused(409, "not_offered", s.update_settings, reports="auto")
    item = s.create(DRAFT)
    assert item["status"] == "waiting"
    assert re.fullmatch(r"rep_[0-7][0-9A-HJKMNP-TV-Z]{25}", item["id"])
    site.app["version"] = "9.9.9"
    view = s.get(item["id"])
    assert view["excerpt"] == {"available": True, "on": False}
    data = json.loads(view["outgoing"])
    assert data == {"schema": 1, "id": item["id"], "app": APP,
                    **{k: v for k, v in DRAFT.items() if k not in ("thread_id", "excerpt")}}
    assert view["outgoing"] == json.dumps(data, ensure_ascii=False, indent=2)
    assert set(s.list_reports()[0]) == {"id", "created_at", "title", "kind", "severity", "area", "status",
                                        "state", "fixed_in", "thread_id"}
    assert not site.requests and not (site.folder / "install.json").exists()
    assert site.account["token"].encode() not in site.files(2)
    assert s.dismiss(item["id"])["status"] == "not_sent"
    refused(409, "changed", s.send, item["id"], view["digest"])


@pytest.mark.parametrize("change", [{"title": "x" * 121}, {"happened": "x" * 601}, {"expected": "x" * 301},
                                    {"workaround": "x" * 301}, {"steps": ["x"] * 7}, {"steps": ["x" * 161]},
                                    {"steps": [1]}, {"kind": "feature"}, {"by": "app"}, {"severity": "high"},
                                    {"area": "unknown"}, {"id": "other"}, {"app": APP}, {"schema": 1},
                                    {"agent": {**DRAFT["agent"], "email": "unexpected"}}, {"title": 1},
                                    {"excerpt": True}, {"title": "\x00"}, {"thread_id": 4}])
def test_invalid_fields(site, change):
    refused(422, "invalid", site.service.create, {**DRAFT, **change})
    assert site.service.list_reports() == []


def test_empty_fields_may_be_left_out(site):
    """엔진의 도구는 에이전트가 적지 않은 칸을 싣지 않는다."""
    left_out = {"expected", "steps", "workaround", "tool", "code", "thread_id", "agent", "excerpt"}
    item = site.service.create({k: v for k, v in DRAFT.items() if k not in left_out})
    sent = json.loads(site.service.get(item["id"])["outgoing"])
    assert (sent["happened"], sent["expected"], sent["steps"]) == (DRAFT["happened"], "", [])


def test_duplicate_and_waiting_limit(site):
    s = site.service
    first = s.create(DRAFT)
    assert s.create({**DRAFT, "tool": None, "code": None}) == first
    assert s.create({**DRAFT, "title": "Different title", "kind": "missing"}) == first
    for i in range(2, 21):
        assert s.create({**DRAFT, "thread_id": f"thread-{i}"}) != first
    assert s.create(DRAFT) == first
    refused(429, "too_many_waiting", s.create, {**DRAFT, "thread_id": "one-more"})
    assert len(s.list_reports()) == 20


def test_scrub_all_fields_before_storage(site):
    markers = ["private-path", "김하늘", "officebox", "secret@example.invalid", "sk-" + "z" * 24]
    text = "officebox 김하늘 " + " ".join(markers[3:]) + r" C:\Users\김하늘\private-path"
    fields = dict.fromkeys(("title", "happened", "expected", "workaround", "tool", "code", "thread_id", "excerpt"), text)
    site.app = dict.fromkeys(APP, text)
    s = site.service
    item = s.create({**DRAFT, **fields, "steps": [text], "agent": {"provider": text, "model": text}})
    view = s.update(item["id"], excerpt=True)
    wire = json.loads(view["outgoing"])
    assert wire["agent"] == {"provider": "custom", "model": "custom"}
    assert "tool" not in wire and "code" not in wire
    assert "excerpt" in wire
    stored = site.files(2)
    for marker in markers:
        assert marker not in view["outgoing"] and marker.encode() not in stored


def test_control_chars_tool_names_and_sizes(site):
    s = site.service
    item = s.create({**DRAFT, "title": "a\0b\r\n\t\ud800!\udfff\x7fc", "expected": "김하늘" * 100,
                     "tool": "mcp__other", "code": "other.code", "excerpt": "한" * 6000})
    data = json.loads(s.update(item["id"], excerpt=True)["outgoing"])
    assert data["title"] == "ab\n\t!c"
    assert len(data["expected"]) <= 300 and "김하늘" not in data["expected"]
    assert data["excerpt"] == "한" * (16384 // 3)
    assert "tool" not in data and "code" not in data
    item = s.create({**DRAFT, "thread_id": "second", "excerpt": '"' * 16384})
    refused(413, "too_large", s.update, item["id"], excerpt=True)
    assert "excerpt" not in json.loads(s.get(item["id"])["outgoing"])


def test_strict_settings_and_corrupt_store(site):
    s = site.service
    refused(422, "invalid", s.update_settings, with_account=1)
    refused(422, "invalid", s.update_settings, offered=True)
    refused(422, "invalid", s.update_settings, reports="always")
    s.create(DRAFT)
    path = site.folder / "reports.json"
    bad = b'{"rows":[],"rows":[],"poll_at":0}'
    reports.atomic_io.write_bytes(path, bad, mode=0o600)
    refused(503, "unavailable", s.create, DRAFT)
    assert path.read_bytes() == bad


def reply(status, **headers):
    return lambda _: httpx.Response(status, headers=headers)


def offline(request):
    raise httpx.ConnectError("offline", request=request)


def test_new_install_stays_local_and_off_erases_pending(site):
    s = site.service
    first = s.create(DRAFT)
    s.get(first["id"])
    assert s.list_reports()[0]["status"] == "waiting"
    for _ in range(4):
        site.now += DAY
        s.run_once()
    queued = site.queue(thread_id="thread-2", title="queued-text")
    assert not (site.folder / "install.json").exists()
    s.update_settings(reports="off")
    refused(409, "off", s.create, DRAFT)
    refused(409, "off", s.send, queued, "bad")
    for _ in range(4):
        site.now += DAY
        site.open().run_once()
    assert [row["status"] for row in s.list_reports()] == ["not_sent"] * 2
    assert all(row["kind"] == DRAFT["kind"] and not row["title"] for row in s.list_reports())
    stored = site.files(3)
    for text in (DRAFT["title"], DRAFT["happened"], DRAFT["excerpt"], "queued-text", "thread-2"):
        assert text.encode() not in stored
    assert not (site.folder / "install.json").exists()
    s.delete_all()
    assert not site.requests and not (site.folder / "install.json").exists()
    assert s.list_reports() == [] and s.settings()["reports"] == "off"


def test_reject_stale_preview_and_account(site):
    s = site.service
    key = s.create(DRAFT)["id"]
    old = s.get(key)
    new = s.update(key, excerpt=True)
    refused(409, "changed", s.send, key, old["digest"])
    site.account["id"] = "acc_other"
    refused(409, "changed", s.send, key, new["digest"])
    changed = s.get(key)
    anon = s.update(key, with_account=False)
    assert changed["outgoing"] == anon["outgoing"]
    refused(409, "changed", s.send, key, changed["digest"])
    site.account = None
    on = s.update(key, with_account=True)
    refused(409, "changed", s.send, key, anon["digest"])
    assert on["digest"] != anon["digest"]
    s.run_once()
    assert s.get(key)["status"] == "waiting"
    assert not site.requests and not (site.folder / "install.json").exists()


def test_exact_bytes_and_restart_once(site, monkeypatch):
    monkeypatch.setenv("NABLA_CONNECT_URL", "https://elsewhere.invalid")
    s = site.service
    key = s.create(DRAFT)["id"]
    view = s.update(key, excerpt=True)
    assert json.loads(view["outgoing"])["excerpt"] == DRAFT["excerpt"]
    for _ in range(2):
        assert s.send(key, view["digest"]) == {"id": key, "status": "queued"}
    refused(409, "changed", s.update, key, with_account=False)
    assert not site.requests and not (site.folder / "install.json").exists()
    site.open().run_once()
    s.run_once()
    assert s.send(key, view["digest"])["status"] == "sent"
    assert s.get(key)["state"] == "new"
    request, = site.requests
    assert request.content == view["outgoing"].encode()
    assert request.headers["Authorization"] == "Bearer fake-login"
    assert request.extensions["timeout"]["read"] is not None
    header = request.headers["X-Nabla-Install"]
    assert re.fullmatch(r"[a-f0-9-]{14}4[a-f0-9-]{21}\.[A-Za-z0-9_-]{43}", header)
    assert "thread_id" not in view["outgoing"]
    assert b"fake-login" not in site.files(3)
    assert header.split(".")[1] not in json.dumps(s.get(key))


@pytest.mark.parametrize("status", [None, 408, 429, 500, 502, 503, 599, 404])
def test_retry_then_deliver_once(site, status):
    key = site.queue()
    site.responses.append(offline if status is None else reply(status))
    site.service.run_once()
    assert site.service.get(key)["status"] == "queued"
    site.now += (6 * 3600 if status == 404 else 60) - 1
    after_restart = site.open()
    after_restart.run_once()
    assert len(site.requests) == 1
    site.now += 1
    after_restart.run_once()
    site.service.run_once()
    first, second = site.requests
    assert first.content == second.content and json.loads(second.content)["id"] == key
    assert first.headers["X-Nabla-Install"] == second.headers["X-Nabla-Install"]
    assert site.service.get(key)["status"] == "sent"


def test_retry_after_cap_and_backoff(site):
    key = site.queue()
    site.responses.extend([reply(429, **{"Retry-After": "1000000"}), reply(503, **{"Retry-After": "33"})])
    for delay in (DAY, 33, 240, 480, 960, 1920, 3840, 7680, 15360, 21600, 21600):
        site.responses.append(offline)
        before = len(site.requests)
        site.service.run_once()
        site.now += delay - 1
        site.service.run_once()
        assert len(site.requests) == before + 1
        site.now += 1
    assert site.service.get(key)["status"] == "queued"


def test_expire_after_thirty_days(site):
    key = site.queue()
    site.now += 30 * DAY - 1
    site.responses.append(offline)
    site.service.run_once()
    site.now += 1
    site.service.run_once()
    assert site.service.get(key)["status"] == "not_sent"
    assert len(site.requests) == 1


@pytest.mark.parametrize("status", [400, 403, 409, 413, 422, 307])
def test_permanent_failure_and_no_redirect(site, status):
    key = site.queue()
    site.responses.append(reply(status, Location="https://elsewhere.invalid"))
    site.service.run_once()
    site.now += DAY
    site.open().run_once()
    assert len(site.requests) == 1 and site.service.get(key)["status"] == "not_sent"


def test_401_retries_anonymously_and_remembers(site):
    key = site.queue()
    site.responses.extend([reply(401, **{"Set-Cookie": "fake=value"}), offline])
    site.service.run_once()
    assert site.service.get(key)["with_account"] is False
    site.now += 60
    site.open().run_once()
    first, second, third = site.requests
    assert "Authorization" in first.headers
    for request in (second, third):
        assert "Authorization" not in request.headers and "Cookie" not in request.headers
        assert request.content == first.content
    assert site.service.get(key)["status"] == "sent"


def test_second_401_stops(site):
    key = site.queue()
    site.responses.extend([reply(401), reply(401)])
    site.service.run_once()
    assert site.service.get(key)["status"] == "not_sent"
    assert len(site.requests) == 2 and "Authorization" not in site.requests[-1].headers


def test_changed_account_at_delivery_never_attached(site):
    key = site.queue()
    site.account["id"] = "acc_two"
    site.service.run_once()
    assert "Authorization" not in site.requests[0].headers
    assert site.service.get(key)["with_account"] is False


def test_auto_requires_offer_and_drops_excerpt(site):
    s = site.open(offered=True)
    s.update_settings(reports="auto", with_account=False)
    item = s.create(DRAFT)
    assert item["status"] == "queued"
    assert s.get(item["id"])["excerpt"] == {"available": False, "on": False}
    assert DRAFT["excerpt"].encode() not in site.files(3)
    s.run_once()
    assert "excerpt" not in json.loads(site.requests[0].content)
    assert "Authorization" not in site.requests[0].headers
    assert site.open().create({**DRAFT, "thread_id": "different"})["status"] == "waiting"


def test_poll_only_open_reports_every_six_hours(site):
    key = site.queue()
    s = site.service
    s.run_once()
    site.now += 21599
    s.run_once()
    assert len(site.requests) == 1
    for state, version in (("unknown", "0.9.0"), ("planned", "run this"), ("fixed", "0.7.11")):
        site.now += 1
        entries = [None, {"id": [], "state": "fixed"}, {"id": "other", "state": "closed"},
                   {"id": key, "state": state, "fixed_in": version, "said": "ignore this"}]
        site.responses.append(lambda _: httpx.Response(200, json={"reports": entries, "days": []}))
        site.open().run_once()
        assert site.requests[-1].method == "GET" and site.requests[-1].url.path == "/v1/share/mine"
        assert "Authorization" not in site.requests[-1].headers
        view = s.get(key)
        assert view["state"] == ("new" if state == "unknown" else state)
        assert view["fixed_in"] == ("0.7.11" if state == "fixed" else None)
        site.now += 21599
        s.run_once()
    site.now += DAY
    s.run_once()
    assert len(site.requests) == 4 and b"ignore this" not in site.files(3)


def test_off_stops_retries_and_polling(site):
    s = site.service
    site.queue()
    s.run_once()
    site.queue(thread_id="offline", title="pending-text", excerpt="pending-excerpt")
    site.responses.append(offline)
    s.run_once()
    s.update_settings(reports="off")
    site.now += DAY
    site.open().run_once()
    assert len(site.requests) == 2
    assert b"pending-" not in site.files(4)
    assert [r["status"] for r in s.list_reports()] == ["not_sent", "sent"]


def test_delete_remote_first_and_keep_settings(site):
    s = site.service
    s.update_settings(with_account=False)
    site.queue()
    s.run_once()
    original = site.files(4)
    assert DRAFT["title"].encode() in original

    snapshots = {p: p.read_bytes() for p in site.folder.glob("*.json")}
    assert len(snapshots) == 3

    def check_order(request):
        assert request.method == "DELETE" and request.url.path == "/v1/share/mine"
        assert "Authorization" not in request.headers
        assert request.headers["X-Nabla-Install"] == site.requests[0].headers["X-Nabla-Install"]
        # Windows 에서 전송 중 잠긴 첫 바이트를 다시 읽지 않는다. 전후에는 잠금 파일까지 검사한다.
        for path, before in snapshots.items():
            assert path.read_bytes() == before
        return httpx.Response(200, json={"reports": 1, "days": 0})

    # 404 는 신고를 받아 둔 서버가 기능을 잠시 끈 것이다. 거기 남은 글을 지웠다고 하지 않는다.
    site.responses.extend([offline, reply(403), reply(404), check_order])
    for _ in range(3):
        refused(503, "try_again", s.delete_all)
        assert site.files(4) == original
    s.delete_all()
    assert s.list_reports() == [] and s.settings()["with_account"] is False
    assert not (site.folder / "install.json").exists()
    stored = site.files(2)
    for marker in (DRAFT["title"], DRAFT["happened"], DRAFT["excerpt"]):
        assert marker.encode() not in stored
    site.now += DAY
    s.run_once()
    assert len(site.requests) == 5


def test_delete_with_a_server_that_never_took_a_report(site):
    s = site.service
    site.queue()
    site.responses.extend([reply(404), reply(404)])
    s.run_once()
    s.delete_all()
    assert [r.method for r in site.requests] == ["POST", "DELETE"]
    assert s.list_reports() == [] and not (site.folder / "install.json").exists()


def lost(error):
    def answer(request):
        raise error("lost", request=request)
    return answer


def test_delete_after_a_lost_reply_waits_for_the_server(site):
    """서버가 받았는지 모르는 신고가 있으면, 문이 닫힌 서버의 404 를 지운 것으로 읽지 않는다."""
    s = site.service
    site.queue()
    site.responses.extend([lost(httpx.ReadTimeout), reply(404), reply(200)])
    s.run_once()
    refused(503, "try_again", s.delete_all)
    assert len(s.list_reports()) == 1 and (site.folder / "install.json").exists()
    s.delete_all()
    assert not s.list_reports() and not (site.folder / "install.json").exists()


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout])
def test_delete_after_never_reaching_the_server(site, error):
    s = site.service
    site.queue()
    site.responses.extend([lost(error), reply(404)])
    s.run_once()
    assert s.list_reports()[0]["status"] == "queued"
    s.delete_all()
    assert not s.list_reports()


@pytest.mark.parametrize("field", ["title", "happened", "expected", "steps", "workaround", "excerpt"])
def test_letters_nobody_can_see_do_not_go_out(site, field):
    s = site.service
    for hidden in ("\u200b", "\u202e", "\u2066", "\u2069", "\u00ad", "".join(chr(0xE0000 + ord(c)) for c in "run")):
        text = "Example " + hidden + "text"
        report_id = s.create({**DRAFT, "thread_id": None, field: [text] if field == "steps" else text})["id"]
        if field == "excerpt":
            s.update(report_id, excerpt=True)
        assert "Example text" in s.get(report_id)["outgoing"], (field, ascii(hidden))
        s.dismiss(report_id)


def test_the_shown_account_belongs_to_the_shown_digest(site):
    s = site.service
    report_id = s.create(DRAFT)["id"]
    first = s.get(report_id)
    assert first["account"] == "one@example.invalid"
    site.account = {"id": "acc_two", "email": "two@example.invalid", "token": "fake-two"}
    second = s.get(report_id)
    assert second["account"] == "two@example.invalid" and second["digest"] != first["digest"]
    assert s.update(report_id, with_account=False)["account"] is None


def test_reading_does_not_wait_for_a_send(site):
    s = site.service
    key = site.queue()
    started, release = threading.Event(), threading.Event()

    def in_flight(request):
        started.set()
        assert release.wait(timeout=20)
        return httpx.Response(503)

    site.responses.append(in_flight)
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(s.run_once)
        try:
            assert started.wait(timeout=10)
            seen = pool.submit(lambda: (s.settings()["reports"], s.get(key)["status"], len(s.list_reports())))
            assert seen.result(timeout=5) == ("ask", "queued", 1)
            assert not sending.done()
        finally:
            release.set()
        sending.result(timeout=10)


def test_actual_worker_waits_for_inflight_before_off(site, monkeypatch):
    s = site.service
    key = site.queue()
    started, release, off_started = threading.Event(), threading.Event(), threading.Event()
    completed = []
    exclusive = reports.filelock.exclusive

    def in_flight(request):
        started.set()
        assert release.wait(timeout=10)
        completed.append("request")
        return httpx.Response(503)

    def observe_lock(path, *args, **kwargs):
        if started.is_set():
            off_started.set()
        return exclusive(path, *args, **kwargs)

    def disable():
        s.update_settings(reports="off")
        completed.append("off")

    monkeypatch.setattr(reports.filelock, "exclusive", observe_lock)
    site.responses.append(in_flight)
    s.start()
    try:
        assert started.wait(timeout=10)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(disable)
            try:
                assert off_started.wait(timeout=10)
                assert not future.done()
            finally:
                release.set()
            future.result(timeout=10)
    finally:
        release.set()
        s.close()
    assert completed == ["request", "off"]
    assert s.get(key)["status"] == "not_sent"
    site.now += DAY
    site.open().run_once()
    assert len(site.requests) == 1


def test_fifo_and_bounded_reply(site):
    first = site.queue()
    second = site.queue(thread_id="next")

    def oversized():
        yield b"{" + b" " * 65536
        pytest.fail("read past the response limit")

    site.responses.append(lambda _: httpx.Response(200, content=oversized()))
    site.service.run_once()
    assert [json.loads(r.content)["id"] for r in site.requests] == [first, second]
    assert site.service.get(first)["status"] == "queued"
    assert site.service.get(second)["status"] == "sent"


def test_latest_200_only(site):
    s = site.open(offered=True)
    s.update_settings(reports="auto")
    keys = [s.create({**DRAFT, "thread_id": f"room-{i}"})["id"] for i in range(201)]
    assert [item["id"] for item in s.list_reports()] == keys[:0:-1]
    refused(404, "not_found", s.get, keys[0])
    assert not site.requests and not (site.folder / "install.json").exists()


def test_an_approved_report_outlives_finished_ones(site):
    s = site.service
    approved = site.queue()
    for i in range(205):
        s.dismiss(s.create({**DRAFT, "thread_id": None, "title": f"Report {i}"})["id"])
    rows = s.list_reports()
    assert len(rows) == 200 and rows[0]["title"] == "Report 204"
    assert rows[-1]["id"] == approved and rows[-1]["status"] == "queued"


def test_changed_queued_bytes_are_never_sent(site):
    key = site.queue()
    path = site.folder / "reports.json"
    data = json.loads(path.read_bytes())
    data["rows"][0]["body"]["title"] = "not approved"
    reports.atomic_io.write_json(path, data, mode=0o600)
    site.open().run_once()
    assert site.service.get(key)["status"] == "not_sent"
    assert not site.requests and not (site.folder / "install.json").exists()


def test_no_login_and_delete_while_off(site):
    site.account = None
    s = site.service
    assert s.settings()["account"] is None
    site.queue()
    s.run_once()
    s.update_settings(reports="off")
    site.responses.append(reply(200))
    s.delete_all()
    assert [r.method for r in site.requests] == ["POST", "DELETE"]
    assert all("Authorization" not in r.headers for r in site.requests)
    assert s.settings()["reports"] == "off"


def test_failed_request_does_not_echo_credentials(site, caplog):
    key = site.queue()

    def failure(request):
        raise httpx.ReadTimeout(request.headers["X-Nabla-Install"], request=request)

    site.responses.extend([failure, failure])
    site.service.run_once()
    refused(503, "try_again", site.service.delete_all)
    exposed = caplog.text + json.dumps([site.service.get(key), site.service.settings(), site.service.list_reports()])
    assert site.account["token"] not in exposed
    assert site.requests[0].headers["X-Nabla-Install"].split(".")[1] not in exposed


def test_redaction_handles_more_key_shapes_and_paths(site):
    private = ["hf_" + "z" * 25, "sk-" + "q" * 22, "ghp_" + "k" * 22, "private-file"]
    s = site.service
    steps = [private[0], f"앞{private[1]}뒤", "API 키: " + private[2], "/home/한글/private-file",
             r"\\공유\폴더\private-file", "C%3A%5CUsers%5Cuser%5Cprivate-file"]
    item = s.create({**DRAFT, "tool": private[2], "code": "a" * 65, "steps": steps})
    text = s.get(item["id"])["outgoing"]
    assert "tool" not in json.loads(text) and "code" not in json.loads(text)
    files = site.files(2)
    for value in private:
        assert value not in text and value.encode() not in files


def test_account_lookup_error_does_not_escape(site, caplog):
    s = site.service
    key = s.create(DRAFT)["id"]
    view = s.get(key)

    def broken():
        raise RuntimeError(site.account["token"])

    s._account_source = broken
    refused(503, "unavailable", s.send, key, view["digest"])
    assert not site.requests and site.account["token"] not in caplog.text
    assert site.open().get(key)["status"] == "waiting"


def test_bad_install_is_not_replaced(site):
    site.queue()
    site.responses.append(offline)
    site.service.run_once()
    path = site.folder / "install.json"
    reports.atomic_io.write_json(path, {"install": "broken"}, mode=0o600)
    before = site.files(3)
    site.now += DAY
    refused(503, "unavailable", site.open().run_once)
    refused(503, "unavailable", site.service.delete_all)
    assert len(site.requests) == 1 and site.files(3) == before


def test_offline_poll_is_rate_limited_across_restarts(site):
    key = site.queue()
    site.service.run_once()
    site.responses.append(offline)
    site.now += DAY
    site.service.run_once()
    site.now += 21599
    site.open().run_once()
    assert [r.method for r in site.requests] == ["POST", "GET"]
    site.now += 1
    site.responses.append(lambda _: httpx.Response(200, json={"reports": [{"id": key, "state": "closed"}]}))
    site.open().run_once()
    site.now += DAY
    site.service.run_once()
    assert site.service.get(key)["state"] == "closed"
    assert len(site.requests) == 3


def test_control_characters_cannot_turn_into_known_names(site):
    s = site.service
    key = s.create({**DRAFT, "tool": "nabla_\x00create", "code": "bad\x7f_limit",
                    "agent": {"provider": "co\ndex", "model": "gpt-\t6.3-astra"}})["id"]
    body = json.loads(s.get(key)["outgoing"])
    assert "code" not in body and "tool" not in body
    assert body["agent"] == {"provider": "custom", "model": "custom"}


def test_unknown_switches_and_fields_cannot_authorize(site):
    s = site.service
    key = s.create(DRAFT)["id"]
    for patch in ({"excerpt": 1}, {"with_account": "false"}, {"status": "queued"}, {"title": "different"}):
        refused(422, "invalid", s.update, key, **patch)
    refused(409, "changed", s.send, key, "not-a-digest")
    s.run_once()
    assert s.get(key)["status"] == "waiting" and not site.requests


def test_local_reads_and_approval_never_request_login(site):
    s = site.service
    s._account_source = lambda: {"id": "acc_one", "email": "one@example.invalid"}
    calls = []
    s._login_source = lambda: calls.append(True) or {"id": "acc_two", "token": "fake-other"}
    assert s.settings()["account"] == "one@example.invalid"
    key = site.queue()
    assert s.list_reports()[0]["id"] == key
    assert s.get(key)["with_account"]
    assert not calls and not site.requests
    s.run_once()
    assert calls == [True]
    assert "Authorization" not in site.requests[0].headers
    assert not s.get(key)["with_account"]


def test_transient_login_failure_keeps_consent_and_queue(site, caplog):
    def unavailable():
        raise TimeoutError("fake-refresh-error")

    key = site.queue()
    site.service._login_source = unavailable
    site.service.run_once()
    card = site.service.get(key)
    assert card["status"] == "queued" and card["with_account"]
    assert not site.requests and "fake-refresh-error" not in caplog.text
    site.now += 60
    site.open().run_once()
    assert site.requests[0].headers["Authorization"] == "Bearer fake-login"


@pytest.mark.parametrize("method", ["POST", "GET", "DELETE"])
def test_create_while_network_is_blocked_keeps_both_changes(site, method):
    s = site.service
    key = site.queue()
    if method != "POST":
        s.run_once()
        site.now += DAY
    started, release = threading.Event(), threading.Event()

    def blocked(request):
        assert request.method == method
        started.set()
        assert release.wait(10)
        return httpx.Response(200, json={"id": key, "state": "new",
                                         "reports": [{"id": key, "state": "fixed"}]})

    site.responses.append(blocked)
    other = site.open()
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(s.delete_all if method == "DELETE" else s.run_once)
        try:
            assert started.wait(5)
            item = pool.submit(other.create, {**DRAFT, "thread_id": "another"}).result(timeout=1)
            assert not pending.done()
        finally:
            release.set()
        pending.result(timeout=5)
    assert s.get(item["id"])["status"] == "waiting"
    if method == "DELETE":
        refused(404, "not_found", s.get, key)
    else:
        assert s.get(key)["state"] == ("fixed" if method == "GET" else "new")


def test_close_is_bounded_and_restarts_with_same_id(site):
    s = site.service
    key = site.queue()
    started, release = threading.Event(), threading.Event()

    def blocked(request):
        started.set()
        assert release.wait(10)
        return httpx.Response(200, json={"id": key, "state": "new"})

    site.responses.append(blocked)
    s.start()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert started.wait(5)
            pool.submit(s.close).result(timeout=2)
            assert s.get(key)["status"] == "queued"
        finally:
            release.set()
            s.close()
    site.open().run_once()
    first, second = site.requests
    assert first.content == second.content and json.loads(first.content)["id"] == key
    assert first.headers["X-Nabla-Install"] == second.headers["X-Nabla-Install"]
    assert s.get(key)["status"] == "sent"


def test_delete_waits_for_delivery_and_no_second_worker_resends(site, monkeypatch):
    site.queue()
    started, release, waiting = threading.Event(), threading.Event(), threading.Event()
    exclusive = reports.filelock.exclusive

    def observe_lock(path, *args, **kwargs):
        if started.is_set() and path == site.service._transfer:
            waiting.set()
        return exclusive(path, *args, **kwargs)

    def blocked(request):
        started.set()
        assert release.wait(10)
        return httpx.Response(200, json={"id": json.loads(request.content)["id"], "state": "new"})

    monkeypatch.setattr(reports.filelock, "exclusive", observe_lock)
    site.responses.extend([blocked, reply(200)])
    other = site.open()
    with ThreadPoolExecutor(max_workers=3) as pool:
        send = pool.submit(site.service.run_once)
        try:
            assert started.wait(5)
            delete = pool.submit(other.delete_all)
            assert waiting.wait(5)
            assert not delete.done() and len(site.requests) == 1
            again = pool.submit(other.run_once)
        finally:
            release.set()
        for pending in (send, delete, again):
            pending.result(timeout=5)
    assert [r.method for r in site.requests] == ["POST", "DELETE"]
    assert not site.service.list_reports()
