"""파일 하나가 목록 API 전체를 죽이지 않는다(감사 S-12, 파일 모드).

감사 때 실측: cp949 로 저장된 run.json 한 개로 `/api/runs`·`/api/structures`·`/api/runs/summary` 가 전부 500 이었다 —
목록 코드가 `JSONDecodeError`·`OSError` 만 잡았고 `UnicodeDecodeError`(ValueError 의 형제)와 객체가 아닌 JSON 의
AttributeError 는 빠져나갔다. 구조 파일은 더 넓다 — `get_structure` 가 모든 run 의 검증에서 이 목록을 지난다.
"""
from __future__ import annotations

import argparse
import json
import shutil

import pytest
from starlette.testclient import TestClient

from backend import eval_store, roster, sessions, skill_store, storage
from backend.main import create_app

from _paths import REPO_ROOT
from _teams import solo
from _optional import has, needs_seed_roster


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    # 읽을 수 있는 저장 팀 하나 — 깨진 파일들 옆에서 살아남아야 한다(출하 팀이 없어 목록의 정상 표본은 이것뿐이다)
    (tmp_path / "structures" / "good.json").write_text(json.dumps(solo(sid="good")), encoding="utf-8")
    day = tmp_path / "runs" / "2026-09-25"
    good = day / "run_000000000001"
    good.mkdir(parents=True)
    # 지운 출하 팀(solo 프리셋)을 가리키는 옛 run — 구조가 없어도 run 은 그대로 읽힌다(불변식 5)
    (good / "run.json").write_text(json.dumps({
        "run_id": "000000000001", "timestamp": "2026-09-25T10:00:00", "status": "completed",
        "structure": {"meta": {"id": "solo", "name": "Solo"}}, "totals": {"calls": 1}}), encoding="utf-8")
    for rid, raw in (("000000000002", '{"query": "한글"}'.encode("cp949")),     # UTF-8 아님
                     ("000000000003", b"[]"),                                     # 객체가 아님
                     ("000000000004", b'{"structure": "x", "totals": 3}')):       # 칸 모양이 어긋남
        (day / f"run_{rid}").mkdir()
        (day / f"run_{rid}" / "run.json").write_bytes(raw)
    # 구조 쪽 — 객체 아님 · meta null · UTF-8 아님
    (tmp_path / "structures" / "a.json").write_bytes(b"[]")
    (tmp_path / "structures" / "b.json").write_bytes(b'{"meta": null}')
    (tmp_path / "structures" / "c.json").write_bytes('{"meta": {"id": "한"}}'.encode("cp949"))
    # 로스터 쪽 — UTF-8 아님
    (tmp_path / "registry" / "roster" / "zz.json").write_bytes('{"id": "zz", "name": "한"}'.encode("cp949"))
    return tmp_path


def test_run_listings_skip_the_bad_files(root):
    c = TestClient(create_app())
    r = c.get("/api/runs")
    assert r.status_code == 200
    # 읽을 수 있는 둘(정상 · 칸 모양만 어긋난 것)이 남고 UTF-8 아님·객체 아님은 빠진다
    assert r.json()["total"] == 2
    assert "000000000001" in [row["run_id"] for row in r.json()["runs"]]
    assert c.get("/api/runs/summary").status_code == 200
    s = c.get("/api/structures")
    assert s.status_code == 200 and [x["meta"]["id"] for x in s.json()] == ["good"]
    old = c.get("/api/runs/000000000001")
    assert old.status_code == 200 and old.json()["structure"]["meta"]["id"] == "solo"


def test_structure_lookup_survives_bad_saved_files(root):
    assert storage.get_structure("good") is not None
    assert storage.get_structure("a") is None


@needs_seed_roster
def test_roster_listing_skips_a_non_utf8_manifest(root):
    ids = {d["id"] for d in roster.list_agents()}
    assert "zz" not in ids and "claude" in ids
    assert TestClient(create_app()).get("/api/registry/roster").status_code == 200


# ── 단건 읽기(2차 감사 V2-S-7) — 깨진 파일은 500 이 아니라 "없음" ────────────────
@pytest.mark.parametrize("rid", ["000000000002", "000000000003"])        # cp949 · 배열
def test_single_run_reads_answer_404_for_unreadable_run_json(root, rid):
    c = TestClient(create_app(), raise_server_exceptions=False)
    assert c.get(f"/api/runs/{rid}").status_code == 404                  # 예전: cp949 500, 배열은 [..] 를 그대로 냈다
    assert c.post(f"/api/runs/{rid}/rating", json={"rating": 3}).status_code == 404   # 예전 500
    assert c.post(f"/api/runs/{rid}/resume").status_code == 404          # 예전 500
    assert storage.get_run(rid) is None
    # 고쳐 쓰지 않는다(불변식 5) — 파일은 그대로다
    assert (root / "runs" / "2026-09-25" / f"run_{rid}" / "run.json").read_bytes() in (
        '{"query": "한글"}'.encode("cp949"), b"[]")


