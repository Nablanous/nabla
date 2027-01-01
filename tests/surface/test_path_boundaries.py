"""id·자산 이름으로 경로를 만드는 자리의 경계(D117, 감사 S-2·S-3·S-20).

감사 때 실측: `GET /api/registry/roster/..%5C..%5C<x>` 가 레지스트리 밖 `.json` 을 읽어 응답으로 냈고, 같은 꼴의
DELETE 가 그 파일을 지웠다. 하네스 라우트는 `.yml` 을 **출처 확인 없이** 지웠다. 노드의 soul 에 `../../<x>` 를 적으면
validator 가 파일 존재만 보고 통과시켜 그 파일이 모델 프롬프트에 실렸다(`NABLA_ROOT/.env` 가 그 자리다).
"""
from __future__ import annotations

import json
import ntpath
import os
import shutil
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.testclient import TestClient

from backend import (assistant_threads, chat_engine_teams, cli, engine_threads, folders, projects, roster, runs_api, safepath, script_tools,
                     sessions, storage, tasks, workspace)
from backend.chat_engine import EngineError
from backend.executor.prompt_composer import compose_prompt
from backend.main import create_app
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT
from _optional import needs_seed_roster

CANARY = "canary-not-a-real-secret"


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    (tmp_path / "outside.json").write_text(json.dumps({"token": CANARY, "source": "user"}), encoding="utf-8")
    (tmp_path / "outside.yml").write_text(f"secret: {CANARY}\n", encoding="utf-8")
    (tmp_path / "outside.md").write_text(CANARY, encoding="utf-8")
    return tmp_path


@pytest.fixture
def client(root):
    return TestClient(create_app())


UP = "..%5C..%5Coutside"          # 역슬래시(%5C) — Windows 에서 경로 구분자다


def test_roster_read_cannot_leave_the_roster(client, root):
    r = client.get(f"/api/registry/roster/{UP}")
    assert r.status_code == 404
    assert CANARY not in r.text


def test_roster_delete_cannot_leave_the_roster(client, root):
    assert client.delete(f"/api/registry/roster/{UP}").status_code == 404
    assert (root / "outside.json").exists()


@pytest.mark.parametrize("suffix", ["status", "probe", "models"])
def test_roster_subroutes_reject_escaping_ids(client, root, suffix):
    call = client.get if suffix == "status" else client.post
    assert call(f"/api/registry/roster/{UP}/{suffix}").status_code == 404


def test_harness_read_and_delete_stay_inside(client, root):
    r = client.get(f"/api/registry/harness/{UP}")
    assert r.status_code == 404 and CANARY not in r.text
    assert client.delete(f"/api/registry/harness/{UP}").status_code == 404
    assert (root / "outside.yml").exists(), "하네스 삭제가 레지스트리 밖 .yml 을 지웠다"
    assert client.post("/api/registry/harness/verify", json={"id": "..\\..\\outside"}).status_code == 404


# dsh 프리셋 id 의 경계(D117)는 `tests/model/test_dsh_presets.py::test_a_preset_id_cannot_leave_the_preset_roots` 가 모듈 수준에서 잰다 —
# id 를 받던 `GET /api/registry/harness/presets/{preset_id}` 는 없어졌고, id 는 `POST /api/registry/harness` 의 `spec.preset` 으로 들어온다.


def test_roster_module_boundary(root):
    assert roster.agent_path("..\\..\\outside") is None
    assert roster.get_agent("../outside") is None
    assert roster.exists("..\\..\\outside") is False
    with pytest.raises(KeyError):
        roster.delete_agent("..\\..\\outside")


# ── 자산 이름(S-3) ───────────────────────────────────────────────────
def _struct(**node_extra) -> dict:
    node = {"id": "a", "model": {"id": "claude-code"}, "role_prompt": "x", "skills": [], "rubric": None,
            "output_contract": "prose", **node_extra}
    return {"meta": {"id": "t", "name": "t", "version": 1, "status": "draft", "task_tags": ["general"],
                     "description": "x"},
            "graph": {"nodes": [node], "edges": [], "parallel_groups": [], "final_output": "a"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 1}}


