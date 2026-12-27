"""설치본 데이터 뿌리의 씨앗 깔기와 판 병합(D147) — `backend.bootstrap.ensure_root`.

시험은 작은 합성 씨앗을 쓴다(실제 씨앗 빌더는 `tests/governance/test_release_seed.py` 가 잰다). 병합 표의 까닭은 D147 이다.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from backend import bootstrap
from _optional import needs


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def _preset(sid: str, nested: str | None = None, note: str = "") -> dict:
    nodes = [{"id": "solo", "model": {"id": "cc"}, "role_prompt": f"do {note}"}]
    if nested:
        nodes.append({"id": "inner", "kind": "org", "org_ref": nested})
    return {"meta": {"id": sid, "name": sid, "version": 1, "status": "draft"},
            "graph": {"nodes": nodes, "edges": [], "parallel_groups": [], "final_output": "solo"},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


def _model(mid: str, subs: list[str], **extra) -> dict:
    return {"id": mid, "interface": "cli", "command": mid, "cli_model": subs[0], "submodels": subs, **extra}


def make_seed(base: Path, version: str, *, presets: dict[str, dict] | None = None, skills: dict[str, str] | None = None,
              models: list[dict] | None = None, harnesses: list[dict] | None = None, aliases: dict | None = None, bounds: dict | None = None) -> Path:
    seed = base / f"seed-{version}"
    files: dict[str, str] = {}

    def put(rel: str, text: str) -> None:
        _write(seed / rel, text)
        files[rel] = hashlib.sha256(text.encode("utf-8")).hexdigest()

    for sid, doc in (presets if presets is not None else {"alpha": _preset("alpha")}).items():
        put(f"structures/presets/{sid}.json", json.dumps(doc, indent=2) + "\n")
    for name, text in (skills if skills is not None else {"check.md": "# Skill: check\n"}).items():
        put(f"registry/skills/{name}", text)
    rows = models if models is not None else [_model("cc", ["m1", "m2"])]
    put("registry/models.json", json.dumps(rows, indent=2) + "\n")
    put("registry/harnesses.json", json.dumps({"note": "seed", "harnesses": harnesses if harnesses is not None else [
        {"id": "claude", "install": "npm i claude", "yolo": ["--yes"], "headless": None, "measured": False}]}, indent=2) + "\n")
    put("registry/benchmark_aliases.json", json.dumps(aliases if aliases is not None else {"aliases": {}}) + "\n")
    if bounds is not None:
        put("registry/spend_bounds.json", json.dumps(bounds, indent=2) + "\n")
    manifest = {"seed_version": version, "commit": None, "files": files,
                "models_submodels": {r["id"]: list(r.get("submodels") or []) for r in rows}}
    _write(seed / bootstrap.MANIFEST, json.dumps(manifest, indent=2) + "\n")
    return seed


@pytest.fixture
def root(tmp_path):
    return tmp_path / "root"


def _ensure(root: Path, seed: Path, version: str) -> dict:
    return bootstrap.ensure_root(root, seed, version)


def _tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(d.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(d)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def _models(root: Path) -> dict[str, dict]:
    return {r["id"]: r for r in json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))}


def test_a_fresh_root_gets_the_seed_and_a_marker(tmp_path, root):
    seed = make_seed(tmp_path, "1.0.0")
    out = _ensure(root, seed, "1.0.0")
    assert out["state"] == "seeded" and out["seed_version"] == "1.0.0"
    assert (root / "structures" / "presets" / "alpha.json").is_file()
    assert (root / "registry" / "skills" / "check.md").read_text(encoding="utf-8") == "# Skill: check\n"
    assert (root / "registry" / "roster").is_dir() and (root / "runs").is_dir()
    marker = json.loads((root / bootstrap.MARKER).read_text(encoding="utf-8"))
    assert marker["app_version"] == "1.0.0" and marker["manifest"]["files"]


def test_the_same_version_is_a_no_op(tmp_path, root):
    seed = make_seed(tmp_path, "1.0.0")
    _ensure(root, seed, "1.0.0")
    (root / "registry" / "skills" / "check.md").write_text("# mine\n", encoding="utf-8")
    before = _tree_hash(root / "registry")
    assert _ensure(root, seed, "1.0.0")["state"] == "current"
    assert _tree_hash(root / "registry") == before


def test_a_new_preset_arrives_on_upgrade(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    seed2 = make_seed(tmp_path, "1.1.0", presets={"alpha": _preset("alpha"), "beta": _preset("beta")})
    assert _ensure(root, seed2, "1.1.0")["state"] == "merged"
    assert (root / "structures" / "presets" / "beta.json").is_file()


def test_a_changed_preset_is_replaced(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    _ensure(root, make_seed(tmp_path, "1.1.0", presets={"alpha": _preset("alpha", note="v2")}), "1.1.0")
    doc = json.loads((root / "structures" / "presets" / "alpha.json").read_text(encoding="utf-8"))
    assert doc["graph"]["nodes"][0]["role_prompt"] == "do v2"


def test_a_removed_preset_is_removed_from_the_root(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", presets={"alpha": _preset("alpha"), "gone": _preset("gone")}), "1.0.0")
    _ensure(root, make_seed(tmp_path, "1.1.0", presets={"alpha": _preset("alpha")}), "1.1.0")
    assert not (root / "structures" / "presets" / "gone.json").exists()
    assert not (root / "structures" / "gone.json").exists()       # 아무도 가리키지 않으면 저장본도 안 만든다


def test_a_removed_preset_still_nested_by_a_saved_team_is_kept_as_a_saved_copy(tmp_path, root):
    presets = {"alpha": _preset("alpha"), "gone": _preset("gone", nested="deeper"), "deeper": _preset("deeper")}
    _ensure(root, make_seed(tmp_path, "1.0.0", presets=presets), "1.0.0")
    _write(root / "structures" / "mine.json", json.dumps(_preset("mine", nested="gone")))
    out = _ensure(root, make_seed(tmp_path, "1.1.0", presets={"alpha": _preset("alpha")}), "1.1.0")
    assert json.loads((root / "structures" / "gone.json").read_text(encoding="utf-8"))["meta"]["id"] == "gone"
    assert (root / "structures" / "deeper.json").is_file()        # 그 사본이 다시 가리키는 빠진 프리셋도
    assert not (root / "structures" / "presets" / "gone.json").exists()
    assert sum("kept removed preset" in w for w in out["warnings"]) == 2


def test_a_seed_without_presets_retires_them_all_but_keeps_the_nested_ones(tmp_path, root):
    """프리셋을 싣지 않는 씨앗으로 올리는 판 — 지금의 씨앗이 그렇다. 옛 판이 깐 프리셋은 전부 걷히고, 저장한 팀이 중첩으로
    가리키는 것만 저장본으로 남는다. 걷힌 프리셋은 병합 전 사본에만 있다(되돌릴 길은 그것뿐이다)."""
    _ensure(root, make_seed(tmp_path, "1.0.0", presets={"alpha": _preset("alpha"), "gone": _preset("gone")}), "1.0.0")
    _write(root / "structures" / "mine.json", json.dumps(_preset("mine", nested="alpha")))
    out = _ensure(root, make_seed(tmp_path, "1.1.0", presets={}), "1.1.0")
    assert out["state"] == "merged"
    assert not list((root / "structures" / "presets").glob("*.json"))
    assert json.loads((root / "structures" / "alpha.json").read_text(encoding="utf-8"))["meta"]["id"] == "alpha"
    assert not (root / "structures" / "gone.json").exists()       # 아무도 가리키지 않는다
    assert sum("kept removed preset" in w for w in out["warnings"]) == 1
    backup = root / "backups" / "1.0.0" / "structures" / "presets"
    assert (backup / "alpha.json").is_file() and (backup / "gone.json").is_file()


def test_an_interrupted_merge_reruns_from_the_old_manifest(tmp_path, root, monkeypatch):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a1\n", "b.md": "b1\n"}), "1.0.0")
    seed2 = make_seed(tmp_path, "1.1.0", skills={"a.md": "a2\n", "b.md": "b2\n"})
    real = bootstrap._merge_docs

    def crash_after_first(seed_dir, root_, manifest, old_manifest, log):
        (root_ / "registry" / "skills" / "a.md").write_text("a2\n", encoding="utf-8")   # 한 파일을 바꾼 뒤 죽는다
        raise OSError("power cut")

    monkeypatch.setattr(bootstrap, "_merge_docs", crash_after_first)
    with pytest.raises(OSError):
        _ensure(root, seed2, "1.1.0")
    assert json.loads((root / bootstrap.MARKER).read_text(encoding="utf-8"))["app_version"] == "1.0.0"
    monkeypatch.setattr(bootstrap, "_merge_docs", real)
    assert _ensure(root, seed2, "1.1.0")["state"] == "merged"
    assert (root / "registry" / "skills" / "b.md").read_text(encoding="utf-8") == "b2\n"   # 옛 매니페스트로 판정했다
    # 재시도는 첫 시도가 뜬 병합 전 사본을 지킨다 — 반쯤 병합된 뿌리로 덮으면 되돌릴 자리가 사라진다
    assert (root / "backups" / "1.0.0" / "registry" / "skills" / "a.md").read_text(encoding="utf-8") == "a1\n"
    log = (root / "logs" / bootstrap.LOG).read_text(encoding="utf-8")
    assert "update to 1.1.0 failed: OSError: power cut" in log and "kept backups/1.0.0 from an earlier attempt" in log


def test_a_user_saved_structure_is_byte_identical(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    saved = root / "structures" / "mine.json"
    saved.write_bytes(b'{"meta": {"id": "mine"}, "odd":   "spacing"}\r\n')
    _ensure(root, make_seed(tmp_path, "1.1.0", presets={"beta": _preset("beta")}), "1.1.0")
    assert saved.read_bytes() == b'{"meta": {"id": "mine"}, "odd":   "spacing"}\r\n'


def test_user_model_rows_survive(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    rows = json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))
    rows.append(_model("my-local", ["x"], source="user"))
    _write(root / "registry" / "models.json", json.dumps(rows))
    _ensure(root, make_seed(tmp_path, "1.1.0"), "1.1.0")
    assert _models(root)["my-local"]["source"] == "user"


def test_builtin_model_rows_are_updated_and_stay_builtin(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", models=[_model("cc", ["m1"]), _model("old", ["o1"])]), "1.0.0")
    _ensure(root, make_seed(tmp_path, "1.1.0", models=[_model("cc", ["m1", "m3"], tier="frontier"),
                                                      _model("new", ["n1"])]), "1.1.0")
    m = _models(root)
    assert m["cc"]["submodels"] == ["m1", "m3"] and m["cc"]["tier"] == "frontier" and "source" not in m["cc"]
    assert "new" in m and "source" not in m["new"]
    assert "old" in m                                              # 씨앗에서 빠진 내장 행은 남긴다(팀이 가리킬 수 있다)


def test_refreshed_submodels_follow_the_policy(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", models=[_model("ag", ["g1", "g2"])]), "1.0.0")
    rows = json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))
    rows[0]["submodels"] = ["g1", "g2", "g-live"]                # 새로 고침이 더한 이름
    _write(root / "registry" / "models.json", json.dumps(rows))
    seed2 = make_seed(tmp_path, "1.1.0", models=[_model("ag", ["g1", "g3"], retire_after={"g2": "2026-12-01"})])
    _ensure(root, seed2, "1.1.0")
    assert _models(root)["ag"]["submodels"] == ["g1", "g3", "g-live"]   # 옛 씨앗의 g2 는 되살리지 않는다
    # 합친 목록이 목록 불변식에 어긋나면 씨앗 행 그대로 + 경고. 합친 목록은 새 씨앗 목록을 품으므로 어긋남은 드물다 — 여기서는
    # 씨앗 행의 `submodel_efforts` 가 목록 밖 이름을 들게 만들어 그 갈래를 연다(실제 씨앗은 빌더의 검증이 막는다)
    rows = json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))
    rows[0]["submodels"] = ["g1", "g3", "g-live", "g-bad"]
    _write(root / "registry" / "models.json", json.dumps(rows))
    seed3 = make_seed(tmp_path, "1.2.0", models=[_model("ag", ["g1", "g3"], submodel_efforts={"g-zzz": ["low"]})])
    out = _ensure(root, seed3, "1.2.0")
    assert _models(root)["ag"]["submodels"] == ["g1", "g3"]
    assert any("refreshed model list not kept" in w for w in out["warnings"])


def test_a_model_a_refresh_added_keeps_its_id_and_its_name(tmp_path, root):
    """새로 고침이 들인 모델은 CLI 가 받는 ID 와 지금 이름도 업데이트를 넘는다(D814) - 새 판이 아는 이름은 새 판이 말하는 대로다."""
    _ensure(root, make_seed(tmp_path, "1.0.0", models=[_model("ag", ["g1", "g2"])]), "1.0.0")
    rows = json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))
    rows[0].update(submodels=["g1", "g2", "g-live", "g-soon"], submodel_ids={"g1": "id-1-old", "g-live": "id-live", "g-soon": "id-soon-old", "g-gone": "id-gone"},
                   submodel_labels={"g1": "G One, once", "g-live": "G Live", "g-gone": "G Gone"})
    _write(root / "registry" / "models.json", json.dumps(rows))
    _ensure(root, make_seed(tmp_path, "1.1.0", models=[_model("ag", ["g1", "g-soon"], submodel_ids={"g-soon": "id-soon"})]), "1.1.0")
    row = _models(root)["ag"]
    assert row["submodels"] == ["g1", "g-soon", "g-live"]
    assert row["submodel_ids"] == {"g-soon": "id-soon", "g-live": "id-live"} and row["submodel_labels"] == {"g-live": "G Live"}


def test_harness_rows_keep_only_measured_fields(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    doc = json.loads((root / "registry" / "harnesses.json").read_text(encoding="utf-8"))
    doc["harnesses"][0].update(headless=["claude", "-p", "{prompt}"], measured=True, measured_on="2026-10-01",
                               install="hand-edited")
    doc["harnesses"].append({"id": "my-tool", "install": "mine"})
    _write(root / "registry" / "harnesses.json", json.dumps(doc))
    seed2 = make_seed(tmp_path, "1.1.0", harnesses=[{"id": "claude", "install": "npm i @anthropic/claude",
                                                     "yolo": ["--yes"], "headless": None, "measured": False}])
    _ensure(root, seed2, "1.1.0")
    rows = {r["id"]: r for r in json.loads((root / "registry" / "harnesses.json").read_text(encoding="utf-8"))["harnesses"]}
    assert rows["claude"]["headless"] == ["claude", "-p", "{prompt}"] and rows["claude"]["measured"] is True
    assert rows["claude"]["install"] == "npm i @anthropic/claude"    # 큐레이션 칸은 새 씨앗이 이긴다
    assert rows["my-tool"]["install"] == "mine"


def test_a_user_edited_skill_is_kept_with_one_warning(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a1\n"}), "1.0.0")
    (root / "registry" / "skills" / "a.md").write_text("mine\n", encoding="utf-8")
    out = _ensure(root, make_seed(tmp_path, "1.1.0", skills={"a.md": "a2\n"}), "1.1.0")
    assert (root / "registry" / "skills" / "a.md").read_text(encoding="utf-8") == "mine\n"
    assert [w for w in out["warnings"] if "a.md" in w] == [
        "registry/skills/a.md: kept your edited copy; this version ships a changed one"]
    assert "a.md" in (root / "logs" / bootstrap.LOG).read_text(encoding="utf-8")


def test_an_untouched_skill_is_updated(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a1\n"}), "1.0.0")
    out = _ensure(root, make_seed(tmp_path, "1.1.0", skills={"a.md": "a2\n"}), "1.1.0")
    assert (root / "registry" / "skills" / "a.md").read_text(encoding="utf-8") == "a2\n" and out["warnings"] == []


def test_a_skill_missing_from_the_old_manifest_is_kept(tmp_path, root):
    """표식 없는 옛 뿌리(S14 · S15 의 시험 뿌리) — 다른 내용의 스킬은 사용자 것으로 본다."""
    _write(root / "registry" / "skills" / "a.md", "older text\n")
    _ensure(root, make_seed(tmp_path, "1.1.0", skills={"a.md": "a2\n", "new.md": "n\n"}), "1.1.0")
    assert (root / "registry" / "skills" / "a.md").read_text(encoding="utf-8") == "older text\n"
    assert (root / "registry" / "skills" / "new.md").read_text(encoding="utf-8") == "n\n"


def test_a_seed_model_id_colliding_with_a_user_row_keeps_the_user_row(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    rows = json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))
    rows.append(_model("newcomer", ["u1"], source="user"))
    _write(root / "registry" / "models.json", json.dumps(rows))
    out = _ensure(root, make_seed(tmp_path, "1.1.0", models=[_model("cc", ["m1", "m2"]), _model("newcomer", ["s1"])]),
                  "1.1.0")
    assert _models(root)["newcomer"]["submodels"] == ["u1"] and _models(root)["newcomer"]["source"] == "user"
    assert any("newcomer" in w and "kept yours" in w for w in out["warnings"])


def test_removed_registry_seed_files_are_not_deleted(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a\n", "dropped.md": "d\n"}), "1.0.0")
    _ensure(root, make_seed(tmp_path, "1.1.0", skills={"a.md": "a\n"}), "1.1.0")
    assert (root / "registry" / "skills" / "dropped.md").read_text(encoding="utf-8") == "d\n"


def test_runs_tree_hash_is_unchanged(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    _write(root / "runs" / "2026-10-01" / "run_abc" / "run.json", '{"status": "completed", "odd" : 1}\r\n')
    _write(root / "runs" / "2026-10-01" / "run_abc" / "events.ndjson", "{}\n")
    before = _tree_hash(root / "runs")
    _ensure(root, make_seed(tmp_path, "1.1.0", presets={"beta": _preset("beta")}), "1.1.0")
    assert _tree_hash(root / "runs") == before


def test_a_newer_marker_refuses_to_start(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "2.0.0"), "2.0.0")
    before = _tree_hash(root)
    with pytest.raises(bootstrap.RootNewerError) as exc:
        _ensure(root, make_seed(tmp_path, "1.9.9"), "1.9.9")
    assert exc.value.root_version == "2.0.0" and exc.value.app_version == "1.9.9"
    assert bootstrap.root_newer_than(root, "1.9.9") == "2.0.0" and bootstrap.root_newer_than(root, "2.0.0") is None
    assert _tree_hash(root) == before


def test_version_order():
    k = bootstrap.version_key
    assert k("0.10.0") > k("0.9.9")
    assert k("0.3.0-beta.1") < k("0.3.0") < k("0.3.0.post1")      # 시험판을 쓰던 사용자가 정식판으로 올릴 수 있다
    assert k("0.3.0rc1") < k("0.3.0") and k("0.3.0.dev1") < k("0.3.0rc1") < k("0.3.0rc2")
    assert k("v1.2.0") == k("1.2.0") == k("1.2") and k("1.2.0+local") == k("1.2.0")
    assert k("0+unknown") < k("0.0.1") and k("garbage") < k("0+unknown")


def test_a_backup_is_taken_before_merge(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a1\n"}), "1.0.0")
    _write(root / "structures" / "mine.json", json.dumps(_preset("mine")))
    for v in ("1.1.0", "1.2.0", "1.3.0"):
        _ensure(root, make_seed(tmp_path, v, skills={"a.md": f"a-{v}\n"}), v)
    backups = sorted(p.name for p in (root / "backups").iterdir())
    assert backups == ["1.1.0", "1.2.0"]                           # 최근 둘만
    b = root / "backups" / "1.2.0"
    assert (b / "registry" / "skills" / "a.md").read_text(encoding="utf-8") == "a-1.2.0\n"
    assert (b / "registry" / "models.json").is_file() and (b / "structures" / "presets" / "alpha.json").is_file()
    # 병합이 바꾸지 않는 것은 뜨지 않는다 — 저장한 팀 · mcp.json(토큰이 들 수 있다)
    assert not (b / "structures" / "mine.json").exists() and not (b / "registry" / "mcp.json").exists()


def _link(target: Path, at: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(at))
    else:
        at.symlink_to(target, target_is_directory=True)


def _unlink(at: Path) -> None:
    """링크 자체만 지운다 — 대상은 그대로."""
    if os.name == "nt":
        os.rmdir(at)
    else:
        at.unlink()


def test_a_marker_version_that_is_a_path_does_not_touch_the_root(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    _write(root / ".env", "KEY=v\n")
    _write(root / "runs" / "r" / "run.json", "{}\n")
    for bad in ("..", ".", "../x", "CON"):
        marker = json.loads((root / bootstrap.MARKER).read_text(encoding="utf-8"))
        marker["app_version"] = bad
        _write(root / bootstrap.MARKER, json.dumps(marker))
        assert _ensure(root, make_seed(tmp_path, "1.1.0"), "1.1.0")["state"] == "merged"
        assert (root / ".env").is_file() and (root / "runs" / "r" / "run.json").is_file() and (root / "registry").is_dir()
    assert sorted(p.name for p in (root / "backups").iterdir()) == ["unknown"]


def test_a_broken_seed_is_refused_before_anything_is_written(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    before = _tree_hash(root)
    seed2 = make_seed(tmp_path, "1.1.0", presets={"alpha": _preset("alpha", note="v2")})
    (seed2 / "registry" / "skills" / "check.md").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(bootstrap.SeedError, match="does not match its manifest"):
        _ensure(root, seed2, "1.1.0")
    (seed2 / "registry" / "skills" / "check.md").unlink()
    with pytest.raises(bootstrap.SeedError, match="seed file missing"):
        _ensure(root, seed2, "1.1.0")
    assert _tree_hash(root) == before and not (root / "backups").exists()


def test_a_current_root_starts_even_with_a_broken_seed(tmp_path, root):
    seed = make_seed(tmp_path, "1.0.0")
    _ensure(root, seed, "1.0.0")
    (seed / bootstrap.MANIFEST).write_text("not json", encoding="utf-8")
    assert _ensure(root, seed, "1.0.0")["state"] == "current"


def test_a_link_inside_the_root_is_left_alone(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a1\n"}), "1.0.0")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "a.md").write_text("their a\n", encoding="utf-8")
    shutil.rmtree(root / "registry" / "skills")
    _link(elsewhere, root / "registry" / "skills")
    try:
        seed2 = make_seed(tmp_path, "1.1.0", skills={"a.md": "a2\n"}, presets={"beta": _preset("beta")})
        out = _ensure(root, seed2, "1.1.0")
        assert out["state"] == "merged" and (root / "structures" / "presets" / "beta.json").is_file()
        assert (elsewhere / "a.md").read_text(encoding="utf-8") == "their a\n"
        assert any("registry/skills in the data folder is a link or junction" in w for w in out["warnings"])
    finally:
        _unlink(root / "registry" / "skills")


def test_an_unfinished_merge_then_another_version_counts_both_seeds_as_shipped(tmp_path, root, monkeypatch):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a1\n"}, models=[_model("cc", ["m1"])]), "1.0.0")
    seed2 = make_seed(tmp_path, "1.1.0", skills={"a.md": "a2\n"}, models=[_model("cc", ["m1", "m-1.1-only"])])

    def crash(seed_dir, root_, manifest, shipped, log):
        raise OSError("power cut")

    real = bootstrap._merge_docs
    monkeypatch.setattr(bootstrap, "_merge_docs", crash)              # 모델은 1.1.0 으로 바뀐 뒤 죽는다
    with pytest.raises(OSError):
        _ensure(root, seed2, "1.1.0")
    _write(root / "registry" / "skills" / "a.md", "a2\n")             # 1.1.0 이 이미 쓴 문서라 치자(LF 그대로)
    monkeypatch.setattr(bootstrap, "_merge_docs", real)
    seed3 = make_seed(tmp_path, "1.2.0", skills={"a.md": "a3\n"}, models=[_model("cc", ["m1", "m3"])])
    out = _ensure(root, seed3, "1.2.0")
    assert (root / "registry" / "skills" / "a.md").read_text(encoding="utf-8") == "a3\n" and out["warnings"] == []
    assert _models(root)["cc"]["submodels"] == ["m1", "m3"]            # 1.1.0 에만 있던 이름은 되살리지 않는다
    assert "pending" not in json.loads((root / bootstrap.MARKER).read_text(encoding="utf-8"))


def test_a_deleted_shipped_skill_is_not_added_back(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", skills={"a.md": "a1\n", "b.md": "b1\n"}), "1.0.0")
    (root / "registry" / "skills" / "a.md").unlink()
    (root / "registry" / "skills" / "b.md").unlink()
    out = _ensure(root, make_seed(tmp_path, "1.1.0", skills={"a.md": "a1\n", "b.md": "b2\n", "c.md": "c\n"}), "1.1.0")
    assert not (root / "registry" / "skills" / "a.md").exists() and not (root / "registry" / "skills" / "b.md").exists()
    assert (root / "registry" / "skills" / "c.md").read_text(encoding="utf-8") == "c\n"       # 처음 싣는 것은 더한다
    assert [w for w in out["warnings"] if ".md" in w] == [
        "registry/skills/b.md: you deleted it, so this version's changed copy was not added back"]


def test_a_kept_removed_preset_never_overwrites_a_saved_file(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", presets={"alpha": _preset("alpha"), "gone": _preset("gone")}), "1.0.0")
    _write(root / "structures" / "mine.json", json.dumps(_preset("mine", nested="gone")))
    _write(root / "structures" / "gone.json", json.dumps(_preset("something-else")))   # 같은 파일 이름, 다른 팀
    before = (root / "structures" / "gone.json").read_bytes()
    out = _ensure(root, make_seed(tmp_path, "1.1.0", presets={"alpha": _preset("alpha")}), "1.1.0")
    assert (root / "structures" / "gone.json").read_bytes() == before
    assert any("was not kept as a saved team: structures/gone.json already exists" in w for w in out["warnings"])
    assert (root / "backups" / "1.0.0" / "structures" / "presets" / "gone.json").is_file()


def test_a_preset_renamed_in_the_seed_is_not_kept_as_a_saved_copy(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", presets={"alpha": _preset("alpha")}), "1.0.0")
    _write(root / "structures" / "mine.json", json.dumps(_preset("mine", nested="alpha")))
    seed2 = make_seed(tmp_path, "1.1.0", presets={"alpha-v2": _preset("alpha", note="v2")})   # 파일 이름만 바뀐 같은 id
    _ensure(root, seed2, "1.1.0")
    assert not (root / "structures" / "presets" / "alpha.json").exists()
    assert not (root / "structures" / "alpha.json").exists()           # 옛 사본이 새 프리셋을 가리지 않는다


def test_seed_files_are_copied_byte_for_byte(tmp_path, root):
    seed = make_seed(tmp_path, "1.0.0", skills={"crlf.md": "placeholder\n"})
    raw = b"line one\r\nline two\r\n"
    (seed / "registry" / "skills" / "crlf.md").write_bytes(raw)
    manifest = json.loads((seed / bootstrap.MANIFEST).read_text(encoding="utf-8"))
    manifest["files"]["registry/skills/crlf.md"] = hashlib.sha256(raw).hexdigest()
    _write(seed / bootstrap.MANIFEST, json.dumps(manifest))
    _ensure(root, seed, "1.0.0")
    assert (root / "registry" / "skills" / "crlf.md").read_bytes() == raw


def test_a_malformed_marker_manifest_does_not_block_the_update(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    for i, bad in enumerate(("text", ["a"], {"files": ["x"], "models_submodels": ["y"]})):
        marker = json.loads((root / bootstrap.MARKER).read_text(encoding="utf-8"))
        marker["manifest"] = bad
        _write(root / bootstrap.MARKER, json.dumps(marker))
        v = f"1.1.{i}"
        assert _ensure(root, make_seed(tmp_path, v), v)["state"] == "merged"


def test_a_models_file_that_is_not_a_list_is_replaced_with_a_warning(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    _write(root / "registry" / "models.json", json.dumps({"models": [_model("mine", ["x"], source="user")]}))
    out = _ensure(root, make_seed(tmp_path, "1.1.0"), "1.1.0")
    assert "cc" in _models(root) and any("was not a list" in w for w in out["warnings"])
    assert "mine" in (root / "backups" / "1.0.0" / "registry" / "models.json").read_text(encoding="utf-8")


def test_a_harness_command_override_is_carried(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    doc = json.loads((root / "registry" / "harnesses.json").read_text(encoding="utf-8"))
    doc["harnesses"][0]["command_override"] = "C:/tools/claude.exe"
    _write(root / "registry" / "harnesses.json", json.dumps(doc))
    _ensure(root, make_seed(tmp_path, "1.1.0"), "1.1.0")
    rows = json.loads((root / "registry" / "harnesses.json").read_text(encoding="utf-8"))["harnesses"]
    assert rows[0]["command_override"] == "C:/tools/claude.exe"


def test_benchmark_aliases_merge_like_documents(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0", aliases={"aliases": {"a": "x"}}), "1.0.0")
    _write(root / "registry" / "benchmark_aliases.json", json.dumps({"aliases": {"a": "x", "mine": "y"}}) + "\n")
    out = _ensure(root, make_seed(tmp_path, "1.1.0", aliases={"aliases": {"a": "z"}}), "1.1.0")
    assert "mine" in (root / "registry" / "benchmark_aliases.json").read_text(encoding="utf-8")
    assert any("benchmark_aliases.json: kept your edited copy" in w for w in out["warnings"])


def test_a_measured_cap_saved_by_a_person_survives_updates(tmp_path, root, monkeypatch):
    """측정 창의 Save 가 적은 행(D835)은 판을 올려도 남는다 - 출하 표가 그대로인 판에서는 경고도 없고, 바뀐 표를 싣는 판에서도 사람의 표가 이긴다."""
    from backend import spend_gate
    from _spend_helpers import evidence_row, paid_entry

    monkeypatch.setenv("NABLA_ROOT", str(root))
    empty = {"schema": spend_gate.BOUNDS_SCHEMA, "note": "shipped", "rows": []}
    _ensure(root, make_seed(tmp_path, "1.0.0", bounds=empty), "1.0.0")
    row = evidence_row(paid_entry())
    assert spend_gate.save_bound(row) is False and spend_gate.load_bounds() == [row]
    quiet = _ensure(root, make_seed(tmp_path, "1.1.0", bounds=empty), "1.1.0")
    assert quiet["state"] == "merged" and spend_gate.load_bounds() == [row] and not any("spend_bounds" in w for w in quiet["warnings"])
    shipped = {**empty, "rows": [evidence_row(paid_entry("shipped-api"))]}
    loud = _ensure(root, make_seed(tmp_path, "1.2.0", bounds=shipped), "1.2.0")
    assert spend_gate.load_bounds() == [row] and any("spend_bounds.json: kept your edited copy" in w for w in loud["warnings"])


def test_a_checkout_is_never_a_seed_target(tmp_path):
    assert bootstrap.root_problem(bootstrap.CODE_DIR)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert "git checkout" in bootstrap.root_problem(repo)
    assert bootstrap.root_problem(tmp_path / "data") is None


# ── Del 은 새 설치에서만 꺼진 채 시작한다(D581, 옵트인) ─────────────────────────
def _settings_doc(root: Path):
    path = root / "registry" / "settings.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _del_enabled(root: Path) -> bool:
    from backend import storage

    return storage._merge_settings(_settings_doc(root))["design_assistant"]["enabled"]


@needs("backend.del_assistant")         # Del 의 설정 절 - 공개판에는 Del 이 없다(F5, D663)
def test_a_fresh_root_starts_with_del_turned_off_and_code_defaults_for_the_rest(tmp_path, root):
    from backend import storage

    assert _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")["state"] == "seeded"
    assert _settings_doc(root) == bootstrap.FRESH_SETTINGS == {"design_assistant": {"enabled": False}}
    merged = storage._merge_settings(_settings_doc(root))
    assert merged["design_assistant"] == {"enabled": False, "monthly_quota_usd": 20.0, "codex_fallback": False}
    assert merged["usage_poll"] is True and merged["platform_agents"]["del"]["agent_id"] is None


@needs("backend.del_assistant")         # Del 의 설정 절 - 공개판에는 Del 이 없다(F5, D663)
def test_an_installed_root_keeps_del_on_through_an_update(tmp_path, root):
    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    (root / "registry" / "settings.json").write_text(json.dumps({"usage_poll": False}), encoding="utf-8")   # 이 기능 전의 설치
    assert _ensure(root, make_seed(tmp_path, "1.1.0"), "1.1.0")["state"] == "merged"
    assert _settings_doc(root) == {"usage_poll": False} and _del_enabled(root) is True


@needs("backend.del_assistant")         # Del 의 설정 절 - 공개판에는 Del 이 없다(F5, D663)
def test_a_root_from_before_markers_keeps_del_on(tmp_path, root):
    (root / "registry").mkdir(parents=True)
    assert _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")["state"] == "merged"
    assert _settings_doc(root) is None and _del_enabled(root) is True


@needs("backend.del_assistant")         # Del 의 설정 절 - 공개판에는 Del 이 없다(F5, D663)
def test_turning_del_on_in_a_fresh_root_survives_the_next_update(tmp_path, root, monkeypatch):
    from backend import storage

    _ensure(root, make_seed(tmp_path, "1.0.0"), "1.0.0")
    monkeypatch.setattr(storage, "registry_dir", lambda: root / "registry")
    storage.save_app_settings({"design_assistant": {"enabled": True}})
    _ensure(root, make_seed(tmp_path, "1.1.0"), "1.1.0")
    assert _del_enabled(root) is True and _settings_doc(root)["design_assistant"]["monthly_quota_usd"] == 20.0
