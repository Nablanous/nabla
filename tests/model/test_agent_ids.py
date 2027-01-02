"""코어 이름표 `backend/agent_ids.py` 와 프로브 없는 모델 행 조회 `roster.model_row` (C1-05).

예약 id · 어시스턴트 꼬리표 · 옛 이름 표는 Del(`platform_agents`) 과 코어 몇 곳이 리터럴로 따로 들고 있던 값을 한 벌로 모은 것이다.
이 파일의 리터럴(`ORIGINAL_*`)이 옮기기 전 dev 의 값이다 — `platform_agents._RESERVED` · `LEGACY_PLATFORMS`,
`agent_handoffs._PLATFORM_IDS`, `platform_api._create_conflict` 의 튜플. 집합은 바이트까지 같아야 한다.
Del 모듈이 있는 동안에는 Del 쪽 이름이 같은 표를 가리키는지도 잰다(Del 이 없는 판에서는 그 시험만 건너뛴다).
"""
from __future__ import annotations

import ast
import importlib
import json
import sys
from pathlib import Path

import pytest

import backend
from _paths import REPO_ROOT
from backend import agent_handoffs, agent_ids, agent_specs, bot_identity, model_catalog, roster, team_drafts, storage, task_board, tasks
from backend.automations import authoring

ORIGINAL_RESERVED = {"nabla", "del", "delp"}
ORIGINAL_ASSISTANT_TAGS = {"del", "nabla"}
ORIGINAL_LEGACY = {"nabla": "del"}
# Del 모듈 — 코어 호출자가 이 가운데 하나라도 부르면 Del 없는 판에서 넘어진다
DEL_MODULES = ("platform_agents", "platform_api", "platform_tools", "platform_drafts", "platform_edit", "platform_skills",
               "del_quota", "cli_design")
# 이 표를 읽게 바꾼 코어 파일 — 어디서든 Del 모듈을 import 하지 않는다
CORE_CALLERS = ("backend/agent_ids.py", "backend/roster.py", "backend/task_board.py", "backend/team_drafts.py",
                "backend/agent_specs.py", "backend/automations/authoring.py", "backend/agent_handoffs.py", "backend/tasks.py")

PROBES = ["del", "nabla", "delp", "Del", "NABLA", " del", "del ", "delp2", "nabla-x", "dsh", "you", "me", "owner", "system",
          "codex", "", None, 3, ["del"], ("del",), {"del": 1}]


def _del_module(name: str):
    """Del 모듈 — 없는 판(Del 없는 공개판 리허설)이면 그 시험을 건너뛴다. 다른 import 오류는 그대로 올린다."""
    full = f"backend.{name}"
    try:
        return importlib.import_module(full)
    except ModuleNotFoundError as exc:
        if exc.name == full:
            pytest.skip(f"{full} is not in this tree")
        raise


@pytest.fixture
def without_del(monkeypatch):
    """Del 모듈을 import 할 수 없게 막는다 — `from backend.platform_agents import x` 와 `from backend import platform_agents` 둘 다 넘어진다."""
    for name in DEL_MODULES:
        monkeypatch.setitem(sys.modules, f"backend.{name}", None)
        monkeypatch.delattr(backend, name, raising=False)


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """시험이 지은 레지스트리 — `models.json` 두 행. 프로브를 부르는 읽기(`storage.list_models`)는 막는다."""
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    reg = tmp_path / "registry"
    (reg / "roster").mkdir(parents=True)
    rows = [{"id": "synthetic-cli", "provider": "fixture", "interface": "cli", "command": "synthetic-cli", "source": "user"},
            {"id": "synthetic-api", "provider": "fixture", "interface": "api", "source": "user",
             "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:9/v1"}}]
    (reg / "models.json").write_text(json.dumps(rows), encoding="utf-8")

    def _probe():
        raise AssertionError("the model row lookup must not probe")

    monkeypatch.setattr(storage, "list_models", _probe)
    return reg, rows


# ---------------------------------------------------------------- 표의 값


def test_the_tables_hold_the_values_del_used_to_own():
    assert agent_ids.RESERVED == ORIGINAL_RESERVED and isinstance(agent_ids.RESERVED, frozenset)
    assert agent_ids.ASSISTANT_TAGS == ORIGINAL_ASSISTANT_TAGS and isinstance(agent_ids.ASSISTANT_TAGS, frozenset)
    assert agent_ids.LEGACY_NAMES == ORIGINAL_LEGACY
    # 꼬리표는 예약 id 안에 있고, 옛 이름 표의 양쪽이 꼬리표 전부다
    assert agent_ids.ASSISTANT_TAGS <= agent_ids.RESERVED
    assert set(agent_ids.LEGACY_NAMES) | set(agent_ids.LEGACY_NAMES.values()) == agent_ids.ASSISTANT_TAGS


def test_the_bot_caller_names_are_a_different_table():
    """봇 화자 이름의 예약은 표시 이름의 규칙이다 — 합치면 `owner` 같은 에이전트 id 를 위임이 거절하게 된다."""
    assert bot_identity.RESERVED != agent_ids.RESERVED
    assert not agent_ids.RESERVED & {"you", "me", "owner", "the owner", "system"}


