"""dsh 출하 프리셋을 읽어 headless 패치로 번역하는 층 (D96 후속).

⚠️ **dsh 를 실제로 부르지 않는다.** 여기서 재는 것은 "우리가 dsh 의 재료를 제대로 읽고
제대로 번역하나"이고, dsh 가 그것을 어떻게 받아들이는지는 실측으로 따로 확인했다
(2026-08-26, `dsh 0.1.1-rc.2` — 넷을 번역해 부팅시켜 3 OK / 1 FAIL). 테스트가 dsh 를
부르면 이 기계에 그게 깔려 있느냐로 결과가 갈린다.

픽스처는 dsh 가 실제로 출하하는 모양을 그대로 축소한 것이다 — 세 가지 스칼라 문법,
`!!js` 태그, `isolate` 실을 든 그룹. 셋 다 실물에 있고 셋 다 우리를 한 번씩 깨뜨렸다.
"""
from __future__ import annotations

import pytest

from backend import dsh_presets as dp


# ── 픽스처 — 출하본의 모양을 축소해 옮긴 것 ─────────────────────────────
STANDARD = """\
# 주석은 남는다 — dsh 가 쓴 설명을 우리가 지울 이유가 없다.
- id: persona
  name: '@deepseek-ai/dsh-persona'
  config:
    text: >-
      You are a coding agent powered by the {{model}} model.

      Your working directory is {{cwd}}.

- id: tool-bash
  name: '@deepseek-ai/dsh-tool-bash'
  disabled: !!js process.platform === 'win32'

- id: tool-fs
  name: '@deepseek-ai/dsh-tool-fs'

- id: planning
  name: cordis:group
  group: true
  isolate:
    planMode: true
  config:
    - id: plan-mode
      name: '@deepseek-ai/dsh-plan-mode'
      config:
        section: |
          Stay in plan mode.
    - id: tool-ask-user
      name: '@deepseek-ai/dsh-tool-ask-user'
"""

INLINE = """\
- id: persona
  name: '@deepseek-ai/dsh-persona'
  config:
    text: You are a helpful software engineer assistant.
    complete: true
"""