def test_a_session_with_mistyped_fields_is_served_sanitized(root):
    """`"history": 5`·`"messages": "x"` 인 세션 — 예전엔 sanitize_doc 의 TypeError 로 GET·병합 저장이 500 이었다. 병합 저장은 저장소 함수다
    (통째 저장 라우트는 D651 3단계에 걷혔다)."""
    sd = root / "runs" / "chat" / "sessions"
    sd.mkdir(parents=True)
    sid = "20260925-000000-bbbb"
    (sd / f"{sid}.json").write_text(json.dumps({"id": sid, "messages": "notalist", "history": 5, "title": ["x"]}),
                                    encoding="utf-8")
    (sd / "20260925-000000-aaaa.json").write_bytes('{"id": "20260925-000000-aaaa", "title": "한"}'.encode("cp949"))
    c = TestClient(create_app(), raise_server_exceptions=False)
    r = c.get(f"/api/chat/sessions/{sid}")
    assert r.status_code == 200 and r.json()["history"] == [] and r.json()["messages"] == []
    saved = sessions.save_doc({"id": sid, "title": "t", "history": [["q", "a"]]})
    assert saved["history"] == [["q", "a"]] and c.get(f"/api/chat/sessions/{sid}").json()["title"] == "t"
    assert c.get("/api/chat/sessions/20260925-000000-aaaa").status_code == 404


# ── 그래프만 깨진 저장 팀 — 저장 팀을 모두 훑는 API 와 그 파일을 고쳐 저장하기가 그 한 편으로 죽지 않는다 ─────────
SKILL_BODY = "# Skill: 단위 점검\n\n## 수행할 업무\n\n일.\n\n## 작업 절차\n\n1. 한다.\n\n## 검증 기준\n\n- 확인.\n"
EVAL = {"schema_version": 1, "id": "answer_check", "display_name": "Answer check", "description": "Check answers", "kind": "rubric",
        "criteria": [{"id": "facts", "description": "Facts are correct"}], "applies_to": "node_output", "version": 0}