@pytest.mark.parametrize("value", PROBES, ids=repr)
def test_is_reserved_is_exact_membership_on_strings(value):
    assert agent_ids.is_reserved(value) is (isinstance(value, str) and value in ORIGINAL_RESERVED)


@pytest.mark.parametrize(("raw", "shown"), [
    ("Tom &amp; Jerry", "Tom & Jerry"),
    ("&lt;b&gt;bold&lt;/b&gt;", "<b>bold</b>"),
    ("it&#39;s &#x27;ok&#x27;", "it's 'ok'"),
    ("a & b", "a & b"),
    ("&notanentity", "&notanentity"),
    ("plain", "plain"),
    (None, None),
    (3, 3),
])
def test_display_name_unescapes_html_entities_only(raw, shown):
    assert agent_ids.display_name(raw) == shown


# ---------------------------------------------------------------- 코어 호출자


def test_handoffs_refuse_the_assistant_tags_from_the_core_table():
    assert agent_handoffs._PLATFORM_IDS is agent_ids.ASSISTANT_TAGS
    assert agent_handoffs._PLATFORM_IDS == ORIGINAL_ASSISTANT_TAGS


@pytest.mark.parametrize("value", PROBES, ids=repr)
def test_the_task_board_hides_chats_with_a_reserved_id(value):
    assert task_board._is_platform(value) is (isinstance(value, str) and value in ORIGINAL_RESERVED)


def test_agent_ids_from_names_skip_the_reserved_ids_and_get_a_copy():
    reserved = agent_specs._reserved()
    assert reserved == ORIGINAL_RESERVED
    reserved.add("synthetic")
    assert "synthetic" not in agent_ids.RESERVED


@pytest.mark.parametrize("reserved", sorted(ORIGINAL_RESERVED))
def test_a_routine_cannot_run_on_the_design_assistant(reserved):
    assert authoring.agent_problem(reserved) == "is the design assistant; a routine runs on a registered agent"


@pytest.mark.parametrize("reserved", sorted(ORIGINAL_RESERVED))
def test_delegation_refuses_a_reserved_id_with_the_same_words(reserved):
    with pytest.raises(tasks.Invalid, match="^Del and other design assistants cannot take delegated tasks$"):
        tasks._check_agent_id(reserved)
    conn = {"allow": {"agents": [reserved, "codex"], "max_permission": "plan"}}
    with pytest.raises(tasks.Forbidden, match="^Del and other design assistants cannot take delegated tasks$"):
        tasks.check_scope(conn, {"assignee": {"agent_id": reserved}, "permission": "plan"})


def test_delegation_scope_still_checks_the_allow_list_after_the_reserved_ids():
    conn = {"allow": {"agents": ["codex"], "max_permission": "plan"}}
    with pytest.raises(tasks.Forbidden) as refused:
        tasks.check_scope(conn, {"assignee": {"agent_id": "kimi"}, "permission": "plan"})
    assert str(refused.value) == (
        "This agent is not allowed for this connection. "
        "Ask the owner to allow it in Nabla (Agent Hub › Access or Settings › Agent access)"
    )
    tasks.check_scope(conn, {"assignee": {"agent_id": "codex"}, "permission": "plan"})
    tasks._check_agent_id("codex")


