"""스킬 저장소 HTTP(`backend/skills_api.py`, D157) — 목록 · 상세 · 쓰기 · 가져오기 · 에이전트에 붙이기(로스터 저장) · 교차 출처."""
from __future__ import annotations

import json
import os
import re

import pytest

pytestmark = pytest.mark.human_api
from starlette.testclient import TestClient

from backend import composite, skill_store, storage
from backend.main import create_app

BODY = "# Skill: 단위 점검\n\n## 수행할 업무\n\n일.\n\n## 작업 절차\n\n1. 한다.\n\n## 검증 기준\n\n- 확인.\n"


def _text(name: str = "unit_check", *, description: str = "Check the units", tags: str = "physics, units") -> str:
    return skill_store.render({"name": name, "description": description, "when_to_use": "수치를 다룰 때",
                               "tools": "없음", "tags": tags}, BODY)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    reg = tmp_path / "registry"
    (reg / "skills").mkdir(parents=True)
    (reg / "roster").mkdir()
    (reg / "models.json").write_text(json.dumps([{"id": "claude-code", "interface": "cli", "command": "claude",
                                                  "agentic": True}]), encoding="utf-8")
    (tmp_path / "structures").mkdir()
    return tmp_path


@pytest.fixture
def client(root):
    return TestClient(create_app(), base_url="http://127.0.0.1:8000")


HUB = "/api/studio/skills"
CARD = {"id": "review_diff", "name": "Review a diff", "icon": "file-check",
        "description": "Find issues in a patch", "instructions": "# Review\n\n## Read first\n\n1. Check the diff."}


def test_studio_card_round_trip_visibility_conflicts_and_attached_delete(client, root):
    path = HUB + "/review_diff"
    created = client.post(HUB, json=CARD)
    assert created.status_code == 200, created.text
    first = created.json()
    assert {k: first[k] for k in CARD} == CARD
    assert first["visibility"] == "private" and not first["published"] and first["shareUrl"] is None
    assert first["provenance"]["createdBy"]["kind"] == "user" and first["provenance"]["createdAt"]
    assert first["editable"] and not first["draft"]
    assert client.get(path).json() == first
    assert client.post(HUB, json=CARD).status_code == 409
    assert skill_store.attachable("review_diff") == (True, ())
    assert client.get("/api/skills/review_diff").json()["title"] == CARD["name"]
    assert client.get(HUB + "?q=review+patch").json() == {"skills": [{k: v for k, v in first.items() if k != "instructions"}]}
    edit = {**CARD, "name": "Review patches", "baseVersion": first["version"]}
    del edit["id"]
    changed = client.put(path, json=edit).json()
    assert changed["name"] == edit["name"] and changed["provenance"]["createdAt"] == first["provenance"]["createdAt"]
    assert client.put(path, json=edit).status_code == 409
    assert client.post(path + "/publish", json={"baseVersion": first["version"]}).status_code == 409
    public = client.post(path + "/publish", json={"baseVersion": changed["version"]}).json()
    assert public["published"] and public["visibility"] == "published"
    assert client.get(public["shareUrl"]).json() == public
    assert skill_store.visibility_of(skill_store.load("review_diff")) == "public"
    private = client.post(path + "/unpublish", json={"baseVersion": public["version"]}).json()
    assert not private["published"] and private["shareUrl"] is None
    assert client.delete(path, params={"baseVersion": public["version"]}).status_code == 409
    agent = root / "registry/roster/scout.json"
    agent.write_text(json.dumps(_agent(["review_diff.md"])), encoding="utf-8")
    assert client.delete(path, params={"baseVersion": private["version"]}).status_code == 409
    agent.write_text(json.dumps(_agent()), encoding="utf-8")
    assert client.delete(path, params={"baseVersion": private["version"]}).json() == {"deleted": True, "id": "review_diff"}
    assert client.get(path).status_code == 404
    assert client.get("/api/skills/review_diff").status_code == 404
    assert not (root / "config/skill-origins/review_diff.json").exists()