@pytest.mark.parametrize("field, value", [
    ("soul", "../../outside.md"), ("soul", "..\\..\\outside.md"), ("rubric", "../../outside.md"),
    ("role_file", "../../outside.md"), ("skills", ["../../outside.md"]),
])
def test_validator_rejects_asset_names_that_leave_the_registry(root, field, value):
    res = validate_structure(_struct(**{field: value}), registry_dir=storage.registry_dir())
    assert not res.valid, f"{field}={value!r} 가 파일 존재만으로 통과했다"


@pytest.mark.parametrize("field, value", [
    ("soul", "../../outside.md"), ("role_file", "../../outside.md"), ("rubric", "../../outside.md"),
    ("skills", ["../../outside.md"]),
])
def test_composer_never_reads_outside_the_registry(root, field, value):
    node = _struct(**{field: value})["graph"]["nodes"][0]
    assert CANARY not in compose_prompt(node, "", registry_dir=storage.registry_dir())


def test_roster_manifest_soul_is_checked_the_same_way(root):
    doc = {"id": "x", "name": "x", "runtime": "cli", "engine": {"model_id": "claude-code"},
           "harness": {"soul": "../../outside.md"}}
    assert any("harness.soul" in e for e in roster.validate_agent(doc))


@needs_seed_roster
def test_an_agent_runs_role_file_cannot_leave_the_registry(client, root):
    r = client.post("/api/runs", json={"query": "q", "agent": {"id": "claude", "role_file": "../../outside.md"}})
    assert r.status_code == 400
    assert CANARY not in r.text


# ── 채팅 세션 id(S-20) ───────────────────────────────────────────────
@pytest.mark.parametrize("sid", ["a:b", "D:x", "..", ".hidden", "a b"])
def test_session_ids_with_drive_or_stream_syntax_are_rejected(client, sid):
    assert client.get(f"/api/chat/sessions/{sid}").status_code in (400, 404)
    assert sessions.valid_sid(sid) is False
    with pytest.raises(ValueError):
        sessions.save_doc({"id": sid, "messages": [{"role": "user", "text": "q"}]})


def test_existing_session_id_shapes_stay_valid():
    for sid in ("20260731-180840-5ce0", "fixture-mu017b7r-1", sessions.new_session_id()):
        assert sessions.valid_sid(sid)


# ── 공용 헬퍼 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, ok", [
    ("a.md", True), ("한글 이름.md", True), ("..", False), (".", False), ("a/b.md", False),
    ("a\\b.md", False), ("C:x.md", False), ("a:b", False), ("", False), (None, False), ("x\x00.md", False),
])
def test_plain_name(name, ok):
    assert safepath.plain_name(name) is ok


