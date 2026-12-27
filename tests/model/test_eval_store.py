"""Eval 파일 정본의 타입·상한·판 충돌·중단 뒤 판 재사용 금지."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend import atomic_io, eval_store


def definition(eid="answer_check", **extra):
    return {"schema_version": 1, "id": eid, "display_name": "Answer check", "description": "Check the answer",
            "kind": "rubric", "applies_to": "node_output", "version": 0,
            "criteria": [{"id": "accuracy", "description": "Correct facts"}], **extra}


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def test_preview_is_read_only_and_empty_parts_are_drafts(root):
    assert eval_store.preview(definition(criteria=[]))["draft"]
    assert not eval_store.preview(definition())["draft"]
    assert not list(root.iterdir())


def test_versions_cas_delete_recreate_and_undo():
    first = eval_store.save(definition(), create=True)
    old = eval_store.load(first["id"])
    assert eval_store.save({**old, "description": "New text"}, base_version=1)["version"] == 2
    with pytest.raises(eval_store.EvalConflict):
        eval_store.save(old, base_version=1)
    with pytest.raises(eval_store.EvalConflict):
        eval_store.delete(old["id"], base_version=1)
    assert eval_store.save({**old, "version": 2}, base_version=2)["version"] == 3
    eval_store.delete(old["id"], base_version=3)
    assert eval_store.save(definition(), create=True)["version"] == 4


def test_concurrent_saves_have_only_one_winner():
    eval_store.save(definition(), create=True)
    doc = eval_store.load("answer_check")
    def save(_):
        try:
            return eval_store.save(doc, base_version=1)["version"]
        except eval_store.EvalConflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(map(str, pool.map(save, range(2)))) == ["2", "conflict"]


def test_write_interruption_consumes_version(monkeypatch):
    def interrupted(path, text):
        raise OSError("interrupted")
    with monkeypatch.context() as patch:
        patch.setattr(atomic_io, "create_text", interrupted)
        with pytest.raises(OSError):
            eval_store.save(definition(), create=True)
    assert eval_store.save(definition(), create=True)["version"] == 2


@pytest.mark.parametrize("extra", [{"kind": "script"}, {"checks": []}, {"version": True}, {"schema_version": 1.0},
                                   {"typo": 1}, {"visibility": "secret"}, {"visibility": "unknown"}, {"display_name": "x" * 121},
                                   {"description": "x" * 1001}, {"criteria": [{}] * 33},
                                   {"criteria": [{"id": "a", "description": "x", "scale": {"min": 2, "max": 1}}]}])
def test_invalid_definitions_are_rejected(extra):
    with pytest.raises(eval_store.EvalError):
        eval_store.preview(definition(**extra))


@pytest.mark.parametrize("eid", ["../escape", "x\\y", "con", "LPT1", "nul", "bad-name"])
def test_invalid_paths(eid):
    with pytest.raises(eval_store.EvalError):
        eval_store.save(definition(eid), create=True)


@pytest.mark.parametrize("raw", ['{"a":1,"a":2}', '{"nested":{"a":1,"a":2}}', '{"x":NaN}', '{"x":1e999}', '"\ud800"'])
def test_ambiguous_or_nonfinite_json(raw):
    with pytest.raises(eval_store.EvalError):
        eval_store.validate(eval_store.decode(raw))


def test_bad_stored_file_is_unknown_and_never_reset():
    eval_store.save(definition(), create=True)
    eval_store.path_of("answer_check").write_bytes(b'\xff')
    row = eval_store.library()["evals"][0]
    assert row["visibility"] == "unknown" and not row["readable"]
    with pytest.raises(eval_store.EvalConflict):
        eval_store.save(definition(), create=True)


def test_corrupt_tombstone_fails_closed():
    eval_store.save(definition(), create=True)
    eval_store._counter("answer_check").write_bytes(b'{}')
    with pytest.raises(eval_store.EvalConflict):
        eval_store.save(eval_store.load("answer_check"), base_version=1)


def test_assertion_and_reference_are_separate_kinds():
    doc = definition()
    doc.pop("criteria")
    assert not eval_store.preview({**doc, "kind": "assertion", "checks": [{"op": "contains", "target": "output", "expected": "ok"}]})["draft"]
    assert not eval_store.preview({**doc, "kind": "reference", "reference": {"text": "Answer", "method": "semantic"}})["draft"]
    with pytest.raises(eval_store.EvalError):
        eval_store.preview({**doc, "kind": "assertion", "checks": [{"op": "exec", "target": "output", "expected": "ls"}]})


def tasks(*rows, **extra):
    doc = definition(kind="tasks", tasks=list(rows), **extra)
    if "criteria" not in extra:
        doc.pop("criteria")
    return doc


def test_tasks_each_carry_one_way_to_check_the_answer():
    """문제 묶음(D806) - 정답이 있는 글과 수, 답을 넣어 볼 도구, 다른 모델이 볼 조건."""
    checks = [{"kind": "text", "equals": ["Paris"]}, {"kind": "number", "equals": 3.14, "within": 0.01}, {"kind": "points", "points": ["Names the cause"]},
              {"kind": "tool", "tool": "longest-rise", "answer_as": "numbers", "given": {"length": 5}, "expect": 4}]
    doc = tasks(*({"id": f"t{n}", "task": "Do it", "source": "by hand", "check": check} for n, check in enumerate(checks)))
    assert not eval_store.preview(doc)["draft"]
    assert eval_store.save(doc, create=True)["tasks"] == doc["tasks"]


def test_a_plan_is_saved_once_and_never_over_another():
    """카드와 터미널이 저장하는 길 - 단추를 다시 눌러도 하나이고, 이름만 같은 남의 것은 건드리지 않는다."""
    doc = tasks({"id": "one", "task": "Add 2 and 2", "check": {"kind": "number", "equals": 4}})
    first = eval_store.keep(doc)
    assert (first["id"], first["version"]) == ("answer_check", 1) and eval_store.keep({**doc, "version": 0})["version"] == 1
    other = eval_store.keep({**doc, "tasks": [{**doc["tasks"][0], "task": "Add 3 and 1"}]})
    assert other["id"] == "answer_check_2" and eval_store.detail("answer_check")["tasks"] == doc["tasks"]


def test_a_fixed_plan_changes_the_eval_it_was_read_from():
    eval_store.keep(tasks({"id": "one", "task": "Add 2 and 2", "check": {"kind": "number", "equals": 5}}, tags=["maths"]))
    right = [{"id": "one", "task": "Add 2 and 2", "check": {"kind": "number", "equals": 4}}]
    fixed = {"schema_version": 1, "id": "answer_check", "display_name": "Sums", "description": "Adds", "kind": "tasks", "applies_to": "node_output", "version": 1, "tasks": right}
    assert eval_store.planned(fixed)["tags"] == ["maths"]
    got = eval_store.keep(fixed)
    assert (got["version"], got["tasks"], got["tags"], got["display_name"]) == (2, right, ["maths"], "Sums")
    assert eval_store.keep(fixed)["version"] == 2                        # 답을 놓치고 다시 눌렀다
    with pytest.raises(eval_store.EvalConflict):
        eval_store.keep({**fixed, "display_name": "Other sums"})        # 그새 다른 판이 되었다
    with pytest.raises(eval_store.EvalMissing):
        eval_store.keep({**fixed, "id": "gone"})


def test_what_is_missing_from_tasks_is_told():
    assert eval_store.preview(tasks())["reasons"] == ["Add tasks"]
    assert eval_store.preview(tasks({"id": "one", "task": " "}))["reasons"] == ["Add tasks"]
    assert eval_store.preview(tasks({"id": "one", "task": "Explain it"}))["reasons"] == ["Say how each task is checked"]
    assert not eval_store.preview(tasks({"id": "one", "task": "Explain it"}, criteria=[{"id": "a", "description": "Names the cause"}]))["draft"]


@pytest.mark.parametrize("doc", [
    tasks({"id": "one", "task": "x"}, {"id": "one", "task": "y"}), tasks({"id": "Bad id", "task": "x"}), tasks({"id": "one", "task": "x" * 8001}), tasks({"id": "one", "task": "x"}, checks=[]),
    tasks(*({"id": f"t{n}", "task": "x"} for n in range(41))), definition(tasks=[]), tasks({"id": "one", "task": "x", "check": {"kind": "number", "equals": "42"}}),
    tasks({"id": "one", "task": "x", "check": {"kind": "text", "equals": []}}), tasks({"id": "one", "task": "x", "check": {"kind": "tool", "tool": "t", "answer_as": "a"}}),
    tasks({"id": "one", "task": "x", "check": {"kind": "points", "points": ["p"] * 7}}), tasks({"id": "one", "task": "x", "check": {"kind": "shell", "run": "ls"}}),
])
def test_tasks_that_cannot_be_checked_are_refused(doc):
    with pytest.raises(eval_store.EvalError):
        eval_store.preview(doc)


def test_oversized_definition():
    with pytest.raises(eval_store.EvalError):
        eval_store.preview(definition(criteria=[{"id": f"c{i}", "description": "x" * 8000} for i in range(32)]))


def test_detail_handles_a_file_removed_after_loading(monkeypatch):
    eval_store.save(definition(), create=True)
    load = eval_store.load
    def removed(eid):
        doc = load(eid)
        eval_store.path_of(eid).unlink()
        return doc
    monkeypatch.setattr(eval_store, "load", removed)
    with pytest.raises(eval_store.EvalConflict):
        eval_store.detail("answer_check")


def test_invalid_string_references_do_not_match_a_substring(root, monkeypatch):
    from backend import roster, storage

    monkeypatch.setattr(roster, "list_agents", lambda: [{"id": "legacy", "harness": {"evals": "prefix_answer_check_suffix"}}])
    folder = root / "structures"
    folder.mkdir()
    (folder / "legacy.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(storage, "_structure_file", lambda path: {"meta": {"id": "legacy"}, "graph": {"nodes": [{"evals": "prefix_answer_check_suffix", "agent_evals": None}]}})
    eval_store.save(definition(), create=True)
    eval_store.delete("answer_check", base_version=1)
    assert eval_store.load("answer_check") is None
