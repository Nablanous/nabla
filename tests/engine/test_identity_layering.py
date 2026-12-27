"""정체성은 **한 층에만** 얹는다 — 인격을 하네스에 구운 에이전트에는 안 얹는다.

⚠️ **2026-08-26 에 실제로 난 결함이다.** Del Agent(dsh 의 `cordis` 프리셋으로 구운 것)에게
"무엇을 만들 수 있냐"고 물었더니 *"저는 Nabla(∇)에서 실행되는 어시스턴트입니다"* 라고
답했다. 같은 패치를 `dsh --profile headless --patch …` 로 직접 돌리면 자기가 에이전트를
만드는 물건이라고 답한다 — 차이는 `system_prompt` 로 얹히는 이 문자열 하나뿐이었다.

층이 겹친 것이 원인이다. dsh 에이전트는 인격이 패치의 `system-prompt.persona` 에 구워져
있는데, 그 위에 "누구냐고 물으면 Nabla 로 답하라"를 같은 system 채널로 또 얹으면 나중 것이
이긴다. **사용자가 이름까지 붙여 만든 에이전트가 자기 이름을 못 대면 그 에이전트를 만든
이유가 사라진다.**

반대 방향의 회귀도 같이 잠근다 — 인격이 없는 평범한 모델에서 정체성을 빼면 "누구냐"에
벤더 기본 어시스턴트로 답한다(D28 이전 상태로 되돌아간다).
"""
from __future__ import annotations

import pytest

from backend import identity, roster, storage


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "souls").mkdir()
    (d / "models.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    return d


def _save(reg, aid: str, runtime: str) -> None:
    # `runtime=dsh` 는 `engine.preset`(= dsh 프로파일 이름)이 필수다 — 로스터 스키마가 잡는다.
    engine: dict = {"model_id": aid}
    if runtime == "dsh":
        engine["preset"] = "headless"
    roster.save_agent({
        "id": aid, "name": aid.title(), "description": "test", "runtime": runtime,
        "engine": engine, "harness": {},
        "capabilities": {"agentic": True, "supports_session": False,
                         "workspace": "optional", "permission": "unenforced"},
        "auth": {}, "provenance": {"source": "form"},
    })


def test_a_dsh_agent_keeps_its_own_persona(reg):
    """하네스에 인격이 구워진 에이전트 — 위에 아무것도 안 얹는다."""
    _save(reg, "delp", "dsh")
    assert identity.identity_for("delp") is None


def test_it_accepts_the_model_ref_object_the_graph_actually_carries(reg):
    """⚠️ 그래프의 `node["model"]` 은 **문자열이 아니라** `{"id": …}` 객체다.

    처음에 문자열만 받게 짰다가 조회가 통째로 빗나가 이 함수가 있으나 마나였다 —
    고친 줄 알았는데 Del 이 계속 "Nabla 에서 실행되는 어시스턴트"라고 답했다.
    화면에서는 **아무 일도 안 일어난 것처럼** 보이는 종류의 결함이라 테스트로 잠근다.
    """
    _save(reg, "delp", "dsh")
    assert identity.identity_for({"id": "delp"}) is None
    assert identity.identity_for({"id": "delp", "submodel": "x"}) is None
    # 로스터에 없는 모델은 객체로 와도 정체성을 받는다
    assert identity.identity_for({"id": "claude-code"}) == identity.NABLA_IDENTITY
    # 모양이 깨진 값에 크래시하지 않는다 — 실행 중에 터지면 런이 통째로 죽는다
    assert identity.identity_for({}) == identity.NABLA_IDENTITY
    assert identity.identity_for({"id": None}) == identity.NABLA_IDENTITY


def test_a_plain_cli_agent_still_gets_the_nabla_identity(reg):
    """⚠️ 이쪽까지 빼면 '누구냐'에 벤더 기본 어시스턴트로 답한다 — D28 이전으로 되돌아간다."""
    _save(reg, "codex", "cli")
    assert identity.identity_for("codex") == identity.NABLA_IDENTITY


def test_a_model_with_no_roster_entry_gets_the_nabla_identity(reg):
    """로스터에 없는 평범한 모델이 대부분이다 — 여기가 기본값이라야 한다."""
    assert identity.identity_for("claude-code") == identity.NABLA_IDENTITY


def test_no_model_id_gets_the_nabla_identity(reg):
    """노드에 model 이 없을 수 있다(agent_ref 해소 전). 그때 정체성이 사라지면 안 된다."""
    assert identity.identity_for(None) == identity.NABLA_IDENTITY
    assert identity.identity_for("") == identity.NABLA_IDENTITY


def test_a_broken_roster_file_does_not_strip_the_identity(reg):
    """⚠️ 로스터를 못 읽는 것이 '정체성 없음'으로 번역되면 안 된다 — 조용히 D28 이 풀린다."""
    (reg / "roster" / "broken.json").write_text("{ not json", encoding="utf-8")
    assert identity.identity_for("broken") == identity.NABLA_IDENTITY


def test_the_roster_is_not_read_again_while_the_file_stays(reg, monkeypatch):
    """일꾼이 수백인 스웜은 이 물음을 초당 수백 번 한다(D851) — 방금 읽은 답을 쓰되, 파일이 바뀌거나 생기면 곧바로 다시 읽는다."""
    reads = []
    read = roster.get_agent
    monkeypatch.setattr(roster, "get_agent", lambda aid: reads.append(aid) or read(aid))
    monkeypatch.setattr(identity, "_FRESH_S", 60.0)
    _save(reg, "delp", "dsh")
    reads.clear()
    assert {identity.identity_for("delp") for _ in range(50)} == {None}
    assert {identity.identity_for("later") for _ in range(50)} == {identity.NABLA_IDENTITY}
    assert reads == ["delp", "later"]
    _save(reg, "delp", "cli")
    _save(reg, "later", "dsh")
    reads.clear()
    assert identity.identity_for("delp") == identity.NABLA_IDENTITY
    assert identity.identity_for("later") is None
    assert reads == ["delp", "later"]
    monkeypatch.setattr(identity, "_FRESH_S", 0.0)
    identity.identity_for("delp")
    assert reads == ["delp", "later", "delp"]       # 파일이 그대로여도 오래된 답은 다시 읽는다 — 계정에서 온 에이전트에는 로스터 파일이 없다


def test_the_runner_asks_per_node_not_once(reg):
    """실행기가 노드마다 물어야 한 그래프 안에 dsh 에이전트와 평범한 모델이 섞여도 맞는다."""
    import inspect

    from backend.executor import team_runner

    src = inspect.getsource(team_runner)
    assert ('system_prompt=identity_for(node.get("model"), harness_mode=node.get("harness_mode"))'
            in src), "정체성을 상수로 되돌리면 dsh 에이전트가 다시 자기 이름을 못 댄다"


def test_an_inherited_desktop_agent_keeps_its_own_persona(reg):
    """D111(S8) — 자기 하네스 그대로 도는 데스크탑 비서(hermes `personal` 등)에는 아무것도 안 얹는다.
    상속이 아니면 종전 그대로 정체성을 받는다 — 격리 모드의 D28 은 그대로다."""
    _save(reg, "claude", "cli")
    assert identity.identity_for("claude", harness_mode="inherit") is None
    assert identity.identity_for({"id": "claude"}, harness_mode="inherit") is None
    assert identity.identity_for("claude", harness_mode="isolated") == identity.NABLA_IDENTITY
    assert identity.identity_for("claude", harness_mode=None) == identity.NABLA_IDENTITY