def test_child_requires_the_resolved_path_to_stay_inside(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    assert safepath.child(base, "a", ".json") == base / "a.json"
    assert safepath.child(base, "..", ".json") is None
    assert safepath.inside(base, base / "x" / ".." / ".." / "y") is False
    assert safepath.inside(base, Path(base)) is True


@pytest.fixture
def crowded(tmp_path):
    """한 폴더에 보통 파일 · 폴더와, 밖 · 안 · 없는 곳을 가리키는 링크가 같이 있다."""
    base, outside = tmp_path / "base", tmp_path / "outside"
    for folder in (base, outside, base / "folder"):
        folder.mkdir()
    (base / "file.json").write_text("{}", encoding="utf-8")
    (outside / "secret.json").write_text(CANARY, encoding="utf-8")
    links = {"out": outside, "in": base / "folder", "gone": tmp_path / "gone"}
    links["gone"].mkdir()
    for name, target in links.items():
        _link(target, base / name)
    links["gone"].rmdir()
    yield base
    for name in links:
        (base / name).rmdir() if os.name == "nt" else (base / name).unlink()


@pytest.mark.parametrize("suffix", ["", ".json", ".", "/../../outside/secret.json"])
def test_child_answers_like_resolving_both_paths(crowded, suffix):
    """`child` 는 링크가 아닌 자리를 끝까지 풀지 않고 답한다 - 어떤 이름에서도 답은 두 경로를 다 푼 것과 같아야 한다."""
    names = ["file", "file.json", "folder", "missing", "out", "in", "gone", "..", ".", "...", ".. ", ". ", "file.json.", "file.json ", "folder. ",
             "con", "nul", "CON.json", "com1", "한글 이름", "a" * 300, "q?", "tab\tname"]
    for name in names:
        p = crowded / f"{name}{suffix}"
        expected = p if safepath.plain_name(name) and safepath.inside(crowded, p) else None
        assert safepath.child(crowded, name, suffix) == expected, (name, suffix)
    assert safepath.child(crowded, "out") is None and safepath.child(crowded, "in") == crowded / "in"


def test_child_does_not_resolve_a_plain_entry(crowded, monkeypatch):
    """로스터 하나를 읽는 요청이 같은 폴더를 수백 번 풀었다 - 보통 파일과 아직 없는 이름은 풀지 않고, 링크만 푼다."""
    resolved = []
    real = safepath._resolved
    monkeypatch.setattr(safepath, "_resolved", lambda path: resolved.append(Path(path).name) or real(path))
    assert safepath.child(crowded, "file", ".json") and safepath.child(crowded, "folder") and safepath.child(crowded, "missing", ".json")
    assert resolved == []
    assert safepath.child(crowded, "out") is None
    assert resolved == ["base", "out"]


# ── `resolve()` 의 `\\?\` 접두사 (2026-10-19, Repository 락의 첫 사용 경합) ──────────────────
_windows_only = pytest.mark.skipif(os.name != "nt", reason="`\\\\?\\` 확장 경로 접두사는 Windows 의 realpath 에서만 생긴다")


def _link(target: Path, at: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(at))       # 개발자 모드가 꺼진 기계에서도 된다
    else:
        at.symlink_to(target, target_is_directory=True)


@_windows_only
def test_inside_holds_when_a_folder_appears_between_realpath_probes(tmp_path, monkeypatch):
    """아직 없는 경로를 풀던 중에 다른 스레드가 폴더를 만들어도 `inside` 의 답이 바뀌지 않는다.

    CPython 3.12 의 `ntpath.realpath` 는 접두사를 벗기기 전에 경로를 한 번 더 열어 보는데, 첫 탐침(3, PATH_NOT_FOUND)과
    그 검증 탐침(2, FILE_NOT_FOUND)의 오류 코드가 다르면 `\\\\?\\` 를 남긴다. 첫 탐침이 실패한 바로 뒤에 폴더가 생기는 그
    끼어들기를 그대로 주입한다 — 고치기 전에는 `inside` 가 False 였고 Repository 락이 "cannot be used safely" 로 거절됐다.
    """
    base = tmp_path / "base"
    base.mkdir()
    folder = base / "config" / "repository_bundles"
    candidate = folder / "edits.lock"
    real_probe = ntpath._getfinalpathname
    injected = []

    def probe(path):
        try:
            return real_probe(path)
        except OSError:
            if not injected:                                 # 첫 실패 직후, 다른 스레드가 폴더를 만든 것처럼
                injected.append(path)
                folder.mkdir(parents=True)
            raise

    monkeypatch.setattr(ntpath, "_getfinalpathname", probe)
    assert safepath.inside(base, candidate) is True
    assert injected, "끼어들기가 주입되지 않았다 — 시험이 아무것도 재지 못했다"


@_windows_only
@pytest.mark.parametrize("base_form, candidate_form, expected", [
    (r"C:\data", r"C:\data\x\edits.lock", True),
    (r"\\?\C:\data", r"C:\data\x\edits.lock", True),
    (r"C:\data", r"\\?\C:\data\x\edits.lock", True),
    (r"\\?\C:\data", r"\\?\C:\data\x\edits.lock", True),
    (r"\\?\UNC\srv\share\data", r"\\srv\share\data\x\edits.lock", True),
    (r"\\srv\share\data", r"\\?\UNC\srv\share\data\x\edits.lock", True),
    (r"\\?\C:\data", r"\\?\C:\data", True),
    (r"\\?\C:\data", r"C:\data2\x", False),                  # 글자만 겹치는 형제 폴더
    (r"C:\data", r"\\?\C:\other\x", False),
    (r"C:\data", r"\\?\D:\data\x", False),                   # 드라이브가 다르다
    (r"\\?\UNC\srv\share\data", r"\\srv\other\data\x", False),
    (r"\\?\Volume{1234}\data", r"\\?\Volume{1234}\data\x", True),   # 모르는 꼴은 건드리지 않는다
    (r"\\?\Volume{1234}\data", r"C:\data\x", False),         # 짐작해 맞추지 않는다 — 거절 쪽이 안전하다
])
def test_inside_reads_prefixed_and_plain_forms_as_the_same_place(monkeypatch, base_form, candidate_form, expected):
    forms = {"base": base_form, "candidate": candidate_form}
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: Path(forms[self.parts[0]]))
    assert safepath.inside(Path("base"), Path("candidate")) is expected


