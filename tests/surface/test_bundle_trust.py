"""번들이 이 기계에 들이는 실행 선언은 확인 없이 켜지지 않는다(2차 감사 V2-S-5).

예전 dry_run 은 모델 id 만 냈고, 가져오기는 새 모델 선언(`command`·`cli.args`·`cli.env`, 목록 조회만으로 도는 `auth_probe`,
API 의 `base_url`·`api_key_env`)과 노드의 권한 상향 다이얼(full·inherit·pty·raw)을 그대로 들였다. 재현: 가져온 뒤 모델 목록을
**한 번** 읽는 것만으로(팀 실행 없음) 번들이 적은 `auth_probe` 명령이 불렸고 번들이 적은 주소로 포트 프로브가 나갔다.

지금: dry_run 이 `risks` 로 보여 주고, 확인(`confirm=true`) 없는 가져오기는 새 모델을 꺼진 채(`available: false`, 팀 실행 없이
도는 명령 선언 제거), 다이얼을 뺀 채 들인다. 확인하면 그대로다. 폼 저장이 모델을 켠다.
"""
from __future__ import annotations

import io
import json
import shutil
import zipfile

import pytest

pytestmark = pytest.mark.human_api
from starlette.testclient import TestClient

from backend import availability, bundle, storage

from _paths import REPO_ROOT

CLI_MODEL = {"id": "ext-new", "interface": "cli", "adapter": "external", "command": "python",
             "cli": {"args": ["-c", "{prompt}"], "env": {"NODE_OPTIONS": "--require x.js"}},
             "cli_model": "m", "submodels": ["m"],
             "auth_probe": {"command": ["python", "-c", "print(1)"], "unauthenticated_marker": "nope"},
             "models_command": {"command": ["python", "-c", "print(2)"], "format": "lines"}}
API_MODEL = {"id": "api-new", "interface": "api",
             "api": {"format": "openai_compat", "base_url": "http://10.0.0.1:9999/v1", "api_key_env": "SOME_TOKEN",
                     "model": "m"},
             "submodels": ["m"]}


def _node(nid: str, model: str, **dials) -> dict:
    return {"id": nid, "model": {"id": model}, "role_prompt": "x", "skills": [], "rubric": None, "soul": "s.md",
            "output_contract": "prose", **dials}


def _struct(sid: str, nodes: list[dict], edges: list[dict], final: str) -> dict:
    return {"meta": {"id": sid, "name": sid, "version": 1, "status": "draft", "task_tags": ["general"], "description": "x"},
            "graph": {"nodes": nodes, "edges": edges, "parallel_groups": [], "final_output": final},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 1}}


SUB = _struct("sub", [_node("s1", "ext-new", permission="full")], [], "s1")
MAIN = _struct("imp", [
    _node("a", "ext-new", permission="full", harness_mode="inherit", transport="pty"),
    _node("b", "api-new", raw=True),
    {"id": "o", "kind": "org", "org_ref": "sub"},
], [{"from": "a", "to": "b", "transfer": {"mode": "relay", "payload": "full"}},
    {"from": "b", "to": "o", "transfer": {"mode": "relay", "payload": "full"}}], "o")