@pytest.fixture
def library(tmp_path, monkeypatch):
    """스킬 하나 · 평가 하나가 있는 설치 — 저장 팀을 모두 훑는 API(팀 목록 · 스킬 상세와 지우기 · 평가 지우기)를 부른다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    skill_store.create(skill_store.render({"name": "unit_check", "description": "Check the units", "when_to_use": "수치를 다룰 때",
                                           "tools": "없음"}, SKILL_BODY))
    eval_store.save(dict(EVAL), create=True)
    return tmp_path


def _hand_edited(root, graph) -> None:
    (root / "structures" / "odd.json").write_text(json.dumps({"meta": {"id": "odd", "name": "Odd"}, "graph": graph}), encoding="utf-8")


@pytest.mark.human_api
@pytest.mark.parametrize("graph", [[{"id": "a", "skills": ["unit_check.md"], "evals": ["answer_check"]}], {"nodes": 1}, "graph",
                                   {"nodes": {}, "edges": []}, {}, {"nodes": None, "edges": []}])
def test_a_saved_team_whose_graph_is_not_an_object_breaks_no_scan(library, graph):
    """meta 는 멀쩡하고 그래프나 그 노드 칸이 객체 · 목록이 아닌 손편집 파일 — 목록은 그 팀을 미리보기 없이 보이고, 단건 읽기는 화면이 그
    그래프를 그리다 죽지 않게 까닭과 함께 거절하며, 스킬 · 평가의 참조 훑기는 읽을 노드가 없는 그 편을 세지 않고, 그 파일 위에 고쳐 저장할 수
    있다. 앞의 셋은 예전에 모두 500 이었다(`AttributeError` · `TypeError`). 빈 객체 `{}` 도 목록이 아니다 — 화면의 `nodes || []` 는 그것을 그대로
    쓴다. 노드 칸이 없거나 null 이어도 읽히지 않는다 — 상세 화면의 `saved.graph.nodes.length` 와 캔버스의 `buildLayout` 은 기본값 없이 읽는다."""
    _hand_edited(library, graph)
    c = TestClient(create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    listed = c.get("/api/structures")
    assert listed.status_code == 200, listed.text
    row = next(r for r in listed.json() if r["meta"]["id"] == "odd")
    assert row["graph"] is None
    assert c.get("/api/structures/odd").status_code == 422
    assert c.get("/api/skills/unit_check").json()["used_by"] == {"agents": [], "teams": []}
    assert c.delete("/api/skills/unit_check").status_code == 200
    assert c.delete("/api/evals/answer_check?base_version=1").status_code == 200
    fixed = solo(sid="odd")
    saved = c.post("/api/structures", json={**fixed, "base_version": row["base_version"]})
    assert saved.status_code == 200, saved.text
    assert storage.get_structure("odd")["graph"] == fixed["graph"]


@pytest.mark.human_api
@pytest.mark.parametrize("graph", [{"edges": [None]}, {"edges": ["a->b"]}, {"nodes": [None]}, {"parallel_groups": [None]},
                                   {"parallel_groups": [{"id": "pair"}]}])
def test_a_hand_edited_team_whose_graph_items_are_not_objects_has_no_preview(library, graph):
    """노드 · 엣지 · 병렬 그룹 목록의 원소가 객체가 아니거나 병렬 그룹에 노드 목록이 없는 손편집 파일 — 카드(`teamMembers`)와 Studio 는 원소의
    칸을 바로 읽다 넘어지므로 목록은 그 팀을 미리보기 없이 내고 단건 읽기는 까닭과 함께 거절한다. 예전에는 `edges: [null]` 을 미리보기로 그대로 냈다."""
    odd = solo(sid="odd")
    odd["graph"].update(graph)
    (library / "structures" / "odd.json").write_text(json.dumps(odd), encoding="utf-8")
    c = TestClient(create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    row = next(r for r in c.get("/api/structures").json() if r["meta"]["id"] == "odd")
    assert row["graph"] is None
    assert c.get("/api/structures/odd").status_code == 422


@pytest.mark.human_api
@pytest.mark.parametrize("meta", [{"name": None}, {"name": 5}, {"name": ["Odd"]}, {"group": ["Team"]}, {"status": None},
                                  {"task_tags": [1]}, {"stats": {"runs": None}}])
def test_a_hand_edited_team_meta_breaks_no_listing(library, monkeypatch, meta):
    """meta 칸이 스키마의 꼴이 아닌 손편집 파일 — 목록은 그 칸을 없는 칸으로 읽고(이름이 없으면 id 를 이름으로) 다른 팀과 함께 낸다. 예전에는
    이름 정렬 · 그룹 거름이 던져 `GET /api/structures` 와 Del 의 `list_teams` 가 죽었고, `nabla list` 는 상태 · 태그 · 전적 칸에서도 죽었다."""
    from backend import cli

    (library / "structures" / "good.json").write_text(json.dumps(solo(sid="good")), encoding="utf-8")
    odd = solo(sid="odd")
    odd["meta"].update(meta)
    (library / "structures" / "odd.json").write_text(json.dumps(odd), encoding="utf-8")
    c = TestClient(create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    listed = c.get("/api/structures")
    assert listed.status_code == 200, listed.text
    rows = {row["meta"]["id"]: row["meta"] for row in listed.json()}
    assert rows["odd"]["name"] == ("odd" if "name" in meta else "Solo") and rows["good"]["name"] == "Solo"
    assert [key for key, value in meta.items() if key in rows["odd"] and rows["odd"][key] == value] == []
    if has("backend.platform_tools"):              # Del 의 list_teams - 공개판에는 Del 이 없다(D663)
        from backend import platform_tools

        assert {row["id"] for row in platform_tools._team_rows()} == {"good", "odd"}
    monkeypatch.setattr(cli, "_rich_console", lambda: None)                       # 표 없이 줄로 찍는 길
    assert cli._cmd_list(argparse.Namespace()) == 0


@pytest.mark.human_api
def test_the_team_list_keeps_valid_details_and_hides_internal_teams(library):
    """손편집 칸을 거르는 목록도 스키마의 꼴인 meta 는 파일 그대로 낸다(전적만 덧붙인다). 내부 그룹의 팀은 지금처럼 목록에 없다."""
    full = solo(sid="full")
    full["meta"].update(group="Ops", status="verified", version=3, parent_id=None, description="Runs the checks",
                        task_tags=["ops", "nightly"], created_at="2026-10-30T09:00:00")
    hidden = solo(sid="hidden")
    hidden["meta"]["group"] = "Internal"
    for doc in (full, hidden):
        (library / "structures" / f"{doc['meta']['id']}.json").write_text(json.dumps(doc), encoding="utf-8")
    c = TestClient(create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    rows = {row["meta"]["id"]: row["meta"] for row in c.get("/api/structures").json()}
    assert "hidden" not in rows
    assert {key: value for key, value in rows["full"].items() if key != "stats"} == full["meta"]


@pytest.mark.human_api
def test_a_hand_edited_team_whose_nodes_are_broken_can_be_saved_over(library):
    """노드에 id 가 없거나 타입이 어긋난 손편집 파일 — 고쳐 저장하기의 새 노드 스킬 검사는 읽히는 노드만 견주므로 예전처럼 `KeyError` 로 죽지 않는다."""
    _hand_edited(library, {"nodes": [{"agent_ref": "claude"}, {"id": []}, 5]})
    c = TestClient(create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    saved = c.post("/api/structures", json=solo(sid="odd"))
    assert saved.status_code == 200, saved.text


@pytest.mark.human_api
def test_saving_over_a_hand_edited_team_keeps_the_draft_skills_it_already_has(library):
    """스키마는 어긋나도(`policy` 없음) 노드가 읽히는 저장본 — 그 노드에 이미 붙은 초안 스킬은 다시 저장할 때도 새것으로 재지 않는다(그대로 둔다)."""
    (library / "registry" / "skills" / "half_done.md").write_text(skill_store.render(
        {"name": "half_done", "description": "Half done", "when_to_use": "필요할 때", "tools": "없음"}, "# Skill: Half\n\n## 수행할 업무\n\n일.\n"),
        encoding="utf-8")
    kept = solo(sid="odd")
    kept["graph"]["nodes"][0]["skills"] = ["half_done.md"]
    (library / "structures" / "odd.json").write_text(json.dumps({key: value for key, value in kept.items() if key != "policy"}), encoding="utf-8")
    c = TestClient(create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    saved = c.post("/api/structures", json=kept)
    assert saved.status_code == 200, saved.text


@pytest.mark.human_api
@pytest.mark.parametrize("broken", [{"edges": 1}, {"edges": {}}, {"parallel_groups": {}}, {"final_outputs": {}}])
def test_readable_nodes_of_a_hand_edited_team_still_protect_what_they_attach(library, broken):
    """노드 목록은 읽히고 다른 목록 칸(엣지 · 병렬 그룹 · 최종 후보)만 깨진 손편집 파일 — 참조 훑기는 읽히는 노드의 스킬 · 평가를 세어 지우기를
    막는다(지우기 보호는 넉넉하게). 목록은 카드 · 캔버스 · Del · CLI 가 목록으로 읽는 칸이 어긋난 그래프를 미리보기로 내지 않고 단건 읽기는
    거절한다(빈 객체도 목록이 아니다 — 캔버스는 `parallel_groups || []` 로 읽은 그것에 `forEach` 를 부르다 넘어진다)."""
    _hand_edited(library, {"nodes": [{"id": "a", "skills": ["unit_check.md"], "evals": ["answer_check"]}], **broken})
    c = TestClient(create_app(), base_url="http://127.0.0.1:8000", raise_server_exceptions=False)
    row = next(r for r in c.get("/api/structures").json() if r["meta"]["id"] == "odd")
    assert row["graph"] is None
    assert c.get("/api/structures/odd").status_code == 422
    assert c.get("/api/skills/unit_check").json()["used_by"]["teams"] == [{"id": "odd", "name": "Odd"}]
    assert c.delete("/api/skills/unit_check").status_code == 409
    assert c.delete("/api/evals/answer_check?base_version=1").status_code == 409


def test_every_list_field_of_the_graph_schema_must_hold_a_list():
    """그래프 스키마의 목록 칸마다 — 빈 객체처럼 목록이 아닌 값이 들면 읽히는 그래프가 아니다(화면의 `x || []` 는 JS 에서 참인 `{}` 를 그대로 쓴다).
    스키마가 요구하는 목록 칸(`nodes`)은 없거나 null 이어도 읽히지 않는다 — 상세 화면 · 캔버스는 그 칸을 기본값 없이 읽는다. 나머지는 없거나 null
    이면 화면의 `x || []` 가 빈 목록으로 읽는다. 스키마에 목록 칸이 늘면 graph_readable 도 그 칸을 재야 이 시험이 지난다."""
    graph = json.loads((REPO_ROOT / "backend" / "schema" / "structure.schema.json").read_text(encoding="utf-8"))["$defs"]["graph"]
    lists = [key for key, spec in graph["properties"].items() if spec.get("type") == "array"]
    required = set(graph["required"])
    assert {"nodes", "edges"} <= set(lists) and "nodes" in required   # 스키마를 잘못 읽으면 아래 반복이 아무것도 재지 않는다
    for key in lists:
        rest = {other: [] for other in required & set(lists) if other != key}   # 잰 칸 말고는 읽히는 그래프
        assert storage.graph_readable({**rest, key: []}), key
        assert not storage.graph_readable({**rest, key: {}}), key
        assert storage.graph_readable({**rest, key: None}) is (key not in required), key
        assert storage.graph_readable(rest) is (key not in required), key