def _del_imports(path: Path) -> list[str]:
    """파일 안 어디서든(맨 위 · 함수 안) Del 모듈을 import 하는 문 — `줄: 모듈`."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module == "backend":
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("backend."):
            names = [node.module.split(".")[1]]
        elif isinstance(node, ast.Import):
            names = [alias.name.split(".")[1] for alias in node.names if alias.name.startswith("backend.")]
        else:
            continue
        found += [f"{node.lineno}: {name}" for name in names if name in DEL_MODULES]
    return found


@pytest.mark.parametrize("rel", CORE_CALLERS)
def test_the_core_callers_import_no_del_module(rel):
    assert _del_imports(REPO_ROOT / rel) == []


def test_the_core_callers_answer_without_the_del_modules(without_del):
    for name in DEL_MODULES:
        with pytest.raises(ImportError):
            importlib.import_module(f"backend.{name}")
    ctx = team_drafts._Ctx({"allow": {"agents": sorted(ORIGINAL_RESERVED)}})
    for reserved in sorted(ORIGINAL_RESERVED):
        assert task_board._is_platform(reserved)
        assert agent_specs._taken(reserved)
        assert authoring.agent_problem(reserved) == "is the design assistant; a routine runs on a registered agent"
        assert ctx.usable(reserved) == "not an agent enabled for this connection"
    assert agent_specs._reserved() == ORIGINAL_RESERVED
    # 제안 검증은 이름을 코어의 `display_name` 으로 풀고 지나간다(빠진 칸이 많아 오류로 끝나지만 Del 을 부르지 않는다)
    _doc, errors, _warnings = authoring.validate({"name": "Tom &amp; Jerry"})
    assert errors


# ---------------------------------------------------------------- 모델 행 조회


def test_the_model_row_lookup_reads_the_catalog_projection_without_probing(registry):
    _reg, rows = registry
    expected = [row for row in model_catalog.project_rows(rows) if isinstance(row, dict)]
    assert roster.model_rows() == expected
    assert roster.model_row("synthetic-api") == next(row for row in expected if row["id"] == "synthetic-api")
    assert roster.model_row("synthetic-cli")["command"] == "synthetic-cli"


@pytest.mark.parametrize("model_id", ["missing", "", None, 3, ["synthetic-cli"]], ids=repr)
def test_the_model_row_lookup_is_none_for_unknown_or_odd_ids(registry, model_id):
    assert roster.model_row(model_id) is None


@pytest.mark.parametrize("text", ["{not json", json.dumps({"id": "synthetic-cli"}), "\xff"], ids=["broken", "object", "bytes"])
def test_a_missing_or_broken_models_file_reads_as_no_rows(registry, text):
    reg, _rows = registry
    if text == "\xff":
        (reg / "models.json").write_bytes(b"\xff\xfe\x00")
    else:
        (reg / "models.json").write_text(text, encoding="utf-8")
    assert roster.model_rows() == [] and roster.model_row("synthetic-cli") is None
    (reg / "models.json").unlink()
    assert roster.model_rows() == [] and roster.model_row("synthetic-cli") is None


def test_the_model_row_lookup_answers_without_the_del_modules(registry, without_del):
    assert roster.model_row("synthetic-cli")["id"] == "synthetic-cli"


def test_delegation_reads_model_rows_through_the_core_lookup(registry):
    """위임의 모델 행(`tasks._agent_model_entry` · `_model_enforced`)은 `roster.model_row` 와 같은 행이고 프로브하지 않는다."""
    row = roster.model_row("synthetic-cli")
    assert tasks._agent_model_entry({"id": "someone", "engine": {"model_id": "synthetic-cli"}}) == row
    assert tasks._agent_model_entry({"id": "synthetic-cli"}) == row               # engine 이 없으면 에이전트 id 의 행
    assert tasks._agent_model_entry({"id": "nobody", "engine": "odd"}) is None
    assert tasks._model_enforced("missing") is False
    assert isinstance(tasks._model_enforced("synthetic-cli"), bool)


def test_delegation_answers_without_the_del_modules(registry, without_del):
    reg, _rows = registry
    (reg / "roster" / "codex.json").write_text(json.dumps({"id": "codex", "name": "Codex", "engine": {"model_id": "synthetic-cli"}}),
                                                encoding="utf-8")
    for reserved in sorted(ORIGINAL_RESERVED):
        with pytest.raises(tasks.Invalid, match="^Del and other design assistants cannot take delegated tasks$"):
            tasks._check_agent_id(reserved)
        with pytest.raises(tasks.Forbidden, match="^Del and other design assistants cannot take delegated tasks$"):
            tasks.check_scope({"allow": {"agents": [reserved], "max_permission": "plan"}},
                              {"assignee": {"agent_id": reserved}, "permission": "plan"})
    tasks.check_scope({"allow": {"agents": ["codex"], "max_permission": "plan"}}, {"assignee": {"agent_id": "codex"}, "permission": "plan"})
    assert tasks._agent_model_entry({"id": "codex", "engine": {"model_id": "synthetic-cli"}})["id"] == "synthetic-cli"
    assert tasks._model_enforced("missing") is False
    # 초안 판정이 위임의 모델 행 조회를 거쳐 등록 에이전트를 받는다
    assert team_drafts._Ctx({"allow": {"agents": ["codex"]}}).usable("codex") is None


# ---------------------------------------------------------------- Del 이 있는 동안: Del 쪽 이름이 같은 표


def test_del_reads_the_same_tables_while_it_is_in_the_tree():
    pa = _del_module("platform_agents")
    assert pa._RESERVED is agent_ids.RESERVED and pa._RESERVED == ORIGINAL_RESERVED
    assert pa.LEGACY_PLATFORMS is agent_ids.LEGACY_NAMES and pa.LEGACY_PLATFORMS == ORIGINAL_LEGACY
    assert pa.is_reserved is agent_ids.is_reserved
    assert pa.display_name is agent_ids.display_name
    assert set(pa.PLATFORMS) | set(pa.LEGACY_PLATFORMS) == agent_ids.ASSISTANT_TAGS
    for legacy, current in agent_ids.LEGACY_NAMES.items():
        assert pa.canonical(legacy) == current


def test_del_reads_model_rows_through_the_core_lookup(registry):
    pa = _del_module("platform_agents")
    assert pa.model_entry is roster.model_row
    assert pa.model_rows() == roster.model_rows()
    assert pa.model_entry("synthetic-api") == roster.model_row("synthetic-api")
    assert pa.model_entry("missing") is None


@pytest.mark.parametrize("reserved", sorted(ORIGINAL_RESERVED))
def test_del_will_not_create_an_agent_under_a_reserved_id(registry, reserved):
    api = _del_module("platform_api")
    assert api._create_conflict("agent", reserved) == "An agent with this ID already exists or the ID is reserved. Choose a new ID."
    assert api._create_conflict("agent", "synthetic-new") is None