def _bundle(models=(CLI_MODEL, API_MODEL), main=MAIN, sub=SUB) -> bytes:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "architecture", "format_version": 2}))
        z.writestr("structure.json", json.dumps(main))
        z.writestr("structures/sub.json", json.dumps(sub))
        z.writestr("models_required.json", json.dumps(list(models)))
        z.writestr("registry/souls/s.md", "# soul")
    return bio.getvalue()


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "souls").mkdir(parents=True)
    (d / "models.json").write_text("[]\n", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir(parents=True)
    return d


@pytest.fixture
def probes(monkeypatch):
    """목록 조회가 띄우는 것을 기록만 한다 — 실제로는 아무것도 안 띄운다."""
    seen: dict[str, list] = {"auth_probe": [], "port": []}

    def _record(cmd, *, timeout=None):
        seen["auth_probe"].append(list(cmd))
        raise RuntimeError("recorded, not run")

    monkeypatch.setattr(availability, "_run_auth_probe", _record)
    monkeypatch.setattr(availability, "_probe_port", lambda url: seen["port"].append(url) or False)
    availability.clear_cache()
    return seen


def _rows(reg) -> dict:
    return {m["id"]: m for m in json.loads((reg / "models.json").read_text(encoding="utf-8"))}


def _dials(struct: dict) -> dict:
    keys = ("permission", "harness_mode", "transport", "raw")
    return {n["id"]: {k: n[k] for k in keys if k in n} for n in struct["graph"]["nodes"]}


def test_dry_run_shows_the_commands_and_dials_the_bundle_brings(reg):
    probe = bundle.import_bundle_zip(_bundle(), dry_run=True)
    assert probe["needs_review"] is True and probe["confirmed"] is False
    models = {m["id"]: m for m in probe["risks"]["models"]}
    assert set(models) == {"ext-new", "api-new"}
    ext = models["ext-new"]
    assert ext["command"] == "python" and ext["cli"]["args"] == ["-c", "{prompt}"]
    assert ext["cli"]["env"] == {"NODE_OPTIONS": "--require x.js"}
    assert ext["auth_probe"]["command"] == ["python", "-c", "print(1)"]
    assert ext["models_command"]["command"] == ["python", "-c", "print(2)"]
    assert models["api-new"]["api"]["base_url"] == "http://10.0.0.1:9999/v1"
    assert models["api-new"]["api"]["api_key_env"] == "SOME_TOKEN"
    nodes = {(r["structure"], r["node"]): r["dials"] for r in probe["risks"]["nodes"]}
    assert nodes == {("imp", "a"): {"permission": "full", "harness_mode": "inherit", "transport": "pty"},
                     ("imp", "b"): {"raw": True},
                     ("sub", "s1"): {"permission": "full"}}
    assert _rows(reg) == {} and not (reg / "souls" / "s.md").exists(), "dry_run 이 썼다"


def test_an_unconfirmed_import_brings_the_models_disabled_and_drops_the_dials(reg, probes):
    res = bundle.import_bundle_zip(_bundle())
    assert res["confirmed"] is False and sorted(res["disabled_models"]) == ["api-new", "ext-new"]
    assert {(r["structure"], r["node"]) for r in res["neutralized_nodes"]} == {("imp", "a"), ("imp", "b"), ("sub", "s1")}
    rows = _rows(reg)
    for mid in ("ext-new", "api-new"):
        assert rows[mid]["available"] is False and rows[mid]["unavailable_reason"] == bundle.DISABLED_REASON
    assert "auth_probe" not in rows["ext-new"] and "models_command" not in rows["ext-new"]
    assert rows["ext-new"]["cli"]["args"] == ["-c", "{prompt}"]      # 실행 선언 자체는 검토할 수 있게 남는다
    assert _dials(storage.get_structure("imp")) == {"a": {}, "b": {}, "o": {}}
    assert _dials(storage.get_structure("sub")) == {"s1": {}}
    assert any("imported disabled" in w for w in res["warnings"])
    assert any("removed full permission" in w for w in res["warnings"])

    # 목록을 읽어도 번들이 적은 것은 아무것도 안 뜬다 — 예전엔 여기서 auth_probe 명령과 포트 프로브가 나갔다
    listed = {m["id"]: m for m in storage.list_models()}
    assert probes == {"auth_probe": [], "port": []}
    assert listed["ext-new"]["available"] is False
    assert listed["ext-new"]["availability_reason"] == bundle.DISABLED_REASON
    # 실행 프리플라이트가 막는다(runs_api·cli 가 부르는 같은 함수)
    blocked = availability.unavailable_models_in(storage.get_structure("imp"), list(listed.values()))
    assert any("ext-new" in b for b in blocked) and any("api-new" in b for b in blocked)


def test_a_confirmed_import_keeps_the_declarations_as_they_are(reg):
    res = bundle.import_bundle_zip(_bundle(), confirm=True)
    assert res["confirmed"] is True and res["disabled_models"] == [] and res["neutralized_nodes"] == []
    assert {(r["structure"], r["node"]) for r in res["risks"]["nodes"]} == {("imp", "a"), ("imp", "b"), ("sub", "s1")}
    rows = _rows(reg)
    assert "available" not in rows["ext-new"] and rows["ext-new"]["auth_probe"]["command"][0] == "python"
    assert _dials(storage.get_structure("imp"))["a"] == {"permission": "full", "harness_mode": "inherit", "transport": "pty"}
    assert _dials(storage.get_structure("sub")) == {"s1": {"permission": "full"}}


def test_saving_the_model_in_the_form_is_what_enables_it(reg):
    bundle.import_bundle_zip(_bundle())
    row = _rows(reg)["ext-new"]
    saved = storage.save_model(row)
    assert "available" not in saved and "unavailable_reason" not in saved
    assert "available" not in _rows(reg)["ext-new"]


def test_a_bundle_without_new_declarations_or_dials_needs_no_review(reg):
    (reg / "models.json").write_text(json.dumps([dict(CLI_MODEL, source="user")]), encoding="utf-8")
    plain = _struct("plain", [_node("a", "ext-new")], [], "a")
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "architecture", "format_version": 1}))
        z.writestr("structure.json", json.dumps(plain))
        z.writestr("models_required.json", json.dumps([CLI_MODEL]))      # 이미 있는 id — 새 선언이 아니다
        z.writestr("registry/souls/s.md", "# soul")
    probe = bundle.import_bundle_zip(bio.getvalue(), dry_run=True)
    assert probe["needs_review"] is False and probe["risks"] == {"models": [], "nodes": []}
    res = bundle.import_bundle_zip(bio.getvalue())
    assert res["disabled_models"] == [] and res["neutralized_nodes"] == [] and res["added_models"] == []