def test_studio_preserves_structured_builder_skills_and_legacy_drafts(client, root):
    fields = skill_store.fields_of(skill_store.parse("unit_check", _text()))
    made = client.post("/api/skills", json={"fields": fields, "source": "builder", "icon": "ruler"}).json()
    original = client.get(HUB + "/unit_check").json()
    assert original["icon"] == "ruler"
    assert original["provenance"]["createdBy"]["source"] == "builder"
    assert not original["published"] and original["instructions"] == BODY.rstrip()
    assert original["version"] == made["version"]
    update = {"baseVersion": original["version"], "icon": "ruler", "name": "Unit check",
              "description": "Review units", "instructions": original["instructions"]}
    saved = client.put(HUB + "/unit_check", json=update).json()
    assert saved["provenance"]["createdBy"]["kind"] == "agent"
    assert saved["provenance"]["updatedBy"]["kind"] == "user"
    legacy = client.get("/api/skills/unit_check").json()
    assert legacy["form_ok"] and legacy["title"] == "Unit check"
    assert legacy["tags"] == ["physics", "units"] and legacy["parts"] == made["parts"]
    assert "builder" not in legacy["content"]
    file = root / "registry/skills/old.md"
    file.write_bytes(b"Unstructured older notes.")
    old = client.get(HUB + "/old").json()
    assert old["draft"] and old["instructions"] == "Unstructured older notes."
    assert old["provenance"]["updatedBy"]["kind"] == "unknown"
    assert file.read_bytes() == b"Unstructured older notes."
    file.write_bytes(b"---\nname: old\nvisibility: unknown\nvisibility: public\n---\nNo.")
    broken = client.get(HUB + "/old").json()
    assert not broken["published"] and not broken["editable"]
    assert client.post(HUB + "/old/publish", json={"baseVersion": broken["version"]}).status_code == 400


def test_studio_edit_does_not_change_implicit_legacy_visibility(client, root):
    file = root / "registry/skills/unit_check.md"
    file.write_bytes(_text().encode())
    path = HUB + "/unit_check"
    old = client.get(path).json()
    assert old["published"]
    updated = client.put(path, json={"baseVersion": old["version"], "name": "Unit check",
                                    "description": "Review units", "instructions": "Check units.  "}).json()
    assert updated["published"] and updated["instructions"] == "Check units.  "
    assert skill_store.load("unit_check").head["visibility"] == "public"