LITERAL = """\
- id: persona
  name: '@deepseek-ai/dsh-persona'
  config:
    text: |-
      Line one.
      Line two.
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """가짜 출하 뿌리. 실제 설치본과 사용자 홈 양쪽에서 떼어 놓는다."""
    r = tmp_path / "agent-presets"
    (r / "standard").mkdir(parents=True)
    (r / "standard" / dp.COMPOSITION_FILE).write_text(STANDARD, encoding="utf-8")
    (r / "standard" / dp.METADATA_FILE).write_text(
        "name: 标准模式\ndescription: full coding agent\norder: 1\n", encoding="utf-8")
    monkeypatch.setenv(dp.SHIPPED_ROOT_ENV, str(r))
    # ⚠️ 사용자 뿌리도 tmp 로 돌린다 — 안 그러면 이 기계의 진짜 `~/.dsh/.agent-presets` 가
    #    목록에 섞여 들어와 테스트가 기계마다 다르게 돈다.
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    return r


# ── 발견 ──────────────────────────────────────────────────────────────
def test_lists_the_shipped_preset_with_its_display_text(root):
    got = {p["id"]: p for p in dp.list_presets()}
    assert set(got) == {"standard"}
    # 표시명은 영어로 갈린다 — dsh 출하본이 중국어를 적기 때문이다(标准模式 …).
    # 원문은 버리지 않는다: 판올림으로 벤더 문구가 바뀌었을 때 대조할 곳이 있어야 한다.
    assert got["standard"]["name"] == "Standard"
    assert got["standard"]["vendor_name"] == "标准模式"
    # ⚠️ description 은 이 픽스처에서 **이미 라틴 문자**라 그대로 산다 — 읽히는 원문은
    #    갈아끼우지 않는 것이 규칙이다(dsh 가 영어로 바꾸면 우리 표가 조용히 물러난다).
    assert got["standard"]["description"] == "full coding agent"
    assert got["standard"]["trust"] == "system"


def test_a_cjk_only_field_with_no_english_entry_falls_back_to_the_id(root, tmp_path):
    """번역을 지어내지 않는다 — 모르는 프리셋의 중국어 이름은 id 로 떨어진다."""
    user = tmp_path / "dsh-home" / ".agent-presets" / "mine"
    user.mkdir(parents=True)
    (user / dp.COMPOSITION_FILE).write_text(INLINE, encoding="utf-8")
    (user / dp.METADATA_FILE).write_text("name: 我的助手", encoding="utf-8")
    got = {p["id"]: p for p in dp.list_presets()}
    assert got["mine"]["name"] == "mine"            # setdefault 가 채운 id
    assert got["mine"]["vendor_name"] == "我的助手"  # 원문은 남아 툴팁이 된다
    assert "description" not in got["mine"]


def test_an_english_name_the_user_wrote_is_left_alone(root, tmp_path):
    """벤더가 읽히면 벤더가 이긴다 — 우리 표가 사용자 작명을 덮으면 안 된다."""
    user = tmp_path / "dsh-home" / ".agent-presets" / "mine"
    user.mkdir(parents=True)
    (user / dp.COMPOSITION_FILE).write_text(INLINE, encoding="utf-8")
    (user / dp.METADATA_FILE).write_text("name: My Helper", encoding="utf-8")
    got = {p["id"]: p for p in dp.list_presets()}
    assert got["mine"]["name"] == "My Helper"


def test_a_directory_whose_name_is_not_a_usable_id_is_skipped(root):
    (root / "Not_An_Id").mkdir()
    (root / "Not_An_Id" / dp.COMPOSITION_FILE).write_text(INLINE, encoding="utf-8")
    assert [p["id"] for p in dp.list_presets()] == ["standard"]


def test_a_broken_preset_is_listed_with_a_reason_not_hidden(root):
    """숨기면 그 자리가 왜 안 되는지 화면에서 설명할 수 없다 — dsh 도 같은 이유로 싣는다."""
    (root / "empty").mkdir()
    (root / "empty" / dp.COMPOSITION_FILE).write_text("# rows 가 없다\n", encoding="utf-8")
    got = {p["id"]: p for p in dp.list_presets()}
    assert "empty" in got
    assert "no named plugin rows" in got["empty"]["broken"]


def test_the_shipped_root_wins_a_duplicate_id(root, tmp_path):
    """dsh 가 그렇게 정했다 — 출하본이 홈의 같은 이름을 가린다. 뒤집으면 답이 갈린다."""
    user = tmp_path / "dsh-home" / ".agent-presets" / "standard"
    user.mkdir(parents=True)
    (user / dp.COMPOSITION_FILE).write_text(INLINE, encoding="utf-8")
    got = {p["id"]: p for p in dp.list_presets()}
    assert got["standard"]["trust"] == "system"


def test_an_unmeasured_preset_is_unknown_not_ok(root, tmp_path):
    """안 재 본 것을 `ok` 로 두면 화면이 거짓말을 한다."""
    user = tmp_path / "dsh-home" / ".agent-presets" / "mine"
    user.mkdir(parents=True)
    (user / dp.COMPOSITION_FILE).write_text(INLINE, encoding="utf-8")
    got = {p["id"]: p for p in dp.list_presets()}
    assert got["mine"]["headless"]["status"] == "unknown"
    assert got["standard"]["headless"]["status"] == "ok"


# ── 행 추출 ───────────────────────────────────────────────────────────
def test_groups_are_flattened_because_headless_already_holds_them_flat(root):
    rows = {r["id"]: r for r in dp.rows_of(STANDARD)}
    assert set(rows) == {"persona", "tool-bash", "tool-fs", "plan-mode", "tool-ask-user"}
    # 그룹 껍데기는 행이 아니다 — 넣으면 같은 플러그인이 두 번 실린다
    assert "planning" not in rows
    assert rows["plan-mode"]["from_group"] == "planning"
    assert rows["tool-fs"]["from_group"] is None


def test_a_flattened_child_keeps_its_own_body_dedented(root):
    rows = {r["id"]: r for r in dp.rows_of(STANDARD)}
    text = "\n".join(rows["plan-mode"]["lines"])
    assert text.startswith("- id: plan-mode")
    assert "  name: '@deepseek-ai/dsh-plan-mode'" in text
    assert "      Stay in plan mode." in text


def test_the_js_tag_survives_verbatim(root):
    """`!!js` 를 우리가 해석하면 안 된다 — 호스트가 정하는 값이다."""
    rows = {r["id"]: r for r in dp.rows_of(STANDARD)}
    assert any("!!js process.platform === 'win32'" in ln for ln in rows["tool-bash"]["lines"])


# ── persona — 세 가지 스칼라 문법 ──────────────────────────────────────
def test_folded_scalar_joins_lines_and_keeps_paragraphs(root):
    tr = dp.translate("standard", set())
    assert tr["persona"] == ("You are a coding agent powered by the {{model}} model.\n\n"
                            "Your working directory is {{cwd}}.")


def test_inline_scalar_is_read_too(root):
    """minimal 이 이 문법을 쓴다 — 못 읽으면 그 프리셋의 인격이 조용히 사라진다."""
    (root / "inline").mkdir()
    (root / "inline" / dp.COMPOSITION_FILE).write_text(INLINE, encoding="utf-8")
    assert dp.translate("inline", set())["persona"] == \
        "You are a helpful software engineer assistant."


def test_literal_scalar_keeps_its_line_breaks(root):
    """cordis 가 이 문법을 쓴다."""
    (root / "lit").mkdir()
    (root / "lit" / dp.COMPOSITION_FILE).write_text(LITERAL, encoding="utf-8")
    assert dp.translate("lit", set())["persona"] == "Line one.\nLine two."


def test_persona_never_becomes_a_plugin_row(root):
    """headless 에 `persona` 행이 없다 — `system-prompt.config.persona` 가 그 자리다."""
    tr = dp.translate("standard", {"tool-bash", "tool-fs"})
    assert dp.PERSONA_ROW_ID not in {o["id"] for o in tr["overrides"]}
    assert dp.PERSONA_ROW_ID not in {i["id"] for i in tr["inserts"]}
    assert tr["persona"]


# ── 번역 ──────────────────────────────────────────────────────────────
def test_known_ids_become_overrides_and_unknown_ones_become_inserts(root):
    tr = dp.translate("standard", {"tool-bash", "tool-fs", "plan-mode"})
    assert {i["id"] for i in tr["inserts"]} == {"tool-ask-user"}
    # tool-fs 는 몸통이 `name:` 뿐이라 덮을 것이 없다 — 오버라이드로도 안 나온다
    assert {o["id"] for o in tr["overrides"]} == {"tool-bash", "plan-mode"}


def test_an_override_never_carries_name(root):
    """⚠️ 이름이 한 글자라도 다르면 dsh 가 그 행을 통째로 건너뛰고 경고만 낸다 —
    조용히 안 먹는 패치가 되는 것이 가장 나쁜 결과다."""
    tr = dp.translate("standard", {"tool-bash", "plan-mode"})
    body = "\n".join(dp.patch_lines(tr))
    head, _, rest = body.partition("# ── standard 프리셋에서 가져온 새 행 ──")
    assert "name:" not in head, head
    # 반대로 insert 쪽에는 반드시 있어야 한다 — 없으면 dsh 가 무엇을 실을지 모른다
    assert "name:" in rest


def test_a_row_that_cannot_activate_alone_brings_its_companion(root):
    """`tool-cordis` 는 `dynamicCordisRunner`·`cordisInspect` 를 기다린다 (2026-08-26 실측:
    동반 행 없이 넣으면 `1 entry did not activate` 로 부팅이 깨졌다)."""
    (root / "c").mkdir()
    (root / "c" / dp.COMPOSITION_FILE).write_text(
        "- id: tool-cordis\n  name: '@deepseek-ai/dsh-tool-cordis'\n", encoding="utf-8")
    tr = dp.translate("c", set())
    assert {i["id"] for i in tr["inserts"]} == {"tool-cordis", "cordis-host-runner"}
    assert any("does not activate without it" in n for n in tr["notes"])


def test_the_companion_is_not_added_twice(root):
    (root / "c").mkdir()
    (root / "c" / dp.COMPOSITION_FILE).write_text(
        "- id: tool-cordis\n  name: '@deepseek-ai/dsh-tool-cordis'\n", encoding="utf-8")
    tr = dp.translate("c", {"cordis-host-runner"})
    assert {i["id"] for i in tr["inserts"]} == {"tool-cordis"}
    assert tr["notes"] == []


def test_translating_an_unknown_preset_raises(root):
    with pytest.raises(KeyError):
        dp.translate("nope", set())


# ── 원문과 경로 경계(D117) ─────────────────────────────────────────────
# 프리셋 id 는 `POST /api/registry/harness` 의 `spec.preset` 으로 들어와 `translate` → `read_composition` 에 닿는다
# (id 를 직접 받던 `GET /api/registry/harness/presets/{preset_id}` 는 없어졌다).
CANARY = "canary-not-a-real-secret"


def test_read_composition_returns_the_stored_text_verbatim(root):
    """주석 한 줄까지 그대로다 — 번역은 이 원문에서 시작한다. 고쳐 읽으면 dsh 가 쓴 것과 갈린다."""
    assert dp.read_composition("standard") == STANDARD


@pytest.mark.parametrize("pid", ["..", "..\\..", "../outside", "..\\outside"])
def test_a_preset_id_cannot_leave_the_preset_roots(root, tmp_path, pid):
    """뿌리 밖에 합성 파일이 있어도 "없는 프리셋"(KeyError)이다 — 읽어 내면 그 줄이 패치에 실린다.

    두 뿌리(출하본 `agent-presets`, 사용자 `dsh-home/.agent-presets`)의 바깥 모두에 합성 파일을 둔다 — 경계가 없으면
    `..` · `../outside` 는 출하본 뿌리에서, `..\\..` 는 사용자 뿌리에서 그 파일을 읽어 낸다(Windows).
    """
    body = f"- id: persona\n  name: '@deepseek-ai/dsh-persona'\n  config:\n    text: {CANARY}\n"
    (tmp_path / "dsh-home" / ".agent-presets").mkdir(parents=True)
    (tmp_path / dp.COMPOSITION_FILE).write_text(body, encoding="utf-8")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / dp.COMPOSITION_FILE).write_text(body, encoding="utf-8")
    with pytest.raises(KeyError):
        dp.read_composition(pid)
    with pytest.raises(KeyError):
        dp.translate(pid, set())


# ── 부팅 검사 ─────────────────────────────────────────────────────────
def test_verify_says_so_when_dsh_is_absent(root, monkeypatch, tmp_path):
    """⚠️ dsh 가 없을 때 예외를 내면 '미설치'가 '크래시'가 된다."""
    monkeypatch.setattr(dp, "_dsh_exe", lambda: None)
    out = dp.verify(tmp_path / "x.yml")
    assert out["ok"] is False and "PATH" in out["reason"]


def test_a_dsh_timeout_keeps_command_arguments_out_of_both_responses(monkeypatch, tmp_path):
    import subprocess

    from backend import harness
    from backend.executor.adapters import cli_common

    def timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(cli_common, "run_sync", timeout)
    monkeypatch.setattr(dp, "_dsh_exe", lambda: "private-path")
    monkeypatch.setattr(harness, "dsh_path", lambda: "private-path")
    monkeypatch.setattr(harness, "_STACK_CACHE", {})
    verified = dp.verify(tmp_path / "x.yml", task="private-task")
    stack = harness.plugin_stack()
    assert not verified["ok"] and not stack["available"] and verified["code"] is None
    assert verified["reason"] == stack["reason"] and "time" in verified["reason"] and "private" not in verified["reason"]