def test_inside_still_refuses_a_link_that_leaves_the_base(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = base / "linked"
    _link(outside, link)
    try:
        assert safepath.inside(base, link) is False
        assert safepath.inside(base, link / "edits.lock") is False
        assert safepath.child(base, "linked") is None
    finally:
        os.rmdir(link) if os.name == "nt" else link.unlink()


# 열어 보기만 해도 다른 컴퓨터에 로그인하는 표기(D438) -----------------------------------------
_B = "\\"
_ON_A_SERVER = {"plain": (_B * 2, _B), "slashes": ("//", "/"), "mixed": (_B + "/", "/"), "mixed-back": ("/" + _B, _B),
                "extended": (_B * 2 + "?" + _B + "UNC" + _B, _B), "extended-mixed": (_B + "/?/UNC/", "/"),
                "native": (_B + "??" + _B + "UNC" + _B, _B), "native-slashes": ("/??/UNC/", "/")}
_OPENERS = {
    "folder picker": lambda raw, here: folders.list_dir(raw),
    "new folder": lambda raw, here: folders.create_dir(raw, "x", init_git=False),
    "project": lambda raw, here: projects.add_project(raw),
    "connection folder": lambda raw, here: tasks.normalize_roots([{"name": "work", "path": raw}]),
    "chat folder": lambda raw, here: engine_threads.check_workspace({"path": raw}),
    "chats of a folder": lambda raw, here: engine_threads.folder_threads(raw),
    "team run from a chat": lambda raw, here: chat_engine_teams.workspace_ref({"allow": {"workspace_roots": [{"name": "work", "path": str(here)}]}}, raw),
    "file for a tool": lambda raw, here: script_tools.with_files([{"name": "file", "kind": "file"}], {"file": raw}, here),
    "project setup file": lambda raw, here: cli._read_project_setup(raw + ".json"),
    "folder of a run": lambda raw, here: workspace.check_run_workspace({"policy": {"workspace": "optional"}}, raw),
    "file of a run": lambda raw, here: runs_api._resolve_attachments([raw]),
}


@pytest.fixture
def never_opened(monkeypatch):
    """서버 이름이 든 경로를 풀거나 여는 순간 떨어진다 - Windows 는 그때 이미 그 서버에 로그인을 보낸다."""
    def watch(name):
        real = getattr(Path, name)

        def ask(self, *args, **kwargs):
            assert "audit.invalid" not in str(self), f"{name}() reached {self}"
            return real(self, *args, **kwargs)
        monkeypatch.setattr(Path, name, ask)
    for name in ("resolve", "stat", "lstat", "iterdir"):
        watch(name)


@pytest.mark.parametrize("spelling", _ON_A_SERVER)
@pytest.mark.parametrize("place", _OPENERS)
def test_a_path_on_another_computer_is_refused_before_it_is_opened(place, spelling, never_opened, tmp_path):
    if os.name != "nt" and place in ("folder picker", "new folder") and spelling not in ("plain", "extended"):
        pytest.skip("POSIX 의 //x 는 평범한 경로다")
    head, sep = _ON_A_SERVER[spelling]
    with pytest.raises((ValueError, EngineError, tasks.Invalid, HTTPException)) as refused:
        _OPENERS[place](head + sep.join(("audit.invalid", "share", "x")), tmp_path)
    assert "audit.invalid" not in str(refused.value) or place == "file for a tool"      # 도구는 받은 이름을 부른 쪽에 그대로 돌려준다


@pytest.mark.parametrize("spelling", _ON_A_SERVER)
def test_a_connections_folder_on_another_computer_is_never_opened(spelling, never_opened):
    head, sep = _ON_A_SERVER[spelling]
    assert assistant_threads._place(head + sep.join(("audit.invalid", "share", "x"))) is None


@pytest.mark.parametrize("spelling", _ON_A_SERVER)
def test_project_lookup_and_workspace_validation_refuse_network_paths_before_resolve(spelling, never_opened, monkeypatch):
    head, sep = _ON_A_SERVER[spelling]
    raw = head + sep.join(("audit.invalid", "share", "x"))
    monkeypatch.setattr(projects, "_read", lambda _path: {"schema": 1, "projects": [{"project_key": "local/demo", "clones": []}]})
    with pytest.raises(projects.ProjectError) as refused:
        projects.key_for_path(raw)
    assert "audit.invalid" not in str(refused.value)
    assert projects._inside_git_tree(Path(raw)) is True
    assert projects.takes_worktree(raw) is False
    with pytest.raises(workspace.WorkspaceError) as ws_refused:
        workspace.validate_workspace_path(raw)
    assert "audit.invalid" not in str(ws_refused.value)


@pytest.mark.parametrize("raw", ["C:\\work\\repo", "C:/work/repo", "/home/me/repo", "~/repo", "repo", ".", "..\\repo", "C:\\\\work", "a//b", "a\\\\b",
                                 "\\work", "/work", "\\?\\x", "C:\\??\\UNC\\x", "UNC\\server\\share", "", " "])
def test_a_path_on_this_computer_is_not_taken_for_another_one(raw):
    assert not safepath.network_path(raw)


@pytest.mark.parametrize("suffix", ["/other", "\\other", "/../other", ":stream", "\x00", None])
def test_child_refuses_non_leaf_suffix_before_touching_disk(tmp_path, monkeypatch, suffix):
    monkeypatch.setattr(safepath, "_no_link_at", lambda *_: pytest.fail("unsafe name reached lstat"))
    monkeypatch.setattr(safepath, "_resolved", lambda *_: pytest.fail("unsafe name reached resolve"))
    assert safepath.child(tmp_path, "safe", suffix) is None


def test_child_keeps_relative_base_and_unicode_filename():
    base = Path("relative") / "folder"
    assert safepath.child_entry(base, "가나다", ".json") == base / "가나다.json"
    assert safepath.child_entry(Path("."), "한글 이름.md") == Path("한글 이름.md")


def test_auth_probe_only_checks_local_files(tmp_path, monkeypatch):
    from backend import availability

    config = tmp_path / "auth"
    config.touch()
    assert availability.login_evidence({"auth_file": str(config)}) == (True, "auth_file")
    monkeypatch.setattr(Path, "is_file", lambda *_: pytest.fail("network file stat"))
    for path in (r"\\audit.invalid\share\auth", "//audit.invalid/share/auth", r"\??\UNC\audit.invalid\share\auth"):
        assert availability.login_evidence({"auth_file": path}) == (False, "auth_file")


@pytest.mark.skipif(os.name != "nt", reason="Windows drive mappings")
def test_local_looking_network_drive_is_refused_before_resolve(tmp_path, monkeypatch):
    import subprocess
    from backend import availability
    from backend.accounts import store

    monkeypatch.setattr(store, "_drive_is_remote", lambda path: True)
    monkeypatch.setattr(Path, "resolve", lambda *_args, **_kwargs: pytest.fail("network path resolved"))
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: pytest.fail("network path ran subprocess"))
    monkeypatch.setattr(projects, "_read", lambda _path: {"schema": 1, "projects": [{"project_key": "local/demo", "clones": []}]})
    with pytest.raises(EngineError):
        engine_threads.check_workspace({"path": str(tmp_path)})
    with pytest.raises(folders.FolderError):
        folders.list_dir(str(tmp_path))
    with pytest.raises(projects.ProjectError):
        projects._local_path(str(tmp_path))
    with pytest.raises(projects.ProjectError):
        projects.key_for_path(tmp_path)
    assert projects._inside_git_tree(tmp_path) is True
    assert projects.takes_worktree(str(tmp_path)) is False
    with pytest.raises(workspace.WorkspaceError):
        workspace.validate_workspace_path(str(tmp_path))
    with pytest.raises(workspace.WorkspaceError):
        workspace._git(tmp_path, "rev-parse", "--show-toplevel")
    assert availability.login_evidence({"auth_file": str(tmp_path)}) == (False, "auth_file")
