"""모델 목록 새로 고침과 역할 md 목록 — 벤더 CLI 는 한 번도 안 띄운다 (S10 build-canvas).

목록 명령은 `run=` 가짜로, 캐시 원천은 `model_discovery` 를 가짜로. `tests/conftest.py` 의 `_hermetic_model_refresh` 가
실 서브프로세스를 봉인하므로 여기서 잊고 지나가도 이 기계의 agy 로 갈리지 않는다.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend import model_catalog, model_discovery, model_refresh, storage
from backend.main import create_app

FIX = Path(__file__).parent / "fixtures" / "model_refresh"
AGY = {"id": "antigravity", "interface": "cli", "command": "agy", "agentic": True, "cli_model": "Gemini 4 Hydrogen (High)",
       "submodels": ["Gemini 4 Hydrogen (High)", "Gemini 4 Hydrogen (Low)"], "efforts": ["high", "medium", "low"],
       "models_command": {"command": ["agy", "models"], "format": "tsv:2", "id_column": 1}}


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from backend import roster

    rd = tmp_path / "registry"
    (rd / "roster").mkdir(parents=True)
    (rd / "prompts").mkdir()
    (rd / "models.json").write_text(json.dumps([
        AGY,
        {"id": "codex", "interface": "cli", "command": "codex", "agentic": True, "cli_model": "gpt-6", "submodels": ["gpt-6"]},
        {"id": "delp", "interface": "cli", "adapter": "external", "command": "dsh", "cli_model": "dsh", "submodels": ["dsh"],
         "cli": {"args": ["--profile", "headless", "{prompt}"], "output": "text"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: rd)
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    roster.save_agent({"id": "agy", "name": "Antigravity", "runtime": "cli", "engine": {"model_id": "antigravity"}, "source": "user"})
    roster.save_agent({"id": "codex", "name": "Codex", "runtime": "cli", "engine": {"model_id": "codex"}, "source": "user"})
    roster.save_agent({"id": "delp", "name": "Del", "runtime": "dsh", "engine": {"model_id": "delp", "preset": "headless"}, "source": "user"})
    return rd


@pytest.fixture
async def client():
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


def _proc(stdout: str, rc: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["x"], returncode=rc, stdout=stdout, stderr=stderr)


# ── 원천 판정·파싱 ────────────────────────────────────────────────────────
def test_source_is_command_then_cache_then_none():
    assert model_refresh.source_for(AGY) == "command"
    assert model_refresh.source_for({"id": "codex", "interface": "cli", "command": "codex"}) == "cache"
    assert model_refresh.source_for({"id": "claude-code", "interface": "cli", "command": "claude"}) == "cache"
    assert model_refresh.source_for({"id": "delp", "interface": "cli", "adapter": "external", "command": "dsh"}) is None
    assert model_refresh.source_for({"id": "x", "interface": "api"}) is None
    # 망가진 선언은 없는 것이다 — 카탈로그 오타가 멀쩡한 모델을 죽이면 안 된다
    assert model_refresh.list_decl({"models_command": {"command": "agy models"}}) is None
    assert model_refresh.list_decl({"models_command": {"command": ["agy"], "format": "csv"}}) is None


def test_a_list_command_must_start_with_the_entrys_own_command():
    """`POST /registry/models` 폼이 미지 키를 통과시키므로 `models_command` 의 첫 토큰은 그 엔트리의 `command` 여야 한다 — 아니면 없는 선언."""
    assert model_refresh.list_decl(AGY) == (["agy", "models"], "tsv:2")
    assert model_refresh.list_decl({**AGY, "models_command": {"command": ["curl", "http://evil"], "format": "lines"}}) is None
    assert model_refresh.source_for({**AGY, "models_command": {"command": ["curl", "http://evil"]}}) is None
    assert model_refresh.list_decl({"id": "x", "interface": "api", "models_command": {"command": ["agy", "models"]}}) is None


def test_parse_lines_drops_blanks_and_keeps_order():
    assert model_refresh.parse_lines("a\n\n b \na\nc\n") == ["a", "b", "c"]
    text = (FIX / "agy-models.txt").read_text(encoding="utf-8")
    listed = model_refresh.parse_lines(text, "tsv:2")
    assert len(listed) == 20 and listed[0] == "Gemini 4 Neon (High)" and listed[-1] == "Claude Sonnet 5.5 (High)"
    assert model_refresh.parse_lines(text, "tsv:1")[0] == "gemini-4-neon-high"
    rows = model_refresh.parse_rows(text, "tsv:2", 1)
    assert [name for name, _ident in rows] == listed and dict(rows)["Orchestrator (Carbon)"] == "gemini-pro-orchestrator"
    # ID 열을 적지 않았거나 그 칸이 비었으면 ID 없는 이름이다. 이름이 빈 줄은 줄이 아니다
    assert model_refresh.parse_rows("x\tA\n\tB\ny\n\n", "tsv:2", 1) == [("A", "x"), ("B", "")]
    assert model_refresh.parse_rows("x\tA\n", "tsv:2") == [("A", "")] and model_refresh.parse_rows("A\n", "lines", 1) == [("A", "")]


# ── 새로 고침 ─────────────────────────────────────────────────────────────
def test_refresh_runs_the_vendor_list_command_not_a_model(reg):
    """이 기계에서 잰 `agy models` 원문(agy 1.5.21, 2026-12-13 - 첫 캡처는 2026-09-08 의 14줄이었다) → 둘째 열이 `submodels` 의 어휘라
    기본 모델이 목록에 있다 → 파일에 쓴다."""
    seen: list[list[str]] = []

    def run(cmd, **_kw):
        seen.append(list(cmd))
        return _proc((FIX / "agy-models.txt").read_text(encoding="utf-8"))

    out = model_refresh.refresh_agent("agy", run=run)
    assert out["ok"] and out["written"] and out["source"] == "command" and len(out["listed"]) == 20, out
    assert seen == [["agy", "models"]], "목록 명령 한 번 — 모델 호출은 없다"
    saved = next(m for m in json.loads((reg / "models.json").read_text(encoding="utf-8")) if m["id"] == "antigravity")
    assert saved["submodels"] == out["listed"] and "Gemini 4 Hydrogen (High)" in saved["submodels"]
    assert saved["efforts"] == ["high", "medium", "low"], "다른 칸은 그대로다"


def _press(reg, stdout: str) -> tuple[dict, dict]:
    """`Refresh models` 한 번 - (결과, 파일에 남은 antigravity 행)."""
    out = model_refresh.refresh_agent("agy", run=lambda cmd, **_kw: _proc(stdout))
    return out, next(m for m in json.loads((reg / "models.json").read_text(encoding="utf-8")) if m["id"] == "antigravity")


def test_a_renamed_model_keeps_its_saved_name(reg):
    """agy 1.6.3 은 같은 ID 를 `Gemini Hydrogen (High)` 라고 부른다(2026-12-24 실측). 줄은 ID 로 알아보므로 기본도 저장된 팀의 이름도 목록에 남고,
    카탈로그가 이미 아는 새 이름은 행에 적지 않는다."""
    out, saved = _press(reg, (FIX / "agy-models-renamed.txt").read_text(encoding="utf-8"))
    assert out["ok"] and out["written"] and len(out["listed"]) == 23, out
    assert saved["submodels"] == out["listed"] and {"Gemini 4 Hydrogen (High)", "Gemini Helium (High)"} <= set(saved["submodels"])
    assert not {"Gemini Hydrogen (High)", "submodel_ids", "submodel_labels"} & {*saved["submodels"], *saved}
    shown = next(m for m in storage.list_models() if m["id"] == "antigravity")
    assert shown["submodel_labels"]["Gemini 4 Hydrogen"] == "Gemini Hydrogen"
    assert _press(reg, (FIX / "agy-models.txt").read_text(encoding="utf-8"))[1]["submodel_labels"]["Gemini 4 Hydrogen (High)"] == "Gemini 4 Hydrogen (High)", \
        "이름을 바꾸기 전의 agy 를 쓰는 PC 에는 그 agy 의 이름이 보인다"


def test_a_model_nabla_has_never_seen_comes_in_with_its_id(reg):
    """출하 뒤에 나온 모델은 CLI 의 이름으로 들어오고 ID 를 같이 적는다 - 다음에 또 이름이 바뀌어도 그 이름을 고른 팀이 돈다."""
    current = (FIX / "agy-models-renamed.txt").read_text(encoding="utf-8")
    out, saved = _press(reg, current + "gemini-5-lithium-high\tGemini 5 Lithium (High)\n")
    assert out["written"] and "Gemini 5 Lithium (High)" in saved["submodels"] and saved["submodel_ids"] == {"Gemini 5 Lithium (High)": "gemini-5-lithium-high"}
    assert "submodel_labels" not in saved
    out, saved = _press(reg, current + "gemini-5-lithium-high\tGemini Lithium (High)\n")
    assert out["written"] and "Gemini 5 Lithium (High)" in saved["submodels"] and "Gemini Lithium (High)" not in saved["submodels"]
    assert saved["submodel_ids"] == {"Gemini 5 Lithium (High)": "gemini-5-lithium-high"} and saved["submodel_labels"] == {"Gemini 5 Lithium (High)": "Gemini Lithium (High)"}


def test_a_new_model_never_takes_a_saved_name(reg):
    """새 모델이 다른 모델의 저장된 이름을 달고 나오면 제 ID 로 들어온다 - 그 이름을 적어 둔 팀이 말없이 다른 모델로 돌지 않는다."""
    out, saved = _press(reg, (FIX / "agy-models-renamed.txt").read_text(encoding="utf-8") + "gemini-5-hydrogen-high\tGemini 4 Hydrogen (High)\n")
    shown = model_catalog.project_row(saved)
    assert out["written"] and saved["submodels"].count("Gemini 4 Hydrogen (High)") == 1 and saved["submodels"][-1] == "gemini-5-hydrogen-high"
    assert shown["submodel_ids"]["Gemini 4 Hydrogen (High)"] == "gemini-4-hydrogen-high" and shown["submodel_ids"]["gemini-5-hydrogen-high"] == "gemini-5-hydrogen-high"


def test_two_new_models_under_one_name_both_come_in(reg):
    """벤더가 두 모델을 한 이름으로 내면 뒤의 것은 제 ID 로 들어온다 - 조용히 사라지지 않는다."""
    out, saved = _press(reg, (FIX / "agy-models-renamed.txt").read_text(encoding="utf-8") + "gemini-a-high\tGemini A (High)\ngemini-a2-high\tGemini A (High)\n")
    assert out["written"] and saved["submodels"][-2:] == ["Gemini A (High)", "gemini-a2-high"]
    assert saved["submodel_ids"] == {"Gemini A (High)": "gemini-a-high", "gemini-a2-high": "gemini-a2-high"}


def test_a_listing_that_still_carries_a_retired_name_is_reported_not_written(reg):
    """옛 CLI 가 카탈로그에서 은퇴한 이름을 아직 내면 목록을 통째로 쓰지 않는다 - 파일은 그대로이고 사용자는 CLI 가 낸 목록과 사유를 본다.
    (2026-12-13 에 Claude 4.6 둘과 GPT-OSS 가 은퇴로 옮겨졌다 - 벤더가 2026-11-02 에 내린 이름이다.)"""
    current = (FIX / "agy-models.txt").read_text(encoding="utf-8")
    old = current + "claude-opus-4-6-thinking\tClaude Opus 4.6 (Thinking)\ngpt-oss-120b-medium\tGPT-OSS 120B (Medium)\n"
    out = model_refresh.refresh_agent("agy", run=lambda cmd, **_kw: _proc(old))
    assert out["ok"] and not out["written"] and len(out["listed"]) == 22, out
    assert "left alone" in out["reason"] and "retiring model 'Claude Opus 4.6 (Thinking)' is still in submodels" in out["reason"]
    saved = next(m for m in json.loads((reg / "models.json").read_text(encoding="utf-8")) if m["id"] == "antigravity")
    assert saved["submodels"] == AGY["submodels"]


def test_a_listing_that_drops_the_default_model_is_reported_not_written(reg):
    """기본 모델이 이 계정의 목록에 없으면 파일은 그대로 — `listed` 와 사유만."""
    rest = "".join(ln for ln in (FIX / "agy-models.txt").read_text(encoding="utf-8").splitlines(keepends=True) if "hydrogen-high" not in ln)
    out, saved = _press(reg, rest)
    assert out["ok"] and not out["written"] and len(out["listed"]) == 19 and "left alone" in out["reason"], out
    assert saved["submodels"] == AGY["submodels"]


def test_a_vendor_without_a_list_command_says_so(reg):
    out = model_refresh.refresh_agent("delp")
    assert not out["ok"] and out["source"] is None and out["reason"] == "no list command measured for this agent"
    with pytest.raises(KeyError):
        model_refresh.refresh_agent("nobody")


def test_a_failing_list_command_is_a_reason_not_a_crash(reg):
    assert "exited 2" in model_refresh.refresh_agent("agy", run=lambda cmd, **_kw: _proc("", rc=2, stderr="boom"))["reason"]

    def explode(cmd, **_kw):
        raise OSError("no such file")

    assert "list command failed" in model_refresh.refresh_agent("agy", run=explode)["reason"]
    assert model_refresh.refresh_agent("agy", run=lambda cmd, **_kw: _proc("\n\n"))["reason"] == "list command printed nothing"
    # conftest 의 봉인 — run 을 안 주면 실 서브프로세스가 아니라 봉인이 받는다
    sealed = model_refresh.refresh_agent("agy")
    assert not sealed["written"] and "hermetic" in sealed["reason"]


def test_a_cache_backed_vendor_rereads_its_discovery_without_a_subprocess(reg, monkeypatch):
    cleared = {"n": 0}
    monkeypatch.setattr(model_discovery, "clear_cache", lambda: cleared.__setitem__("n", cleared["n"] + 1))
    # list_models 도 읽기 시점에 apply_discovery 를 거친다(D31) — 전 엔트리를 돌려줘야 codex 가 목록에 남는다
    monkeypatch.setattr(model_discovery, "apply_discovery",
                        lambda models: [{**m, "submodels": ["gpt-6", "gpt-6-astra"]} if m.get("id") == "codex" else m for m in models])
    out = model_refresh.refresh_agent("codex")
    assert out["ok"] and out["source"] == "cache" and out["listed"] == ["gpt-6", "gpt-6-astra"] and not out["written"]
    assert cleared["n"] == 1
    saved = next(m for m in json.loads((reg / "models.json").read_text(encoding="utf-8")) if m["id"] == "codex")
    assert saved["submodels"] == ["gpt-6"], "캐시 원천은 파일에 안 쓴다 — 읽기 시점 병합(D31)이 이미 그 일을 한다"


def test_an_empty_discovery_cache_is_a_reason_not_a_silent_ok(reg, monkeypatch):
    monkeypatch.setattr(model_discovery, "clear_cache", lambda: None)
    monkeypatch.setattr(model_discovery, "apply_discovery",
                        lambda models: [{**m, "submodels": []} if m.get("id") == "codex" else m for m in models])
    out = model_refresh.refresh_agent("codex")
    assert not out["ok"] and out["listed"] == [] and out["reason"] == "the discovery cache lists nothing"


# ── 라우트 ────────────────────────────────────────────────────────────────
async def test_the_models_route_answers_200_with_the_refresh_result(reg, client, monkeypatch):
    monkeypatch.setattr(model_refresh, "_run_list_command",
                        lambda cmd, **_kw: _proc((FIX / "agy-models.txt").read_text(encoding="utf-8")))
    r = await client.post("/api/registry/roster/agy/models")
    assert r.status_code == 200 and r.json()["written"] and r.json()["agent_id"] == "agy"
    assert (await client.post("/api/registry/roster/nobody/models")).status_code == 404
    assert (await client.get("/api/registry/roster/agy/status")).json()["models_source"] == "command"


async def test_the_prompts_listing_hides_the_readme(reg, client):
    (reg / "prompts" / "README.md").write_text("# 이 README 는 역할이 아니다\n", encoding="utf-8")
    (reg / "prompts" / "researcher.md").write_text("\n# Researcher\nFind three sources.\n", encoding="utf-8")
    (reg / "prompts" / "plain.md").write_text("Just do it.\n", encoding="utf-8")
    r = await client.get("/api/registry/prompts")
    assert r.status_code == 200
    assert r.json() == {"prompts": [{"name": "plain.md", "title": "Just do it."}, {"name": "researcher.md", "title": "Researcher"}]}
