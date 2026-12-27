"""세션 상태 · 미읽음 표지와 worktree/project 롤업 순수 모델 및 영속 저장소 단위 시험(WP22 · ADE3 · M2, D169)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import audit, session_state, sessions, storage
from backend.run_manager import RunHandle


@pytest.mark.parametrize("waiting", [False, True])
def test_active_chat_run_wins_over_a_later_dated_finished_run(tmp_path, monkeypatch, waiting):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(session_state, "utc_now", lambda: "2026-10-22T01:00:00Z")
    run_dir = tmp_path / "runs" / "2026-10-22" / "run_finished"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({
        "run_id": "finished", "status": "completed", "timestamp": "2099-01-01T00:00:00Z",
    }), encoding="utf-8")
    sessions.save_doc({"id": "active_chat", "messages": [
        {"role": "assistant", "text": "Earlier answer", "run_id": "finished"},
    ]})
    handle = RunHandle("active")
    handle.runner = SimpleNamespace(
        chat_session_id="active_chat", node_states={
            "worker": {"state": "waiting" if waiting else "running", "reason": "awaiting_gate" if waiting else None},
        },
    )
    manager = SimpleNamespace(handles={handle.run_id: handle})

    row = session_state.snapshot(manager, root=tmp_path)["sessions"]["chat:active_chat"]
    assert row["state"] == ("Waiting" if waiting else "Running")
    assert row["since"] == "2026-10-22T01:00:00Z"
    assert row["unread"] is False
    assert row["evidence"] == "run"


@pytest.mark.parametrize("status", ["failed", "timeout", "aborted_budget", "verification_failed", "stopped"])
def test_previous_completed_turn_cannot_hide_latest_unsuccessful_run(status: str) -> None:
    row = session_state.evaluate_session(run_status=status, has_completed_turn=True, marked_unread=True)
    assert row["state"] == ("Stopped" if status == "stopped" else "Failed")
    assert row["unread"] is True


def test_session_key_helpers_and_validation() -> None:
    assert session_state.chat_key("s1") == "chat:s1"
    assert session_state.run_key("r1") == "run:r1"
    assert session_state.run_key("r1", "n1") == "run:r1/n1"
    assert session_state.term_key("t1") == "term:t1"
    assert session_state.ext_key("local", "task1") == "ext:local/task1"

    for valid in ("chat:s1", "run:r1", "run:r1/node_a", "term:abc-123", "ext:conn/task_1"):
        assert session_state.valid_session_key(valid) is True, valid

    for invalid in (
        None,
        123,
        "",
        "chat:",
        "run:",
        "term:",
        "ext:",
        "ext:conn-without-slash",
        "ext:/missing_conn",
        "ext:conn/",
        "run:/leading",
        "run:trailing/",
        "run:double//slash",
        "unknown:123",
        " chat:s1",
        "chat:s1 ",
        "chat:s\n1",
        "chat:" + ("x" * 300),
    ):
        assert session_state.valid_session_key(invalid) is False, repr(invalid)


def test_evaluate_session_precedence_all_nine_rows() -> None:
    # Row 1: approval_pending wins over run_waiting, screen_waiting, run_active, hook_working, completed, failed
    row1 = session_state.evaluate_session(
        approval_pending=True,
        approval_reason="shell",
        run_waiting=True,
        screen_waiting=True,
        run_active=True,
        hook_working=True,
        run_status="completed",
        completed_at="2026-10-22T01:00:00+00:00",
        worktree_id="wt1",
    )
    assert row1["state"] == "Waiting"
    assert row1["evidence"] == "approval"
    assert row1["reason"] == "shell"
    assert row1["worktree_id"] == "wt1"

    # Row 2: run_waiting wins over screen_waiting and run_active
    row2 = session_state.evaluate_session(
        run_waiting=True,
        run_waiting_reason="gate_review",
        screen_waiting=True,
        run_active=True,
        hook_working=True,
    )
    assert row2["state"] == "Waiting"
    assert row2["evidence"] == "run"
    assert row2["reason"] == "gate_review"

    # Row 3: screen_waiting wins over run_active and hook_working
    row3 = session_state.evaluate_session(
        screen_waiting=True,
        run_active=True,
        hook_working=True,
    )
    assert row3["state"] == "Waiting"
    assert row3["evidence"] == "screen"
    assert row3["reason"] == "terminal_prompt"

    # Row 4: run_active -> Running (evidence="run")
    row4 = session_state.evaluate_session(
        run_active=True,
        hook_working=True,
        run_status="completed",
    )
    assert row4["state"] == "Running"
    assert row4["evidence"] == "run"

    # Row 5: hook_working -> Running (evidence="hook")
    row5 = session_state.evaluate_session(
        hook_working=True,
        run_status="completed",
        completed_at="2026-10-22T01:00:00+00:00",
    )
    assert row5["state"] == "Running"
    assert row5["evidence"] == "hook"

    # Row 6: completed and not seen since completed_at -> Done + unread=True
    row6_unseen = session_state.evaluate_session(
        run_status="completed",
        completed_at="2026-10-22T02:00:00+00:00",
        seen_at="2026-10-22T01:00:00+00:00",
    )
    assert row6_unseen["state"] == "Done"
    assert row6_unseen["unread"] is True
    assert row6_unseen["evidence"] == "run"

    # Once seen (seen_at >= completed_at), Done clears to Row 9 (state=None, unread=False, evidence="none")
    row6_seen = session_state.evaluate_session(
        run_status="completed",
        completed_at="2026-10-22T02:00:00+00:00",
        seen_at="2026-10-22T02:00:00+00:00",
    )
    assert row6_seen["state"] is None
    assert row6_seen["unread"] is False
    assert row6_seen["evidence"] == "none"

    # Row 7: failed statuses -> Failed (evidence="run"), persists even after seen, clears when new run starts
    for status in ("failed", "timeout", "aborted_budget", "verification_failed", "parse_error"):
        unseen_fail = session_state.evaluate_session(
            run_status=status,
            completed_at="2026-10-22T03:00:00+00:00",
            seen_at=None,
        )
        assert unseen_fail["state"] == "Failed"
        assert unseen_fail["unread"] is True
        assert unseen_fail["evidence"] == "run"
        assert unseen_fail["reason"] == status

        seen_fail = session_state.evaluate_session(
            run_status=status,
            completed_at="2026-10-22T03:00:00+00:00",
            seen_at="2026-10-22T04:00:00+00:00",
        )
        assert seen_fail["state"] == "Failed"
        assert seen_fail["unread"] is False
        assert seen_fail["evidence"] == "run"

    restarted = session_state.evaluate_session(
        run_active=True,
        run_status="failed",
        completed_at="2026-10-22T03:00:00+00:00",
    )
    assert restarted["state"] == "Running"

    # Row 8: stopped -> Stopped (evidence="run")
    row8 = session_state.evaluate_session(
        run_status="stopped",
        since="2026-10-22T03:30:00+00:00",
    )
    assert row8["state"] == "Stopped"
    assert row8["unread"] is False
    assert row8["evidence"] == "run"

    # Row 9: no evidence -> state=None, unread=False, evidence="none"
    row9 = session_state.evaluate_session()
    assert row9 == {
        "state": None,
        "unread": False,
        "since": None,
        "worktree_id": None,
        "evidence": "none",
        "reason": None,
    }


def test_terminal_screen_waiting_detects_dialogs_and_never_produces_done() -> None:
    # DIALOG_MARKS detection
    assert session_state.terminal_screen_waiting("Do you trust the files in this folder?\n❯ 1. Yes, continue") is True
    assert session_state.terminal_screen_waiting("Quick safety check: Press enter to continue") is True

    # kimi_trust_prompt detection (enclosed by horizontal rule lines at the bottom)
    kimi_buf = (
        "────────────────────────────────────────\r\n"
        "Trust this folder?\r\n"
        "❯ Trust this folder\r\n"
        "  Don't trust\r\n"
        "────────────────────────────────────────\r\n"
    )
    assert session_state.terminal_screen_waiting(kimi_buf) is True

    # Normal terminal output or finished command prompt is False and never produces Done
    for normal_buf in ("", "$ echo done\r\ndone\r\n$ ", "Task completed successfully.\r\n"):
        scr = session_state.terminal_screen_waiting(normal_buf)
        assert scr is False
        evaluated = session_state.evaluate_session(screen_waiting=scr, hook_working=False)
        assert evaluated["state"] is None
        assert evaluated["state"] != "Done"
        assert evaluated["unread"] is False


def test_terminal_screen_waiting_caches_identical_buffers_and_invalidates_on_monkeypatch(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.terminal import scrape

    calls = 0
    real_render = scrape.render

    def counting_render(text: str, *, cols: int = scrape.DEFAULT_COLS, rows: int = scrape.DEFAULT_ROWS):
        nonlocal calls
        calls += 1
        return real_render(text, cols=cols, rows=rows)

    monkeypatch.setattr(scrape, "render", counting_render)
    buf = "Do you trust the files in this folder?\n❯ 1. Yes, continue"
    assert session_state.terminal_screen_waiting(buf) is True
    assert session_state.terminal_screen_waiting(buf) is True
    assert calls == 1

    # Different buffer or dimensions miss cache
    assert session_state.terminal_screen_waiting(buf, cols=80) is True
    assert calls == 2

    # Monkeypatching scrape invalidates cached entries immediately
    monkeypatch.setattr(scrape, "looks_like_dialog", lambda _screen: False)
    assert session_state.terminal_screen_waiting(buf) is False


def test_snapshot_includes_uppercase_json_and_preserves_chat_union(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _data_root(tmp_path, monkeypatch)
    monkeypatch.setattr(storage, "runs_dir", lambda: root / "runs")
    chat_dir = root / "runs" / "chat" / "sessions"
    chat_dir.mkdir(parents=True)
    # Uppercase .JSON and Unicode long-s (.jſon) match Path.glob("*.json") semantics per OS
    for fname, sid in (("upper_chat.JSON", "upper_chat"), ("long_s.j\u017fon", "long_s")):
        fpath = chat_dir / fname
        fpath.write_text(json.dumps({
            "id": sid, "updated_at": "2026-10-25T00:00:00+00:00", "turns": 1,
        }), encoding="utf-8")
        snap = session_state.snapshot(root=root)
        expected_found = any(p.name == fname for p in chat_dir.glob("*.json"))
        assert (f"chat:{sid}" in snap["sessions"]) is expected_found
        fpath.unlink()

    # Union semantics: 201 files where oldest-by-name has newest mtime still keeps all 201
    monkeypatch.setattr(sessions._db, "available", lambda: False)
    for i in range(201):
        p = chat_dir / f"c_{i:03d}.json"
        p.write_text(json.dumps({"id": f"c_{i:03d}", "updated_at": "2026-10-25T00:00:00+00:00"}), encoding="utf-8")
        # Make c_000 newest by mtime so list_docs(limit=200) takes c_000 + 199 others while filename[-200:] takes c_001..c_200
        ts = 1_760_000_000 + (500 if i == 0 else i)
        import os
        os.utime(p, (ts, ts))
    snap_union = session_state.snapshot()
    found_c = [k for k in snap_union["sessions"] if k.startswith("chat:c_")]
    assert len(found_c) == 201

    # Filename order matches Path sorting on Windows including Unicode case-folding (e.g. U+212A Kelvin sign)
    case_dir = tmp_path / "case_root" / "runs" / "chat" / "sessions"
    case_dir.mkdir(parents=True)
    for i in range(199):
        (case_dir / f"z_{i:03d}.json").write_text(
            json.dumps({"id": f"z_{i:03d}", "updated_at": "2026-10-25T00:00:00+00:00"}), encoding="utf-8"
        )
    for stem in ("\u212a_file", "l_file"):
        (case_dir / f"{stem}.json").write_text(
            json.dumps({"id": stem, "updated_at": "2026-10-25T00:00:00+00:00"}), encoding="utf-8"
        )
    snap_case = session_state.snapshot(root=tmp_path / "case_root")
    expected_tail = {p.stem for p in sorted(case_dir.glob("*.json"))[-200:]}
    actual_keys = {k.removeprefix("chat:") for k in snap_case["sessions"] if k.startswith("chat:")}
    assert actual_keys == expected_tail

    # Corrupt doc (messages: 1) aborting list_docs() must NOT cause fallback scan to skip valid sessions
    corrupt_root = _data_root(tmp_path / "corrupt_root", monkeypatch)
    corrupt_dir = corrupt_root / "runs" / "chat" / "sessions"
    corrupt_dir.mkdir(parents=True)
    monkeypatch.setattr(storage, "runs_dir", lambda: corrupt_root / "runs")
    import os
    for i in range(200):
        p = corrupt_dir / f"good_{i:03d}.json"
        p.write_text(json.dumps({"id": f"good_{i:03d}", "updated_at": "2026-10-25T00:00:00+00:00", "messages": []}), encoding="utf-8")
        ts = 1_760_000_000 + (300 + i if i < 150 else i)
        os.utime(p, (ts, ts))
    bad = corrupt_dir / "bad_corrupt.json"
    bad.write_text(json.dumps({"id": "bad_corrupt", "updated_at": "2026-10-25T00:00:00+00:00", "messages": 1}), encoding="utf-8")
    os.utime(bad, (1_760_000_250, 1_760_000_250))
    snap_corrupt = session_state.snapshot()
    good_found = [k for k in snap_corrupt["sessions"] if k.startswith("chat:good_")]
    assert len(good_found) == 200

    # A .json directory plus a corrupt doc (messages: 1) inside the last 200 slice must not crash snapshot()
    dir_root = tmp_path / "dir_corrupt_root"
    dir_chat = dir_root / "runs" / "chat" / "sessions"
    dir_chat.mkdir(parents=True)
    for i in range(199):
        (dir_chat / f"good_{i:03d}.json").write_text(
            json.dumps({"id": f"good_{i:03d}", "updated_at": "2026-10-25T00:00:00+00:00", "messages": []}), encoding="utf-8"
        )
    (dir_chat / "z_corrupt.json").write_text(
        json.dumps({"id": "z_corrupt", "updated_at": "2026-10-25T00:00:00+00:00", "messages": 1}), encoding="utf-8"
    )
    (dir_chat / "zzz_backup.json").mkdir()
    snap_dir = session_state.snapshot(root=dir_root)
    expected_good = len([p for p in sorted(dir_chat.glob("*.json"))[-200:] if p.stem.startswith("good_")])
    assert len([k for k in snap_dir["sessions"] if k.startswith("chat:good_")]) == expected_good
    assert "chat:z_corrupt" in snap_dir["sessions"]

    # PermissionError on one file's stat() must NOT abort the fallback scan, and each file is stat()'d once
    perm_root = tmp_path / "perm_root"
    perm_chat = perm_root / "runs" / "chat" / "sessions"
    perm_chat.mkdir(parents=True)
    for i in range(60):
        (perm_chat / f"p_{i:03d}.json").write_text(
            json.dumps({"id": f"p_{i:03d}", "updated_at": "2026-10-25T00:00:00+00:00", "messages": []}), encoding="utf-8"
        )
    stat_calls: dict[str, int] = {}
    real_stat = Path.stat

    def flaky_stat(self: Path, *args, **kwargs):
        if self.parent == perm_chat:
            stat_calls[self.name] = stat_calls.get(self.name, 0) + 1
            if self.name == "p_020.json":
                raise PermissionError("simulated access denied")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)
    snap_perm = session_state.snapshot(root=perm_root)
    assert len([k for k in snap_perm["sessions"] if k.startswith("chat:p_")]) == 59
    assert all(count == 1 for count in stat_calls.values())


def test_most_urgent_state_and_rollups_across_worktrees_and_projects() -> None:
    # Urgency order: Waiting > Failed > Running > Done > Stopped > None
    assert session_state.most_urgent_state(["Stopped", "Done", "Running", "Failed", "Waiting", None]) == "Waiting"
    assert session_state.most_urgent_state(["Stopped", "Done", "Running", "Failed"]) == "Failed"
    assert session_state.most_urgent_state(["Stopped", "Done", "Running"]) == "Running"
    assert session_state.most_urgent_state(["Stopped", "Done"]) == "Done"
    assert session_state.most_urgent_state(["Stopped", None]) == "Stopped"
    assert session_state.most_urgent_state([None]) is None
    assert session_state.most_urgent_state([]) is None

    sessions_map = {
        "chat:s1": {"state": "Done", "unread": True, "worktree_id": "wt_a", "project_id": "proj_1"},
        "run:r1": {"state": "Running", "unread": False, "worktree_id": "wt_a", "project_id": "proj_1"},
        "term:t1": {"state": "Failed", "unread": False, "worktree_id": "wt_b", "project_id": "proj_1"},
        "chat:s2": {"state": "Stopped", "unread": False, "worktree_id": "wt_c", "project_id": "proj_2"},
    }
    registered_wts = {
        "wt_a": {"project_id": "proj_1"},
        "wt_b": {"project_id": "proj_1"},
        "wt_c": {"project_id": "proj_2"},
        "wt_empty": {"project_id": "proj_3"},
    }
    wt_rollup = session_state.rollup_worktrees(sessions_map, registered_worktrees=registered_wts)
    assert wt_rollup["wt_a"] == {"state": "Running", "unread": True, "project_id": "proj_1"}
    assert wt_rollup["wt_b"] == {"state": "Failed", "unread": False, "project_id": "proj_1"}
    assert wt_rollup["wt_c"] == {"state": "Stopped", "unread": False, "project_id": "proj_2"}
    assert wt_rollup["wt_empty"] == {"state": None, "unread": False, "project_id": "proj_3"}

    proj_rollup = session_state.rollup_projects(wt_rollup, registered_projects=["proj_1", "proj_2", "proj_3"])
    assert proj_rollup["proj_1"] == {"state": "Failed", "unread": True}
    assert proj_rollup["proj_2"] == {"state": "Stopped", "unread": False}
    assert proj_rollup["proj_3"] == {"state": None, "unread": False}


def test_seen_persistence_mark_seen_and_mark_unread(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")

    # Missing seen.json returns empty structure
    assert session_state.load_seen(tmp_path) == {"schema": 1, "seen": {}, "unread": {}}

    # Corrupt seen.json is handled resiliently
    seen_file = session_state.seen_path(tmp_path)
    seen_file.parent.mkdir(parents=True, exist_ok=True)
    seen_file.write_text("{not valid json", encoding="utf-8")
    assert session_state.load_seen(tmp_path) == {"schema": 1, "seen": {}, "unread": {}}

    with pytest.raises(session_state.SeenUnavailable):
        session_state.mark_seen("chat:c100", root=tmp_path)
    assert seen_file.read_text(encoding="utf-8") == "{not valid json"
    seen_file.write_text('{"schema": 1, "seen": {}, "unread": {}}', encoding="utf-8")

    # Prepare a completed chat session and linked run on disk
    run_dir = tmp_path / "runs" / "2026-10-22" / "run_r100"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(
        json.dumps({
            "run_id": "r100",
            "status": "completed",
            "timestamp": "2026-10-22T05:00:00+00:00",
        }),
        encoding="utf-8",
    )
    sessions.save_doc({
        "id": "c100",
        "title": "Session 100",
        "updated_at": "2026-10-22T05:00:00+00:00",
        "messages": [
            {"role": "user", "text": "hello"},
            {"role": "assistant", "text": "world", "run_id": "r100"},
        ],
    })

    # Initially unseen -> Done + unread=True
    snap0 = session_state.snapshot(root=tmp_path)
    assert snap0["sessions"]["chat:c100"]["state"] == "Done"
    assert snap0["sessions"]["chat:c100"]["unread"] is True

    # Mark seen -> Done clears, unread=False, persisted to config/seen.json
    res_seen = session_state.mark_seen("chat:c100", unread=False, root=tmp_path)
    assert res_seen["ok"] is True
    assert res_seen["state"] is None
    assert res_seen["unread"] is False
    persisted = session_state.load_seen(tmp_path)
    assert "chat:c100" in persisted["seen"]
    assert "chat:c100" not in persisted["unread"]

    # Mark unread (Acceptance #2) -> unread=True, Done restored, persisted across reload
    res_unread = session_state.mark_seen("chat:c100", unread=True, root=tmp_path)
    assert res_unread["ok"] is True
    assert res_unread["unread"] is True
    assert res_unread["state"] == "Done"
    persisted_after = session_state.load_seen(tmp_path)
    assert "chat:c100" in persisted_after["unread"]
    assert "chat:c100" not in persisted_after["seen"]

    snap_reloaded = session_state.snapshot(root=tmp_path)
    assert snap_reloaded["sessions"]["chat:c100"]["state"] == "Done"
    assert snap_reloaded["sessions"]["chat:c100"]["unread"] is True


# ── WP04 원장 — 실제 작성기(audit.emit + flush)가 쓴 행을 상태 표가 읽는다 ─────────────


def _data_root(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setattr(storage, "root", lambda: root)
    return root


def _write_run(root: Path, run_id: str, **fields) -> None:
    run_dir = root / "runs" / "2026-10-25" / f"run_{run_id}"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({"run_id": run_id, **fields}), encoding="utf-8")


def test_terminal_session_written_by_the_real_ledger_writer_appears_in_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _data_root(tmp_path, monkeypatch)
    # 리뷰의 재현 그대로 — 작성기가 쓰는 정본 칸은 `session_id` 다(`session_key` 는 어느 작성기도 쓰지 않는다)
    started = audit.emit("turn.started", agent_id="fixture", session_id="term:fixture", turn=1, data_root=root)
    assert started["session_id"] == "term:fixture" and "session_key" not in started
    assert audit.flush()
    row = session_state.snapshot(root=root)["sessions"]["term:fixture"]
    assert (row["state"], row["evidence"], row["since"]) == ("Running", "hook", started["ts"])

    audit.emit("turn.completed", agent_id="fixture", session_id="term:fixture", turn=1,
               payload={"status": "idle"}, data_root=root)
    ended = audit.emit("session.ended", agent_id="fixture", session_id="term:fixture",
                       payload={"status": "exited"}, data_root=root)
    assert audit.flush()
    row = session_state.snapshot(root=root)["sessions"]["term:fixture"]
    # 턴이 끝난 터미널은 살아 있는 터미널처럼 표지가 없다 — 원장의 턴 끝이 Done 을 만들지 않는다
    assert (row["state"], row["unread"], row["since"]) == (None, False, ended["ts"])


@pytest.mark.parametrize("status, state, unread", [("ok", "Done", True), ("timeout", "Failed", True), ("stopped", "Stopped", False)])
def test_runner_legacy_node_kinds_are_normalized_and_roll_up_to_the_run_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, state: str, unread: bool,
) -> None:
    root = _data_root(tmp_path, monkeypatch)
    # 팀 러너가 지금도 쓰는 옛 종류(node_start · node_end) — 작성기가 run_id + node 로 `run:<run>/<node>` 를 만든다
    for nid in ("writer", "reviewer"):
        audit.emit("node_start", f"node_start: {nid}", agent_id="fixture", run_id="ledger_run", node=nid, iteration=1,
                   payload={"transport": "headless"}, data_root=root)
    audit.emit("node_end", "node_end: writer", agent_id="fixture", run_id="ledger_run", node="writer", iteration=1,
               payload={"status": "ok"}, data_root=root)
    assert audit.flush()
    written = [json.loads(line) for path in (root / "audit").glob("*.jsonl")
               for line in path.read_text(encoding="utf-8").splitlines()]
    assert [(row["kind"], row["session_id"]) for row in written] == [
        ("node_start", "run:ledger_run/writer"), ("node_start", "run:ledger_run/reviewer"), ("node_end", "run:ledger_run/writer"),
    ]
    sessions_map = session_state.snapshot(root=root)["sessions"]
    # 노드 세션은 run 줄 하나로 모이고, 한 노드가 끝나도 다른 노드의 턴이 열려 있으면 Running 이다
    assert not [key for key in sessions_map if key.startswith("run:ledger_run/")]
    assert sessions_map["run:ledger_run"]["state"] == "Running"

    audit.emit("node_end", "node_end: reviewer", agent_id="fixture", run_id="ledger_run", node="reviewer", iteration=1,
               payload={"status": status}, data_root=root)
    assert audit.flush()
    row = session_state.snapshot(root=root)["sessions"]["run:ledger_run"]
    assert (row["state"], row["unread"], row["evidence"]) == (state, unread, "run")
    assert row["reason"] == ("timeout" if state == "Failed" else None)


def test_chat_session_turns_from_the_ledger_count_when_no_run_record_is_linked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _data_root(tmp_path, monkeypatch)
    # 채팅 run 의 노드는 `chat:<id>` 를 쓴다. 연결된 run 기록이 없으면(옛 실패 턴 · 보존 창 밖) 원장이 근거다
    turn = dict(agent_id="fixture", run_id="chat_run", node="worker", session_id="chat:ledger_chat", turn=1, data_root=root)
    audit.emit("node_start", "node_start: worker", payload={"transport": "headless"}, **turn)
    assert audit.flush()
    assert session_state.snapshot(root=root)["sessions"]["chat:ledger_chat"]["state"] == "Running"
    done = audit.emit("node_end", "node_end: worker", payload={"status": "ok"}, **turn)
    assert audit.flush()
    row = session_state.snapshot(root=root)["sessions"]["chat:ledger_chat"]
    assert (row["state"], row["unread"], row["since"]) == ("Done", True, done["ts"])
    session_state.mark_seen("chat:ledger_chat", root=root)
    assert session_state.snapshot(root=root)["sessions"]["chat:ledger_chat"]["state"] is None


@pytest.mark.parametrize("kind", ["run", "chat"])
def test_a_stale_open_ledger_turn_never_overrides_the_run_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    root = _data_root(tmp_path, monkeypatch)
    # 끝 사건 없이 죽은 턴이 원장에 열린 채 남았다. run 기록(run.json)이 정본이라 Running 이 되지 않는다
    if kind == "run":
        _write_run(root, "stale", status="failed", timestamp="2026-10-25T00:00:00+00:00")
        audit.emit("node_start", "node_start: worker", agent_id="fixture", run_id="stale", node="worker", iteration=1,
                   payload={"transport": "headless"}, data_root=root)
        key, expected = "run:stale", "Failed"
    else:
        _write_run(root, "linked", status="completed", timestamp="2026-10-25T00:00:00+00:00", chat_session_id="linked_chat")
        audit.emit("node_start", "node_start: worker", agent_id="fixture", run_id="crashed", node="worker",
                   session_id="chat:linked_chat", turn=2, payload={"transport": "headless"}, data_root=root)
        key, expected = "chat:linked_chat", "Done"
    assert audit.flush()
    assert session_state._collect_ledger_sessions(root)[key]["turn_active"] is True
    row = session_state.snapshot(root=root)["sessions"][key]
    assert (row["state"], row["evidence"]) == (expected, "run")


# ── 채팅 문서 읽기의 경로 거름(D117) ─────────────────────────────────────────


def _outside_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    root = _data_root(tmp_path / "data", monkeypatch)
    folder = root / "runs" / "chat" / "sessions"
    folder.mkdir(parents=True)
    (folder / "inside_chat.json").write_text(json.dumps({"id": "inside_chat", "messages": []}), encoding="utf-8")
    # 데이터 뿌리 밖의 합성 문서 — 읽히면 그 안의 run 연결이 그 run 의 미읽음 표지를 지운다
    (tmp_path / "outside.json").write_text(json.dumps({"id": "outside", "messages": [
        {"role": "assistant", "text": "Outside answer", "run_id": "outside_run"},
    ]}), encoding="utf-8")
    return root, folder


@pytest.mark.parametrize("explicit_root", [True, False], ids=["explicit-root", "default-root"])
def test_mark_seen_never_reads_a_chat_document_outside_the_session_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit_root: bool,
) -> None:
    root, folder = _outside_layout(tmp_path, monkeypatch)
    seen_file = session_state.seen_path(root)
    seen_file.parent.mkdir(parents=True)
    seen_file.write_text(json.dumps({"schema": 1, "seen": {}, "unread": {"run:outside_run": "2026-10-01T00:00:00+00:00"}}),
                         encoding="utf-8")
    key = "chat:../../../../outside"
    assert session_state.valid_session_key(key)  # 열쇠 문법은 받는다 — 경로로 바꾸는 자리가 막아야 한다
    assert (folder / "../../../../outside.json").is_file()  # 대조: 거르지 않은 경로는 정말 뿌리 밖의 그 문서다
    session_state.mark_seen(key, root=root if explicit_root else None)
    persisted = session_state.load_seen(root)
    assert persisted["unread"] == {"run:outside_run": "2026-10-01T00:00:00+00:00"}
    assert list(persisted["seen"]) == [key]


def test_chat_document_reader_requires_the_session_grammar_and_the_session_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, _ = _outside_layout(tmp_path, monkeypatch)
    for explicit in (True, False):
        assert session_state._load_chat_doc("inside_chat", root, explicit_root=explicit)["id"] == "inside_chat"
        for sid in ("../../../../outside", "..\\..\\..\\..\\outside", "sub/../inside_chat", "C:outside", ".hidden", "", "missing"):
            assert session_state._load_chat_doc(sid, root, explicit_root=explicit) is None, (sid, explicit)


def test_run_index_handles_completion_and_periodic_revalidation(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    monkeypatch.setattr(storage, "runs_dir", lambda: runs)
    scans, snapshots = [], []
    scan, snapshot = session_state._run_files, session_state.snapshot

    def counted(directory):
        scans.append(directory)
        yield from scan(directory)

    def observe(*args, **kwargs):
        snapshots.append(1)
        return snapshot(*args, **kwargs)

    def finish(rid):
        folder = runs / "2026-12-12" / f"run_{rid}"
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps({"run_id": rid, "chat_session_id": "chat1", "status": "completed"}))
        return folder

    monkeypatch.setattr(session_state, "_run_files", counted)
    monkeypatch.setattr(session_state, "snapshot", observe)
    finish("early")
    snapshot(root=tmp_path)
    session_state.run_finished(finish("late"))
    path = session_state.seen_path(tmp_path)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"seen": {}, "unread": {"run:early": "a", "run:late": "b", "run:unrelated": "c"}}))
    session_state.mark_seen("chat:chat1", root=tmp_path)
    assert session_state.load_seen(tmp_path)["unread"] == {"run:unrelated": "c"}
    assert "run:late" in snapshot(root=tmp_path)["sessions"]
    assert scans == [runs] and snapshots == [1]
    finish("external")
    session_state._indexes[runs].next_scan = 0
    assert "run:external" in snapshot(root=tmp_path)["sessions"]
    assert scans == [runs, runs]


def test_failed_seen_read_never_replaces_existing_marks(tmp_path, monkeypatch):
    path = session_state.seen_path(tmp_path)
    path.parent.mkdir()
    previous = b'{"seen":{"chat:previous":"2026-12-12"},"unread":{}}'
    path.write_bytes(previous)
    original = Path.read_text

    def locked(self, *args, **kwargs):
        if self == path:
            raise PermissionError
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    with pytest.raises(session_state.SeenUnavailable):
        session_state.mark_seen("chat:new", root=tmp_path)
    assert path.read_bytes() == previous
