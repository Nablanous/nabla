"""짧은 상태 문구와 고칠 칸은 모든 알려진 까닭에서 정해진다."""
import json
import os
import shutil
import subprocess

import pytest
from _paths import REPO_ROOT


def test_short_status_copy_has_action_and_focus():
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("Node is not installed")
    codes = ["no_head", "head:duplicate_key", "missing:when_to_use", "empty:tools", "too_long:description",
             "missing_part:task", "empty_part:procedure", "missing_part:checks", "bad_name", "name_mismatch",
             "no_title", "duplicate_part:checks", "part_order", "too_large", "unknown:" + "x" * 100]
    module = (REPO_ROOT / "frontend/src/lib/skills.js").as_uri()
    script = f"import {{ statusLine }} from {json.dumps(module)}; console.log(JSON.stringify({json.dumps(codes)}.map(c => statusLine({{reasons:[c]}}))));"
    rows = json.loads(subprocess.check_output([node, "--input-type=module", "-e", script], text=True, encoding="utf-8"))
    assert all(len(r["label"]) <= 40 and r["action"] and r["focus"] for r in rows)
    assert rows[0]["action"] == "Convert"
    assert rows[5]["focus"] == "task" and rows[7]["action"] == "Add checks"


def test_group_skill_ref_splits_only_a_group_key():
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("Node is not installed")
    keys = ["del:team-shapes", "unit_check", "", None, "del:", ":x", "a:b:c"]
    module = (REPO_ROOT / "frontend/src/lib/skills.js").as_uri()
    script = f"import {{ groupSkillRef }} from {json.dumps(module)}; console.log(JSON.stringify({json.dumps(keys)}.map(groupSkillRef)));"
    rows = json.loads(subprocess.check_output([node, "--input-type=module", "-e", script], text=True, encoding="utf-8"))
    assert rows == [{"group": "del", "name": "team-shapes"}, None, None, None, None, None, None]


def test_repository_keeps_old_tab_id_and_accepts_new_alias():
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("Node is not installed")
    module = (REPO_ROOT / "frontend/src/lib/repository.js").as_uri()
    script = f"import {{repositoryTabId}} from {json.dumps(module)}; console.log(JSON.stringify(['skills','repository','agents'].map(repositoryTabId)));"
    assert json.loads(subprocess.check_output([node, "--input-type=module", "-e", script], text=True)) == ["skills", "skills", "agents"]
