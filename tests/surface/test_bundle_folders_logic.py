"""Repository 의 번들 폴더 판정(`frontend/src/lib/bundleFolders.js`, D611) — node 로 불러 잰다.

번들은 사본을 담는 꾸러미다(D179) - 라이브러리 파일을 폴더에 놓으면 사본이 더해지고, 폴더 사이에서는 옮긴다. 판정이 거절하는 것(같은 경로 · 읽지 못한 번들 ·
마지막 구성원)과 저장 본문의 꼴(매니페스트 경로 · 본문 지도 · 기준 판)이 서버 계약(`repository_bundle_store.validate` · `save`)과 맞는지 본다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = (REPO_ROOT / "frontend" / "src" / "lib" / "bundleFolders.js").as_uri()
RUNNER = """
import { readFileSync } from 'node:fs'
const [lib, data] = process.argv.slice(2)
const m = await import(lib)
const calls = JSON.parse(readFileSync(data, 'utf-8'))
const out = calls.map(([fn, args]) => {
  try { return { ok: m[fn](...args) } } catch (e) { return { error: String(e.message) } }
})
process.stdout.write(JSON.stringify(out))
"""


def js(tmp_path, *calls):
    node = shutil.which("node")
    if node is None:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail("node is required here")
        pytest.skip("node is not installed")
    runner = tmp_path / "bundle-folders.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([list(c) for c in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), LIB, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def row(bid, skills=(), evals=(), *, name=None, readable=True, tags=(), description=""):
    return {"id": bid, "display_name": name or bid, "readable": readable, "base_version": 3,
            "manifest": {"skills": [f"./skills/{s}.md" for s in skills], "evals": [f"./evals/{e}.json" for e in evals],
                         "tags": list(tags), "description": description}}


def detail(bid, skills=(), evals=(), revision=3):
    members = {f"skills/{s}.md": f"# {s}\n" for s in skills} | {f"evals/{e}.json": json.dumps({"id": e}) for e in evals}
    return {"id": bid, "display_name": bid.title(), "base_version": revision,
            "manifest": {"schema_version": 1, "name": bid, "version": "1.0.0", "revision": revision, "description": "",
                         "skills": [f"./skills/{s}.md" for s in skills], "evals": [f"./evals/{e}.json" for e in evals],
                         "mcpServers": {}, "config": {}, "tags": [], "visibility": "public"},
            "members": members}


def test_member_ids_follow_the_bundle_member_rule(tmp_path):
    out = js(tmp_path, ("memberStem", ["code-review"]), ("memberStem", ["Hello World!"]), ("memberStem", ["--"]), ("memberStem", ["a" * 70]))
    assert [o["ok"] for o in out] == ["code_review", "hello_world", "", "a" * 64]


def test_folders_are_every_readable_bundle_in_name_order_with_this_kinds_members(tmp_path):
    rows = [row("zeta", skills=["b", "a"]), row("alpha", evals=["only_eval"], name="Alpha tools"), row("broken", readable=False)]
    [out] = js(tmp_path, ("bundleFolders", [rows, "skills"]))
    folders = out["ok"]
    assert [f["id"] for f in folders] == ["alpha", "broken", "zeta"]
    alpha, broken, zeta = folders
    assert alpha["name"] == "Alpha tools" and alpha["members"] == [] and alpha["total"] == 1      # 다른 종류만 든 번들은 빈 폴더로 선다
    assert broken["readable"] is False and broken["members"] == [] and broken["total"] == 0
    assert [m["stem"] for m in zeta["members"]] == ["b", "a"]                                        # 매니페스트 차례 그대로
    assert zeta["members"][0]["path"] == "skills/b.md"


def test_filters_keep_whole_folders_by_name_and_matching_members_otherwise(tmp_path):
    rows = [row("writing", skills=["tone", "grammar"], tags=["docs"]), row("review", skills=["facts", "tone_check"])]
    folders = js(tmp_path, ("bundleFolders", [rows, "skills"]))[0]["ok"]
    by_name, by_member, by_tag, none, plain = js(tmp_path, ("filterFolders", [folders, "writ", ""]), ("filterFolders", [folders, "tone", ""]),
                                                 ("filterFolders", [folders, "", "docs"]), ("filterFolders", [folders, "zzz", ""]),
                                                 ("filterFolders", [folders, "", ""]))
    assert [(f["id"], len(f["members"]), f["matched"]) for f in by_name["ok"]] == [("writing", 2, True)]
    assert {f["id"]: [m["stem"] for m in f["members"]] for f in by_member["ok"]} == {"review": ["tone_check"], "writing": ["tone"]}
    assert [f["id"] for f in by_tag["ok"]] == ["writing"]
    assert none["ok"] == []
    assert all(f["matched"] is False for f in plain["ok"]) and len(plain["ok"]) == 2


def test_drop_plans_copy_library_items_and_move_bundle_members(tmp_path):
    rows = [row("one", skills=["shared", "solo_a"]), row("two", skills=["shared"], evals=["e"]), row("last", skills=["only"]), row("gone", readable=False)]
    folders = js(tmp_path, ("bundleFolders", [rows, "skills"]))[0]["ok"]
    one, two, last, gone = (next(f for f in folders if f["id"] == i) for i in ("one", "two", "last", "gone"))
    lib = lambda name: {"from": "library", "name": name}                                    # noqa: E731
    mem = lambda b, stem, path=None: {"from": "bundle", "bundle": b, "stem": stem, "path": path or f"skills/{stem}.md"}  # noqa: E731
    out = [o["ok"] for o in js(tmp_path,
        ("dropPlan", [lib("new-skill"), one, folders, "skills"]),
        ("dropPlan", [lib("shared"), one, folders, "skills"]),
        ("dropPlan", [lib("x"), gone, folders, "skills"]),
        ("dropPlan", [mem("one", "solo_a"), one, folders, "skills"]),
        ("dropPlan", [mem("one", "solo_a"), two, folders, "skills"]),
        ("dropPlan", [mem("last", "only"), one, folders, "skills"]),
        ("dropPlan", [mem("one", "shared"), two, folders, "skills"]),
        ("dropPlan", [lib("!!"), one, folders, "skills"]),
        ("dropPlan", [mem("one", "solo_a", "skills/deep/solo_a.md"), two, folders, "skills"]),
        ("dropPlan", [lib("check"), two, folders, "evals"]))]
    assert out[0] == {"ok": True, "action": "copy", "stem": "new_skill", "path": "skills/new_skill.md"}
    assert out[1]["ok"] is False and "already has shared" in out[1]["why"]
    assert out[2]["ok"] is False and "can't be read" in out[2]["why"]
    assert out[3] == {"ok": False, "why": "", "same": True}                                  # 같은 폴더는 말없이 아무것도 않는다
    assert out[4] == {"ok": True, "action": "move", "stem": "solo_a", "path": "skills/solo_a.md"}
    assert out[5]["ok"] is False and "last item in last" in out[5]["why"]                    # 구성원이 없는 번들은 스키마가 받지 않는다
    assert out[6]["ok"] is False and "already has shared" in out[6]["why"]
    assert out[7]["ok"] is False
    assert out[8]["path"] == "skills/deep/solo_a.md"                                         # 옮기는 구성원은 하위 폴더 경로 그대로
    assert out[9]["path"] == "evals/check.json"


def test_add_and_remove_build_the_save_body_the_server_checks(tmp_path):
    base = detail("one", skills=["a"], evals=["e"])
    added, dup, eval_added, removed, last = js(tmp_path,
        ("addMember", [base, "skills/b.md", "# b\n"]),
        ("addMember", [base, "skills/a.md", "# again\n"]),
        ("addMember", [base, "evals/f.json", '{"id": "f"}']),
        ("removeMember", [base, "skills/a.md"]),
        ("removeMember", [detail("solo", skills=["only"]), "./skills/only.md"]))
    body = added["ok"]
    assert body["base_version"] == 3 and body["manifest"]["revision"] == 3                   # 판은 읽은 상세의 것 - 서버가 대조한다
    assert body["manifest"]["skills"] == ["./skills/a.md", "./skills/b.md"] and body["manifest"]["evals"] == ["./evals/e.json"]
    assert set(body["members"]) == {"skills/a.md", "skills/b.md", "evals/e.json"} and body["members"]["skills/b.md"] == "# b\n"
    assert "already has a" in dup["error"]
    assert eval_added["ok"]["manifest"]["evals"] == ["./evals/e.json", "./evals/f.json"]
    rm = removed["ok"]
    assert rm["manifest"]["skills"] == [] and rm["manifest"]["evals"] == ["./evals/e.json"] and set(rm["members"]) == {"evals/e.json"}
    assert "at least one" in last["error"]


def test_member_titles_read_the_skill_heading_and_the_eval_name(tmp_path):
    skill = "---\nname: tone\ndescription: x\n---\n# Skill: Keep the tone\n\n## Task\nDo it.\n"
    out = js(tmp_path, ("memberTitle", ["./skills/tone.md", skill]), ("memberTitle", ["skills/bare.md", "no heading here"]),
             ("memberTitle", ["evals/e1.json", '{"id": "e1", "display_name": "Answer cites"}']), ("memberTitle", ["evals/e2.json", '{"id": "e2"}']),
             ("memberTitle", ["evals/e3.json", "not json"]), ("memberTitle", ["skills/deep/x.md", "# Plain title\n"]))
    assert [o["ok"] for o in out] == ["Keep the tone", "bare", "Answer cites", "e2", "e3", "Plain title"]


def test_open_folder_memory_reads_only_a_clean_list(tmp_path):
    out = js(tmp_path, ("openFolders", ['["a","b","a",3,""]']), ("openFolders", ["not json"]), ("openFolders", [None]), ("openFolders", [["x"]]))
    assert [o["ok"] for o in out] == [["a", "b"], [], [], ["x"]]