def test_studio_cli_uses_the_same_version_and_registry(client, root, capsys):
    from backend import cli

    source = root / "card.json"
    source.write_text(json.dumps(CARD), encoding="utf-8")
    assert cli.main(["skills", "save", str(source)]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved == client.get(HUB + "/review_diff").json()
    assert saved["provenance"]["createdBy"]["source"] == "cli"
    assert cli.main(["skills", "list", "--query", "review"]) == 0
    assert json.loads(capsys.readouterr().out)["skills"][0]["version"] == saved["version"]
    assert cli.main(["skills", "get", "review_diff"]) == 0
    assert json.loads(capsys.readouterr().out) == saved
    assert cli.main(["skills", "save", str(source)]) == 2


def test_studio_blocks_unsafe_or_forged_fields(client):
    for patch in ({"id": "../a"}, {"id": "con"}, {"icon": "<svg>"}, {"instructions": " "},
                  {"name": "Name\nvisibility: public"}, {"published": True}, {"provenance": {"kind": "agent"}},
                  {"description": "d" * 201}, {"instructions": "x" * skill_store.MAX_FILE_BYTES}):
        assert client.post(HUB, json={**CARD, **patch}).status_code in (400, 422)
    assert client.get(HUB).json() == {"skills": []}


def _agent(skills=None, **extra):
    doc = {"id": "scout", "name": "Scout", "runtime": "cli", "engine": {"model_id": "claude-code"}, "source": "user"}
    if skills is not None:
        doc["harness"] = {"skills": skills}
    return {**doc, **extra}


def _team(sid="skill_team", skills=None, **node_fields):
    node = {"id": "a", "model": {"id": "claude-code"}, "role_prompt": "검사하라.", **node_fields}
    if skills is not None:
        node["skills"] = skills
    return {"meta": {"id": sid, "name": "Skill team", "version": 1, "status": "draft"},
            "graph": {"nodes": [node], "edges": [], "final_output": "a"}, "policy": {"max_parallel": 1}}


@pytest.mark.parametrize("field", ["skills", "agent_skills"])
def test_shadowed_generated_teams_still_protect_their_skills(client, root, field):
    name, sid = "hidden_skill", "shadowed"
    skill_store.create(_text(name))
    folder = root / "structures" / "generated"
    folder.mkdir()
    hidden = _team(sid, **{field: [f"{name}.md"]})
    hidden["meta"]["name"] = "Hidden generated team"
    (folder / f"{sid}.json").write_text(json.dumps(hidden), encoding="utf-8", newline="\n")
    assert client.post("/api/structures", json=_team(sid, [])).status_code == 200
    # 화면에서는 저장본이 옛 generated 팀을 가려도 삭제 보호는 원본을 계속 센다.
    assert storage.get_structure(sid)["graph"]["nodes"][0]["skills"] == []
    used = client.get(f"/api/skills/{name}").json()["used_by"]
    assert used == {"agents": [], "teams": [{"id": sid, "name": "Hidden generated team"}]}
    assert client.delete(f"/api/skills/{name}").status_code == 409
    assert (root / "registry" / "skills" / f"{name}.md").is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows 파일 이름은 대소문자를 구별하지 않는다")
def test_windows_case_variants_in_saved_teams_protect_the_skill(client, root):
    skill_store.create(_text("probe"))
    # 이미 저장된 대소문자 변형은 실행 validator 가 허용하고 계속 실행한다.
    doc = _team(skills=["PROBE.MD"])
    assert client.post("/api/structures/validate", json=doc).json()["valid"] is True
    (root / "structures" / "skill_team.json").write_text(json.dumps(doc), encoding="utf-8", newline="\n")
    assert client.post("/api/structures", json=doc).status_code == 200
    assert client.get("/api/skills/probe").json()["used_by"]["teams"]
    assert client.delete("/api/skills/probe").status_code == 409
    assert (root / "registry" / "skills" / "probe.md").is_file()


def test_saved_agent_skills_protect_the_runtime_override(client, root):
    skill_store.create(_text("old"))
    skill_store.create(_text("collision"))
    assert client.post("/api/registry/roster", json=_agent(["collision.md"])).status_code == 200
    doc = _team(agent_ref="scout", agent_skills=["old.md"])
    saved = client.post("/api/structures", json=doc)
    assert saved.status_code == 200, saved.json()
    flat = composite.resolve_agents(saved.json())
    assert flat["graph"]["nodes"][0]["agent_skills"] == ["old.md"]
    assert client.get("/api/skills/old").json()["used_by"]["teams"]
    assert client.delete("/api/skills/old").status_code == 409
    assert (root / "registry" / "skills" / "old.md").is_file()


def test_team_saves_reject_new_drafts_but_allow_existing_drafts_and_detach(client, root):
    skill_store.create("---\nname: rough\n---\n# Skill: 거친 편\n")
    doc = _team(skills=["rough.md"])
    with pytest.raises(ValueError, match="rough.md is a draft"):
        storage.save_structure(doc)
    rejected = client.post("/api/structures", json=doc)
    assert rejected.status_code == 400 and "rough.md is a draft" in rejected.json()["detail"]
    assert not (root / "structures" / "skill_team.json").exists()
    # 옛 generated 팀 또는 저장본의 부착은 다른 편집을 막지 않는다.
    for folder in (root / "structures" / "generated", root / "structures"):
        folder.mkdir(exist_ok=True)
        (folder / "skill_team.json").write_text(json.dumps(doc), encoding="utf-8", newline="\n")
        changed = {**doc, "meta": {**doc["meta"], "name": "Edited team"}}
        kept = client.post("/api/structures", json=changed)
        assert kept.status_code == 200, kept.json()
        detached = client.post("/api/structures", json=_team(skills=[]))
        assert detached.status_code == 200, detached.json()
        assert client.post("/api/structures", json=doc).status_code == 400
    skill_store.create(_text("ready"))
    assert client.post("/api/structures", json=_team(skills=["ready.md"])).status_code == 200


def test_a_draft_on_a_new_node_is_a_new_attachment(client, root):
    skill_store.create(_text("ready"))
    doc = _team(skills=["ready.md"])
    assert client.post("/api/structures", json=doc).status_code == 200
    skill_store.update("ready", "---\nname: ready\n---\n# Skill: 거친 편\n")
    doc["graph"]["nodes"].append({**doc["graph"]["nodes"][0], "id": "b"})
    rejected = client.post("/api/structures", json=doc)
    assert rejected.status_code == 400 and "ready.md is a draft" in rejected.json()["detail"]


def test_a_skill_round_trips_through_the_routes(client, root):
    made = client.post("/api/skills", json={"content": _text()})
    assert made.status_code == 200, made.json()
    assert made.json()["name"] == "unit_check" and made.json()["draft"] is False
    assert made.json()["used_by"] == {"agents": [], "teams": []}      # 출하 팀(패턴)이 없어 그 칸도 없다
    raw = (root / "registry" / "skills" / "unit_check.md").read_bytes()
    assert b"\r" not in raw

    listed = client.get("/api/skills").json()
    assert [s["name"] for s in listed["skills"]] == ["unit_check"] and listed["tags"] == ["physics", "units"]
    assert [s["name"] for s in client.get("/api/skills", params={"q": "units check"}).json()["skills"]] == ["unit_check"]
    assert client.get("/api/skills", params={"tag": "cad"}).json()["skills"] == []

    one = client.get("/api/skills/unit_check").json()
    assert one["content"] == raw.decode("utf-8") and one["parts"]["task"] == "일."

    changed = client.put("/api/skills/unit_check", json={"content": _text(description="Check every unit")})
    assert changed.status_code == 200 and changed.json()["description"] == "Check every unit"

    gone = client.delete("/api/skills/unit_check.md")
    assert gone.status_code == 200 and gone.json() == {"deleted": True, "name": "unit_check"}
    assert client.get("/api/skills/unit_check").status_code == 404


def test_a_save_carrying_the_version_it_opened_is_refused_once_the_skill_changed(client, root):
    assert client.post("/api/skills", json={"content": _text()}).status_code == 200
    opened = client.get("/api/skills/unit_check").json()["version"]
    assert re.fullmatch(r"[0-9a-f]{64}", opened)
    first = client.put("/api/skills/unit_check", json={"content": _text(description="First"), "base_version": opened})
    assert first.status_code == 200, first.text
    assert first.json()["version"] != opened and first.json()["version"] == client.get("/api/skills/unit_check").json()["version"]

    raw = (root / "registry" / "skills" / "unit_check.md").read_bytes()
    stale = client.put("/api/skills/unit_check", json={"content": _text(description="Second"), "base_version": opened})
    assert stale.status_code == 409
    assert stale.json()["detail"] == "This skill changed since you opened it. Reload it and try again."
    assert (root / "registry" / "skills" / "unit_check.md").read_bytes() == raw

    omitted = client.put("/api/skills/unit_check", json={"content": _text(description="Third")})
    assert omitted.status_code == 200 and omitted.json()["description"] == "Third"


def test_bad_writes_are_refused_with_a_reason(client, root):
    assert client.post("/api/skills", json={"content": _text()}).status_code == 200
    again = client.post("/api/skills", json={"content": _text()})
    assert again.status_code == 409 and "already exists" in again.json()["detail"]
    no_head = client.post("/api/skills", json={"content": BODY})
    assert no_head.status_code == 400 and "header" in no_head.json()["detail"]
    renamed = client.put("/api/skills/unit_check", json={"content": _text("other")})
    assert renamed.status_code == 400 and "cannot be renamed" in renamed.json()["detail"]
    assert client.put("/api/skills/missing", json={"content": _text("missing")}).status_code == 404
    assert client.delete("/api/skills/missing").status_code == 404
    assert client.get("/api/skills/..%5Cregistry%5Cmodels").status_code == 404
    neither = client.post("/api/skills", json={})
    assert neither.status_code == 400 and "one of the two" in neither.json()["detail"]
    both = client.post("/api/skills", json={"content": _text("both"), "fields": {"name": "both"}})
    assert both.status_code == 400
    assert client.post("/api/skills", json={"fields": {"name": "x", "colour": "red"}}).status_code == 422
    assert sorted(p.name for p in (root / "registry" / "skills").iterdir()) == ["unit_check.md"]


def test_the_form_writes_the_file_and_keeps_header_keys_it_does_not_show(client, root):
    fields = {"name": "unit_check", "description": "Check the units", "when_to_use": "수치를 다룰 때", "tools": "없음",
              "tags": "physics, units", "title": "단위 점검", "task": "일.", "procedure": "1. 한다.", "checks": "- 확인."}
    made = client.post("/api/skills", json={"fields": fields})
    assert made.status_code == 200, made.json()
    p = root / "registry" / "skills" / "unit_check.md"
    assert p.read_text(encoding="utf-8") == _text()
    assert made.json()["fields"] == {**fields, "visibility": "public"} and made.json()["form_ok"] is True and made.json()["draft"] is False

    p.write_text(_text().replace("tags: physics, units\n", "tags: physics, units\nlicense: MIT\n"), encoding="utf-8")
    changed = client.put("/api/skills/unit_check", json={"fields": {**fields, "description": "Check every unit"}})
    assert changed.status_code == 200, changed.json()
    assert "license: MIT" in p.read_text(encoding="utf-8") and changed.json()["description"] == "Check every unit"
    renamed = client.put("/api/skills/unit_check", json={"fields": {**fields, "name": "other"}})
    assert renamed.status_code == 400 and "cannot be renamed" in renamed.json()["detail"]
    assert client.put("/api/skills/missing", json={"fields": fields}).status_code == 404


def test_an_agent_attaches_only_finished_skills_and_keeps_what_it_has(client, root):
    client.post("/api/skills", json={"content": _text()})
    (root / "registry" / "skills" / "rough.md").write_text("# Skill: 거친 편\n\n본문\n", encoding="utf-8", newline="\n")

    saved = client.post("/api/registry/roster", json=_agent(["unit_check.md"]))
    assert saved.status_code == 200, saved.json()
    assert client.get("/api/skills/unit_check").json()["used_by"]["agents"] == [{"id": "scout", "name": "Scout"}]

    in_use = client.delete("/api/skills/unit_check")
    assert in_use.status_code == 409
    assert in_use.json()["detail"] == "unit_check is attached to agents: Scout — detach it there first"

    draft = client.post("/api/registry/roster", json=_agent(["unit_check.md", "rough.md"]))
    assert draft.status_code == 400 and "rough.md is a draft" in draft.json()["detail"]
    missing = client.post("/api/registry/roster", json=_agent(["nope.md"]))
    assert missing.status_code == 400 and "not in the skill library" in missing.json()["detail"]
    for bad in (["a.md", "b.md", "c.md", "d.md"], ["unit_check.md", "unit_check.md"], ["../x.md"], ["unit_check"]):
        assert client.post("/api/registry/roster", json=_agent(bad)).status_code == 400, bad

    # 붙인 뒤 초안이 된 편은 그대로 남고, 그 에이전트의 다른 저장(프로브 · 기본 모델)을 막지 않는다(K1a-D6)
    client.put("/api/skills/unit_check", json={"content": _text().split("## 검증 기준")[0]})
    assert client.get("/api/skills/unit_check").json()["draft"] is True
    kept = client.post("/api/registry/roster", json=_agent(["unit_check.md"], description="renamed"))
    assert kept.status_code == 200, kept.json()

    detached = client.post("/api/registry/roster", json=_agent([]))
    assert detached.status_code == 200
    assert client.delete("/api/skills/unit_check").status_code == 200


def test_import_previews_asks_for_a_confirmation_and_writes(client, root):
    files = [{"path": "pdf-tools/SKILL.md",
              "content": "---\nname: pdf-tools\ndescription: Work with PDFs\n---\n# PDF\n\nSee C:\\Users\\me\\x.pdf\n"},
             {"path": "pdf-tools/run.py"}]
    preview = client.post("/api/skills/import", json={"files": files, "dry_run": True}).json()
    assert preview["items"][0]["status"] == "new" and preview["needs_confirm"] is True
    assert (preview["items"][0]["name"], preview["items"][0]["title"]) == ("pdf_tools", "PDF")      # 창은 제목으로 적는다 - 이름은 id 다(D769)
    held = client.post("/api/skills/import", json={"files": files}).json()
    assert held["imported"] == [] and not (root / "registry" / "skills" / "pdf_tools.md").exists()
    done = client.post("/api/skills/import", json={"files": files, "confirm": True}).json()
    assert done["imported"] == ["pdf_tools"] and done["items"][0]["supporting"] == ["pdf-tools/run.py"]
    assert client.get("/api/skills/pdf_tools").json()["title"] == done["items"][0]["title"] == "PDF"
    assert client.post("/api/skills/import", json={"files": []}).status_code == 400
    assert client.post("/api/skills/import", json={"files": [{"content": "x"}]}).status_code == 422


def test_preview_judges_without_writing_and_converts_between_the_two_editors(client, root):
    rough = client.post("/api/skills/preview", json={"fields": {"name": "unit_check", "title": "단위 점검"}})
    assert rough.status_code == 200, rough.json()
    assert rough.json()["draft"] is True and "empty:description" in rough.json()["reasons"]
    assert rough.json()["content"].startswith("---\nname: unit_check\n")
    back = client.post("/api/skills/preview", json={"content": _text()}).json()
    assert back["draft"] is False and back["form_ok"] is True and back["fields"]["task"] == "일."
    old = client.post("/api/skills/preview", json={"content": BODY.replace("# Skill: 단위 점검", "# 옛 제목")}).json()
    assert old["form_ok"] is False and "no_head" in old["reasons"]
    assert client.post("/api/skills/preview", json={"content": "  \n"}).status_code == 400
    assert list((root / "registry" / "skills").iterdir()) == []

    licensed = _text().replace("tags: physics, units\n", "tags: physics, units\nlicense: MIT\n")
    as_new = client.post("/api/skills/preview", json={"content": licensed}).json()
    assert as_new["form_ok"] is False                        # 새 편을 칸으로 저장하면 license 를 잃는다
    (root / "registry" / "skills" / "unit_check.md").write_text(licensed, encoding="utf-8")
    as_edit = client.post("/api/skills/preview", json={"content": licensed, "base": "unit_check"}).json()
    assert as_edit["form_ok"] is True                        # 고치기는 지금 머리의 칸을 남긴다
    composed = client.post("/api/skills/preview", json={"fields": as_edit["fields"], "base": "unit_check"}).json()
    assert composed["content"] == licensed
    assert client.post("/api/skills/preview", json={"content": licensed, "base": "missing"}).status_code == 404


@pytest.mark.parametrize(("method", "path", "body"), [
    ("post", "/api/skills", {"content": _text("evil")}),
    ("post", "/api/skills/preview", {"content": _text("evil")}),
    ("put", "/api/skills/unit_check", {"content": _text(description="Changed by a page")}),
    ("delete", "/api/skills/unit_check", None),
    ("post", "/api/skills/import", {"files": [{"path": "evil.md", "content": _text("evil")}], "confirm": True}),
])
def test_writes_from_a_foreign_origin_are_refused(client, root, method, path, body):
    client.post("/api/skills", json={"content": _text()})
    before = sorted((p.name, p.read_bytes()) for p in (root / "registry" / "skills").iterdir())
    kwargs = {"headers": {"Origin": "https://evil.example"}}
    if body is not None:
        kwargs["json"] = body
    r = getattr(client, method)(path, **kwargs)
    assert r.status_code == 403
    assert sorted((p.name, p.read_bytes()) for p in (root / "registry" / "skills").iterdir()) == before