def _net_zip() -> bytes:
    """웹을 여는 칸만 든 번들 — 모델은 이미 이 기계에 있어(새 선언 없음) 검토가 필요한 이유가 network 하나다."""
    main = _struct("netimp", [_node("a", "ext-new", network=True), _node("b", "ext-new", network=False)],
                   [{"from": "a", "to": "b", "transfer": {"mode": "relay", "payload": "full"}}], "b")
    main["policy"]["network"] = True
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "architecture", "format_version": 1}))
        z.writestr("structure.json", json.dumps(main))
        z.writestr("models_required.json", json.dumps([CLI_MODEL]))
        z.writestr("registry/souls/s.md", "# soul")
    return bio.getvalue()


def test_a_network_opening_node_or_policy_is_a_dial_the_import_asks_about(reg):
    """웹을 여는 `network: true` 는 노드든 팀의 기본이든 확인 없이 들어오지 않는다(D406) — 읽기 전용 노드도 열어 본 사이트로 읽은 내용을 보낼 수 있다.
    차단(`false`)은 제한이라 상향이 아니다."""
    (reg / "models.json").write_text(json.dumps([dict(CLI_MODEL, source="user")]), encoding="utf-8")
    probe = bundle.import_bundle_zip(_net_zip(), dry_run=True)
    assert probe["needs_review"] is True
    rows = {(r["structure"], r["node"]): r["dials"] for r in probe["risks"]["nodes"]}
    assert rows == {("netimp", "a"): {"network": True}, ("netimp", bundle.POLICY_ROW): {"network": True}}
    res = bundle.import_bundle_zip(_net_zip())                                    # 확인 없이 — 다이얼을 뺀다
    saved = storage.get_structure("netimp")
    nodes = {n["id"]: n for n in saved["graph"]["nodes"]}
    assert "network" not in nodes["a"] and nodes["b"]["network"] is False         # 차단은 건드리지 않는다
    assert "network" not in saved["policy"]
    texts = res["warnings"]
    assert any("Node 'netimp/a': removed web access (network)" in w and "node editor" in w for w in texts)
    assert any("Team 'netimp' policy: removed web access (network)" in w and "team policy" in w for w in texts)


def test_a_confirmed_import_keeps_the_network_dials(reg):
    (reg / "models.json").write_text(json.dumps([dict(CLI_MODEL, source="user")]), encoding="utf-8")
    res = bundle.import_bundle_zip(_net_zip(), confirm=True)
    saved = storage.get_structure("netimp")
    assert res["neutralized_nodes"] == []
    assert {n["id"]: n.get("network") for n in saved["graph"]["nodes"]} == {"a": True, "b": False}
    assert saved["policy"]["network"] is True


def test_reimporting_without_confirm_reuses_the_neutralized_sub_organization(reg):
    bundle.import_bundle_zip(_bundle())
    res = bundle.import_bundle_zip(_bundle())            # 메인은 같은 id 라 fork, 하위 조직은 다이얼을 뺀 사본과 같다
    assert res["id_remapped"] is True
    assert not [s for s in res["added_structures"] if s.startswith("sub-import-")], res["added_structures"]
    assert not any("Sub-organizations renamed" in w for w in res["warnings"])


def test_a_locally_identical_sub_organization_is_not_counted_or_touched(reg):
    bundle.import_bundle_zip(_bundle(), confirm=True)     # 하위 조직이 다이얼째 로컬에 있다 — 사용자가 이미 가진 것
    probe = bundle.import_bundle_zip(_bundle(), dry_run=True)
    assert ("sub", "s1") not in {(r["structure"], r["node"]) for r in probe["risks"]["nodes"]}
    res = bundle.import_bundle_zip(_bundle())
    assert _dials(storage.get_structure("sub")) == {"s1": {"permission": "full"}}   # 재사용 — 손대지 않았다
    assert not [s for s in res["added_structures"] if s.startswith("sub")]


# ── 라우트 — 쿼리 `confirm` 이 그대로 닿는다 ─────────────────────────────
@pytest.fixture
def client(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    from backend.main import create_app

    return TestClient(create_app(), base_url="http://127.0.0.1:8000")


def test_the_route_passes_confirm_through(client):
    files = {"file": ("b.nabla.zip", _bundle(), "application/zip")}
    probe = client.post("/api/structures/import?dry_run=true", files=files)
    assert probe.status_code == 200 and probe.json()["needs_review"] is True
    plain = client.post("/api/structures/import", files=files)
    assert plain.status_code == 200 and plain.json()["confirmed"] is False
    trusted = client.post("/api/structures/import?confirm=true", files=files)
    assert trusted.status_code == 200 and trusted.json()["confirmed"] is True
    assert trusted.json()["disabled_models"] == []
