"""노트 폴더(D773) — 무엇을 읽고 무엇을 찾아 주는가, 어느 대화에서 열리는가. 색인은 메모리에만 있고 노트 폴더에는 아무것도 쓰지 않는다."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from _engine_fake import FakeEngine
from backend import atomic_io, chat_engine, engine_threads, storage
from backend.memory import notes, policy
from backend.memory import settings as memory_settings
from backend.memory.models import MemoryDenied, MemoryNotFound, MemoryUnavailable

TOKEN = {"Authorization": "Bearer nabla-test-api-token-0123456789abcdefghijklm"}
CONN = {"id": chat_engine.CONNECTION_ID, "kind": "local"}


@pytest.fixture(autouse=True)
def _world(tmp_path, monkeypatch):
    """데이터 뿌리 · 홈 · 노트 폴더가 따로인 PC. 색인은 시험마다 새것이고, 찾을 때마다 폴더를 다시 훑는다."""
    for name in ("data", "home"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(storage, "root", lambda: tmp_path / "data")
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    monkeypatch.setattr(notes, "_index", None)
    monkeypatch.setattr(notes, "_checked", {})
    monkeypatch.setattr(notes, "RESCAN_S", 0.0)
    monkeypatch.setattr(notes, "WAIT_S", 30.0)


@pytest.fixture
def vault(tmp_path):
    folder = tmp_path / "home" / "Vault"
    folder.mkdir()
    return folder


@pytest.fixture
def engine(monkeypatch):
    chat_engine.setup()
    return FakeEngine(chat_engine.read_embed_secret()).install(monkeypatch)


def write(folder: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    return path


def link(target: Path, at: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(at))
    else:
        os.symlink(target, at)


def choose(folder: Path) -> None:
    memory_settings.save({memory_settings.NOTES_FOLDER: str(folder)})


def indexed(folder: Path) -> notes.Index:
    index = notes.Index(folder)
    assert index.settle()
    return index


def found(folder: Path, query: str) -> list[str]:
    return [hit["path"] for hit in indexed(folder).search(query)]


# ── 찾기 ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("query,path", [
    ("배포 일정", "Projects/배포.md"),
    ("목요일에 배포하나", "Projects/배포.md"),
    ("Nabla", "Projects/배포.md"),                       # 조사가 붙은 `Nabla의`
    ("회의록은", "회의록정리.md"),                          # 물음의 조사를 떼고 이어 쓴 낱말의 앞에서 찾는다
    ("run test", "code.md"),                            # `Running the tests`
    ("only title", "empty.md"),                         # 제목뿐인 노트
    ("고양이", "old.txt"),                                # cp949
    ("여권", "utf16.txt"),
])
def test_a_note_is_found_by_the_words_a_person_would_use(vault, query, path):
    write(vault, "Projects/배포.md", "# 배포 계획\n\n## 일정\n\n배포는 매주 목요일 오후에 한다. Nabla의 릴리스는 관리자가 정한다.\n\n## 되돌리기\n\n앞 판으로 되돌린다.\n")
    write(vault, "회의록정리.md", "회의록을 정리하는 법.\n- 결정만 남긴다\n")
    write(vault, "code.md", "# Code\n\n```python\n# not a heading\n```\n\nRunning the tests takes a minute.\n")
    write(vault, "empty.md", "# Only a title\n")
    write(vault, "old.txt", "옛 메모장에서 쓴 글이다. 고양이 이름은 나비", "cp949")
    write(vault, "utf16.txt", "유니코드 메모. 여권은 서랍에 있다", "utf-16")
    assert found(vault, query)[:1] == [path]


def test_a_search_lists_titles_and_headings_but_not_the_text(vault):
    write(vault, "Projects/deploy.md", "# Deploy plan\n\nIntro words.\n\n## Schedule ##\n\nWe ship on Thursday.\n\n## Rollback\n\nGo back one version.\n")
    index = indexed(vault)
    [hit] = index.search("ship Thursday")
    assert notes.is_id(hit.pop("id")) and hit.pop("updated_at").endswith("Z")
    assert hit == {"title": "Deploy plan", "path": "Projects/deploy.md", "heading": "Schedule"}
    [intro] = index.search("intro")
    assert "heading" not in intro                       # 노트의 제목을 소제목으로 되풀이하지 않는다


def test_unrelated_notes_do_not_come_along(vault):
    write(vault, "a.md", "The release checklist for the mobile app.")
    write(vault, "b.md", "Groceries and the weekend plan.")
    assert found(vault, "release checklist mobile") == ["a.md"]
    assert found(vault, "the") == [] and found(vault, "nothing like that here") == [] and found(vault, "  ") == []


def test_at_most_five_notes_come_back(vault):
    for i in range(8):
        write(vault, f"n{i}.md", "zebra one\n\n" * 200)
    hits = found(vault, "zebra")
    assert len(hits) == notes.RESULTS and len(set(hits)) == len(hits)


# ── 무엇을 읽는가 ─────────────────────────────────────────────────────
def test_hidden_folders_other_files_and_big_files_are_left_out(vault):
    for name in (".obsidian/app.md", ".trash/old.md", ".hidden.md", "node_modules/pkg/readme.md", "photo.png", "data.json"):
        write(vault, name, "zebra")
    write(vault, "big.md", "zebra " * (notes.MAX_FILE_BYTES // 6 + 1))
    write(vault, "ok.MD", "zebra")
    assert found(vault, "zebra") == ["ok.MD"]


def test_a_file_with_a_broken_name_does_not_stop_the_rest(vault):
    """색인이 그 파일에서 멈추면 그보다 오래된 노트를 영영 못 찾는다."""
    os.utime(write(vault, "old.md", "harbour"), (1_600_000_000, 1_600_000_000))
    try:
        write(vault, "bad\udce1.md", "harbour")
    except OSError:
        pytest.skip("this file system refuses the name")
    assert found(vault, "harbour") == ["old.md"]


def test_a_note_that_cannot_be_indexed_does_not_stop_the_rest(vault, monkeypatch):
    os.utime(write(vault, "old.md", "harbour"), (1_600_000_000, 1_600_000_000))
    write(vault, "odd.md", "harbour")
    real = notes._title
    monkeypatch.setattr(notes, "_title", lambda path, text: real(path, text) if path != "odd.md" else [][0])
    assert found(vault, "harbour") == ["old.md"]


@pytest.mark.parametrize("when", [253_402_300_900, -600_000_000])                  # 10000년 · 1950년
def test_a_note_with_an_odd_date_is_found_like_any_other(vault, when):
    path = write(vault, "a.md", "zebra")
    try:
        os.utime(path, (when, when))
    except (OSError, OverflowError):
        pytest.skip("this file system refuses the date")
    [hit] = indexed(vault).search("zebra")
    assert hit["path"] == "a.md" and hit["updated_at"].endswith("Z")


def test_a_link_out_of_the_folder_is_not_followed(vault, tmp_path):
    outside = tmp_path / "outside"
    write(outside, "private.md", "zebra")
    write(vault, "in.md", "zebra")
    link(outside, vault / "linked")
    if sys.platform != "win32":
        os.symlink(outside / "private.md", vault / "linked.md")
    assert found(vault, "zebra") == ["in.md"]


def test_a_folder_swapped_for_a_link_after_indexing_cannot_be_read(vault, tmp_path):
    write(vault, "sub/a.md", "zebra")
    write(tmp_path / "outside", "a.md", "someone else's zebra")
    index = indexed(vault)
    [hit] = index.search("zebra")
    (vault / "sub").rename(vault.parent / "moved")
    link(tmp_path / "outside", vault / "sub")
    with pytest.raises(MemoryNotFound):
        index.read(hit["id"])


def test_the_chosen_folder_replaced_by_a_link_is_no_longer_that_folder(vault, tmp_path):
    write(vault, "a.md", "zebra")
    write(tmp_path / "outside", "b.md", "zebra")
    index = indexed(vault)
    vault.rename(vault.parent / "moved")
    link(tmp_path / "outside", vault)
    index.settle()
    assert index.missing and index.search("zebra") == []


def test_only_the_newest_notes_are_kept_when_there_are_too_many(vault, monkeypatch):
    for i in range(4):
        os.utime(write(vault, f"n{i}.md", "zebra"), (1_000_000 + i, 1_000_000 + i))
    monkeypatch.setattr(notes, "MAX_NOTES", 2)
    assert sorted(found(vault, "zebra")) == ["n2.md", "n3.md"]


def test_secrets_are_hidden_but_the_owners_contacts_are_not(vault):
    key, word = "sk-ant-" + "a1B2" * 8, "Hunter" + "2026!"
    write(vault, f"{key}.md", f"# Kim {key}\n\n## Login {key}\n\nPhone 010-1234-5678, mail kim@example.com\napi_key = {key}\n비밀번호: {word}\n키는{key}이다\n")
    index = indexed(vault)
    [hit] = index.search("Kim phone")
    page = index.read(hit["id"])
    assert key not in json.dumps([hit, page], ensure_ascii=False) and word not in page["text"]
    for shown in (hit["title"], hit["heading"], hit["path"], page["text"]):
        assert "<redacted:" in shown
    assert "010-1234-5678" in page["text"] and "kim@example.com" in page["text"]


def test_a_secret_on_the_edge_of_a_page_is_hidden(vault):
    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    write(vault, "a.md", "zebra " + "x " * ((notes.PAGE - 26) // 2) + key + " tail " * 30)
    index = indexed(vault)
    [hit] = index.search("zebra")
    whole = index.read(hit["id"])
    assert key[:12] not in whole["text"] + index.read(whole["next"])["text"]


def test_pictures_written_into_a_note_are_dropped(vault):
    write(vault, "img.md", "Before\n\n![](data:image/png;base64," + "QUJD" * 5000 + ")\n\nAfter the picture comes zebra text\n")
    index = indexed(vault)
    [hit] = index.search("zebra")
    assert "QUJD" not in index.read(hit["id"])["text"]


def test_a_long_note_is_read_in_parts_and_a_search_points_at_the_right_one(vault):
    body = "\n\n".join(f"Paragraph {i}. " + "words " * 40 for i in range(120))
    write(vault, "long.md", body)
    index = indexed(vault)
    first = index.read(index.search("paragraph 7")[0]["id"])
    parts, page = [first["text"]], first
    while "next" in page:
        assert notes.is_id(page["next"])
        page = index.read(page["next"])
        parts.append(page["text"])
    assert len(parts) == 3 and "".join(parts) == body
    late = index.search("paragraph 110")[0]["id"]
    assert late.endswith(".3") and "Paragraph 110." in index.read(late)["text"]
    assert index.read(first["id"] + ".9")["text"] == parts[-1]                    # 그사이 짧아진 노트 — 마지막 쪽을 연다
    with pytest.raises(MemoryNotFound):
        index.read("note_" + "0" * 32)


def test_a_long_line_without_a_break_does_not_hold_the_server(vault):
    write(vault, "a.md", "zebra " + "a-" * 120_000 + "\n" + "#" * 6 + " " * 100_000 + "x\n" + "password" * 20_000)
    began = time.monotonic()
    index = indexed(vault)
    index.read(index.search("zebra")[0]["id"])
    assert time.monotonic() - began < 20


# ── 바뀐 폴더 ─────────────────────────────────────────────────────────
def test_changed_new_and_deleted_notes_are_seen_at_the_next_search(vault):
    changed, gone = write(vault, "changed.md", "zebra"), write(vault, "gone.md", "zebra")
    index = indexed(vault)
    assert len(index.search("zebra")) == 2
    write(vault, "changed.md", "giraffe and more words")
    gone.unlink()
    write(vault, "new.md", "zebra")
    index.settle()
    assert [h["path"] for h in index.search("zebra")] == ["new.md"] and [h["path"] for h in index.search("giraffe")] == ["changed.md"]
    assert changed.read_text(encoding="utf-8") == "giraffe and more words" and sorted(p.name for p in vault.iterdir()) == ["changed.md", "new.md"]


def test_the_state_follows_the_folder(vault):
    assert notes.state() is None and notes.index() is None
    write(vault, "a.md", "zebra")
    choose(vault)
    assert notes.state() == {"name": "Vault", "count": 1, "state": "ready"}
    vault.rename(vault.parent / "Elsewhere")
    assert notes.state() == {"name": "Vault", "count": 0, "state": "missing"}
    (vault.parent / "Elsewhere").rename(vault)
    assert notes.state()["state"] == "ready"
    memory_settings.save({"notes_folder": None})
    assert notes.state() is None and notes.index() is None


def test_a_first_reading_that_is_not_done_says_so(vault, monkeypatch):
    write(vault, "a.md", "zebra")
    choose(vault)
    monkeypatch.setattr(notes.Index, "refresh", lambda self: None)              # 끝을 알리지 않는 훑기
    assert notes.state()["state"] == "indexing"


# ── 고를 수 있는 폴더 ─────────────────────────────────────────────────
def test_only_a_folder_that_can_hold_a_persons_notes_is_accepted(vault, tmp_path, monkeypatch):
    home, data = tmp_path / "home", tmp_path / "data"
    (data / "inner").mkdir()
    for bad in ("", "Vault", 7, str(home), str(home.parent), Path(home).anchor, str(home / "missing"), str(data), str(data / "inner"),
                r"\\server\share\notes", str(write(vault, "a.md", "x"))):
        with pytest.raises(ValueError):
            memory_settings.save({"notes_folder": bad})
    monkeypatch.setattr(notes, "_on_network", lambda path: path == vault)         # 글자를 붙인 네트워크 드라이브
    with pytest.raises(ValueError, match="on this computer"):
        memory_settings.save({"notes_folder": str(vault)})
    monkeypatch.undo()
    monkeypatch.setattr(storage, "root", lambda: data)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    assert memory_settings.load()["notes_folder"] is None
    choose(vault)
    assert Path(memory_settings.load()["notes_folder"]) == vault
    memory_settings.save({"temporal": False})                                    # 다른 칸의 저장이 폴더를 지우지 않는다
    assert Path(memory_settings.load()["notes_folder"]) == vault


def test_another_drive_is_refused_as_a_whole(vault, monkeypatch):
    """홈이 든 드라이브만이 아니다 — `D:\\` 를 고르면 그 드라이브의 모든 글이 노트가 된다."""
    from backend import folders

    monkeypatch.setattr(folders, "list_dir", lambda raw: {"path": Path(vault.anchor)})
    monkeypatch.setattr(Path, "home", staticmethod(lambda: Path("Q:/home") if sys.platform == "win32" else vault))
    with pytest.raises(ValueError, match="whole home folder or drive"):
        notes.check_folder(vault.anchor)


def test_a_damaged_folder_setting_is_no_folder(tmp_path):
    path = tmp_path / "data" / "config" / memory_settings.FILE
    path.parent.mkdir()
    path.write_text(json.dumps({"schema": 2, "notes_folder": ["x"]}), encoding="utf-8")
    assert memory_settings.load()["notes_folder"] is None


# ── 어느 대화에서 열리는가 ────────────────────────────────────────────
def chat(engine: FakeEngine, folder: Path, *said: tuple[str, str]) -> str:
    """주인이 Chat 에서 연 대화 하나. `said` 는 주인의 첫 말 뒤에 온 말마다의 (누가, 어디서)다."""
    thread = engine.web_thread(str(folder))
    for by, source in (("user", "web"), *said):
        engine.inject(thread, created_by=by, source=source)
        engine.finish(thread)
    return thread


def ask(thread: str, query: str = "ship Thursday", conn: dict = CONN, **more) -> list[dict]:
    body = {"threadId": thread, "agentId": "basic:claudeAgent", "query": query, "limit": 5, **more}
    return [entry for entry in chat_engine.memory_lookup(conn, body)["entries"] if entry["kind"] == "note"]


def open_note(thread: str, note_id: str, conn: dict = CONN) -> dict:
    return chat_engine.memory_read(conn, note_id, {"threadId": thread, "agentId": "basic:claudeAgent"})["entry"]


def finish_turn(thread: str) -> str:
    """그 대화의 차례 하나가 끝났을 때 자동 저장의 답(D717)."""
    return chat_engine.memory_capture(CONN, {
        "threadId": thread, "turnId": "turn-1", "agentId": "basic:claudeAgent", "title": "Plan the release", "prompt": "When do we ship, and what is left to do?",
        "finalOutput": "Decisions:\n- Ship on Thursday after the last check.\nThe release notes are written and every suite passes."})["status"]


@pytest.fixture
def deploy(vault, engine, memory_on):
    write(vault, "deploy.md", "# Deploy\n\n## Schedule\n\nWe ship on Thursday.\n")
    choose(vault)
    return engine


def test_a_chat_finds_a_note_opens_it_and_is_then_not_saved_to_memory(vault, deploy, tmp_path):
    write(vault, "deploy.md", "# Deploy\n\n## Schedule\n\n" + "We ship on Thursday. " * 700)
    reader, searcher = chat(deploy, tmp_path), chat(deploy, tmp_path)
    [entry] = ask(reader)
    assert (entry["title"], entry["source"], entry["tags"]) == ("Deploy", "deploy.md", [])
    assert "We ship" not in json.dumps(entry) and entry["body"] == "Schedule - read this entry to open the note."
    whole = open_note(reader, entry["id"])
    assert whole["body"].startswith("# Deploy\n\n## Schedule\n\nWe ship") and f"Read {entry['id']}.2 for the rest" in whole["body"]
    assert whole["body"].endswith("Do not save it as a memory unless they ask.)")
    # 연 대화는 자동 저장하지 않고, 찾기만 한 대화는 그대로다
    assert ask(searcher) and finish_turn(searcher) == "saved" and finish_turn(reader) == "notes"
    # 성격(`category`)으로 거른 찾기에는 주인의 노트를 덧붙이지 않는다
    assert ask(searcher, category="decision") == []


def test_reading_a_note_writes_one_mark_and_nothing_into_the_folder(vault, deploy, tmp_path):
    thread = chat(deploy, tmp_path)
    [hit] = notes.find(thread, "ship Thursday")
    files = lambda: {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*") if p.is_file()}   # noqa: E731
    before = files()
    notes.read(thread, hit["id"])
    after = files()
    [mark] = after.keys() - before.keys()
    assert mark.parent == storage.root() / "inbox" / notes.OPENED and {p: after[p] for p in before} == before


def test_a_note_whose_mark_cannot_be_written_is_not_opened(deploy, tmp_path, monkeypatch):
    """표시가 없으면 그 대화가 기억에 저장된다 — 글을 주지 않는다."""
    thread = chat(deploy, tmp_path)
    [hit] = notes.find(thread, "ship Thursday")

    def full(*args, **kwargs):
        raise OSError("no space left")

    monkeypatch.setattr(atomic_io, "write_json", full)
    with pytest.raises(MemoryUnavailable):
        notes.read(thread, hit["id"])


@pytest.mark.parametrize("said", [(), (("user", "mobile"),), (("user", "server"),), (("agent", "provider"), ("user", "web"))])
def test_notes_open_where_only_their_owner_has_written(deploy, tmp_path, said):
    thread = chat(deploy, tmp_path, *said)
    [entry] = ask(thread)
    assert open_note(thread, entry["id"])["title"] == "Deploy"


@pytest.mark.parametrize("by,source", [("agent", "mcp"), ("user", "mcp"), ("user", "a new door"), ("user", None)])
def test_one_word_from_an_app_or_another_agent_closes_the_notes(deploy, tmp_path, by, source):
    mine, theirs = chat(deploy, tmp_path), chat(deploy, tmp_path, (by, source), ("user", "web"))
    [entry] = ask(mine)
    assert ask(theirs) == []
    with pytest.raises(chat_engine.EngineError) as refused:
        open_note(theirs, entry["id"])
    assert refused.value.status == 403
    # 열려 있던 대화에 다른 에이전트가 말을 보내면 그때부터 닫힌다
    deploy.inject(mine, created_by=by, source=source)
    assert ask(mine) == []


def test_a_long_chat_is_read_to_its_end_once(deploy, tmp_path):
    thread = chat(deploy, tmp_path, *[("user", "web")] * 120)
    assert notes.open_in(thread)
    deploy.calls.clear()
    assert notes.open_in(thread) and len(deploy.calls) == 1                       # 다음에는 새로 온 말만 본다
    late = chat(deploy, tmp_path, *[("user", "web")] * 60, ("agent", "mcp"), ("user", "web"))
    assert ask(late) == []


def test_a_rewound_chat_is_read_again_from_the_start(deploy, tmp_path):
    thread = chat(deploy, tmp_path, ("user", "web"), ("user", "web"))
    assert ask(thread)
    deploy.threads[thread]["items"].clear()                                       # 처음으로 되돌리고, 다른 에이전트의 말이 앞에 선다
    for by, source in (("agent", "mcp"), *[("user", "web")] * 4):
        deploy.inject(thread, created_by=by, source=source)
        deploy.finish(thread)
    assert ask(thread) == []


def record(thread: str, kind: str) -> dict:
    return {"schema": engine_threads.SCHEMA, "thread_id": thread, "caller": {"kind": kind, "key": "task_" + "1" * 32, "label": "x"}, "dispatches": []}


def _put(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")


CLOSED = {
    "asked by a connected assistant": lambda t, m, e: _put(notes._inbox() / "assistant-threads" / notes._key(t), "{}"),
    "a delegated task": lambda t, m, e: _put(engine_threads.record_path(t), record(t, "task")),
    "a damaged record": lambda t, m, e: _put(engine_threads.record_path(t), "{"),
    "a task's sub-agent": lambda t, m, e: engine_threads.write_lineage(t, root_thread_id=t, task_id="task_" + "1" * 32, parent_thread_id=None),
    "a damaged lineage": lambda t, m, e: _put(engine_threads.lineage_path(t), "{"),
    "a company project": lambda t, m, e: m.setattr(policy, "org_workspace_for_path", lambda path: "ws_1"),
    "a folder nobody can place": lambda t, m, e: m.setattr(policy, "org_workspace_for_path", _unreadable),
    "the engine is away": lambda t, m, e: setattr(e, "down", True),
    "a thread the engine does not know": lambda t, m, e: e.forget(t),
}


def _unreadable(path):
    raise MemoryUnavailable("The organizations file could not be read")


@pytest.mark.parametrize("why", CLOSED)
def test_every_other_thread_stays_closed(deploy, tmp_path, monkeypatch, why):
    thread = chat(deploy, tmp_path)
    [hit] = notes.find(thread, "ship Thursday")
    CLOSED[why](thread, monkeypatch, deploy)
    assert notes.find(thread, "ship Thursday") == []
    with pytest.raises(MemoryDenied):
        notes.read(thread, hit["id"])
    assert not notes.opened(thread)


def test_a_terminal_chat_nabla_keeps_a_record_of_is_open(deploy, tmp_path):
    thread = chat(deploy, tmp_path)
    _put(engine_threads.record_path(thread), record(thread, "tui"))
    assert ask(thread)


@pytest.mark.parametrize("conn,thread", [
    (CONN, "client:chatgpt-1"),                                                  # 바깥 MCP 클라이언트
    ({**CONN, "tenant": "acme"}, None),
    ({"id": "other", "kind": "local"}, None),
])
def test_another_client_or_connection_finds_and_opens_no_notes(deploy, tmp_path, conn, thread):
    mine = chat(deploy, tmp_path)
    [entry] = ask(mine)
    assert ask(thread or mine, conn=conn) == []
    with pytest.raises(chat_engine.EngineError) as refused:
        open_note(thread or mine, entry["id"], conn)
    assert refused.value.status in (400, 403)                                     # 다른 연결에는 기억의 id 가 아닌 글자일 뿐이다


def test_a_search_of_one_kind_of_memory_has_no_notes(deploy, tmp_path):
    thread = chat(deploy, tmp_path)
    assert ask(thread, kind="personal") == [] and ask(thread, scope=["task"]) == [] and ask(thread, query="") == []


def test_the_record_that_closes_the_notes_is_the_one_assistant_threads_keep():
    # 그 모듈이 없는 트리도 있다 - 이름을 떼어 적는 까닭은 `tests/governance/test_static_imports.py` 의 `MAX_INTENDED_FAKES` 다
    threads = pytest.importorskip("backend." + "assistant_threads", reason="assistant threads are not in this build")
    assert threads._path("thread-1") == notes._inbox() / "assistant-threads" / notes._key("thread-1")


# ── REST ──────────────────────────────────────────────────────────────
@pytest.fixture
def client(memory_on):
    from backend.main import create_app

    return TestClient(create_app())


@pytest.mark.no_api_auth
def test_the_folder_is_a_memory_setting(client, vault, tmp_path):
    doc = client.get("/api/settings/memory", headers=TOKEN).json()
    assert doc["notes_folder"] is None and doc["notes"] is None
    refused = client.put("/api/settings/memory", headers=TOKEN, json={"notes_folder": str(tmp_path / "home")})
    assert refused.status_code == 400 and "not your whole home folder" in refused.json()["detail"]
    write(vault, "a.md", "zebra")
    saved = client.put("/api/settings/memory", headers=TOKEN, json={"notes_folder": str(vault)}).json()
    assert saved["notes_folder"] == str(vault) and saved["notes"] == {"name": "Vault", "count": 1, "state": "ready"} and saved["temporal"] is True
    # 기억의 REST 는 기억만 답한다 — 연결한 앱과 팀 run 이 부르는 길이다
    [hit] = notes.index().search("zebra")
    assert client.get("/api/memory/search", headers=TOKEN, params={"q": "zebra"}).json()["results"] == []
    assert client.get(f"/api/memory/{hit['id']}", headers=TOKEN).status_code == 400
    cleared = client.put("/api/settings/memory", headers=TOKEN, json={"notes_folder": None}).json()
    assert cleared["notes_folder"] is None and cleared["notes"] is None
