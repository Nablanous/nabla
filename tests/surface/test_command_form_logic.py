"""Create agent › Command-line agent 폼의 순수 판정 - `frontend/src/lib/commandForm.js` 를 node 로 불러 잰다(UI5).

핵심은 "How to send the prompt" 가 저장되는 선언을 바꾸지 않는다는 것이다: 프리셋을 그대로 읽으면(`promptMode`) 같은 선언으로 돌아오고,
방식을 바꿔도 `cli.args` 만 고쳐진다. 바뀐 선언은 백엔드의 등록 검증(`storage.validate_model_entry`)을 그대로 지난다.
오류가 가리키는 칸은 서버가 실제로 내는 글로 잰다 - 서버 문구가 바뀌면 이 시험이 빨개져 폼의 짐작도 같이 고치게 한다.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess

import pytest

from backend import storage

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "commandForm.js"

# 이름이 함수면 부르고, 값이면(CLI_PRESETS) 그대로 돌려준다
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => {
  const v = mod[fn]
  const r = typeof v === 'function' ? v(...args) : (v instanceof Set ? [...v] : v)
  return r ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    runner = tmp_path / "command-form.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def presets(tmp_path_factory):
    (value,) = _js(tmp_path_factory.mktemp("command-form"), ("CLI_PRESETS", []))
    return {k: v["entry"] for k, v in value.items()}


def _filled(entry, **over):
    """id · 명령을 채운 사본 - 사람이 폼에서 채우는 두 칸이다."""
    out = copy.deepcopy(entry)
    out["id"] = over.pop("id", "my-agent")
    out["command"] = over.pop("command", "my-cli")
    out.update(over)
    return out


def _apply(tmp_path, entry, mode, flag="", current=None):
    args = [entry, mode, flag] if current is None else [entry, mode, flag, current]
    return _js(tmp_path, ("applyPromptMode", args))[0]


def test_the_four_presets_are_the_ones_the_form_always_had(presets):
    assert list(presets) == ["hermes", "openclaw", "custom", "acp"]
    assert presets["hermes"]["cli"]["args"] == ["-z", "{prompt}"] and presets["hermes"]["id"] == "hermes"
    assert presets["openclaw"]["cli"]["args"] == ["agent", "--agent", "main", "--json", "--message", "{prompt}"]
    assert presets["custom"]["cli"] == {"args": ["{prompt}"], "output": "text"} and presets["custom"]["adapter"] == "external"
    assert presets["acp"]["acp"] == {"args": ["acp"]} and presets["acp"]["adapter"] == "acp" and "cli" not in presets["acp"]


def test_every_preset_reads_back_as_the_way_it_sends_the_prompt(tmp_path, presets):
    modes = _js(tmp_path, *[("promptMode", [presets[k]]) for k in ("hermes", "openclaw", "custom", "acp")])
    flags = _js(tmp_path, *[("flagOf", [presets[k]]) for k in ("hermes", "openclaw", "custom", "acp")])
    assert modes == ["flag", "flag", "last", "acp"]
    assert flags == ["-z", "--message", "", ""]


@pytest.mark.parametrize("key", ["hermes", "openclaw", "custom", "acp"])
def test_choosing_the_way_a_preset_already_has_saves_exactly_the_same_declaration(tmp_path, presets, key):
    entry = _filled(presets[key])
    (mode,) = _js(tmp_path, ("promptMode", [entry]))
    (flag,) = _js(tmp_path, ("flagOf", [entry]))
    assert _apply(tmp_path, entry, mode, flag) == entry


def test_switching_to_a_flag_or_the_last_argument_edits_only_the_arguments(tmp_path, presets):
    custom = _filled(presets["custom"])
    flagged = _apply(tmp_path, custom, "flag", "-p")
    assert flagged["cli"]["args"] == ["-p", "{prompt}"]
    assert {k: v for k, v in flagged.items() if k != "cli"} == {k: v for k, v in custom.items() if k != "cli"}
    assert flagged["cli"]["output"] == "text"
    # 그 글자를 그대로 두고 방식만 되돌리면 처음으로 돌아온다
    assert _apply(tmp_path, flagged, "last", "") == custom
    # 다른 인자 · 세션 인자 · 효과 인자는 건드리지 않는다
    hermes = _filled(presets["hermes"])
    last = _apply(tmp_path, hermes, "last")
    assert last["cli"]["args"] == ["{prompt}"]
    assert last["cli"]["session_args"] == ["--resume", "{session}"] and last["supports_session"] is True
    claw = _filled(presets["openclaw"])
    claw_last = _apply(tmp_path, claw, "last")
    assert claw_last["cli"]["args"] == ["agent", "--agent", "main", "--json", "{prompt}"]
    assert claw_last["cli"]["effort_args"] == ["--thinking", "{effort}"] and claw_last["cli"]["output"] == "json"


def test_the_chosen_way_decides_what_gets_stripped_not_how_the_arguments_look(tmp_path, presets):
    """`--json {prompt}` 는 두 방식이 같은 모양이다 - 선언만 보면 `--json` 이 플래그인지 그냥 인자인지 모른다. 사람이 고른 방식을 알려 줘야 한다."""
    claw = _filled(presets["openclaw"])
    claw_last = _apply(tmp_path, claw, "last")
    (reading,) = _js(tmp_path, ("promptMode", [claw_last]))
    assert reading == "flag"                                      # 선언만 읽으면 플래그 방식으로 읽힌다 - 이것이 한계다
    (flag,) = _js(tmp_path, ("flagOf", [claw_last]))
    assert flag == "--json"
    # 사람이 고른 방식(`last`)을 알려 주면 `--json` 은 그대로 있고, 다시 플래그를 고르면 처음 선언으로 돌아온다
    back = _apply(tmp_path, claw_last, "flag", "--message", current="last")
    assert back == claw
    # 모르고 읽은 방식(`flag`)으로 걷으면 `--json` 이 같이 걷힌다 - 그래서 호출 쪽이 고른 방식을 기억한다
    wrong = _apply(tmp_path, claw_last, "last", "")
    assert wrong["cli"]["args"] == ["agent", "--agent", "main", "{prompt}"]


def test_changing_the_flag_replaces_it_and_odd_argument_shapes_are_custom(tmp_path, presets):
    hermes = _filled(presets["hermes"])
    again = _apply(tmp_path, hermes, "flag", "--prompt", current="flag")
    assert again["cli"]["args"] == ["--prompt", "{prompt}"]
    odd = {
        "prompt first": ["{prompt}", "--stream"],
        "inline": ["agent", "--message={prompt}"],
        "twice": ["{prompt}", "--again", "{prompt}"],
        "none": ["agent", "run"],
        "empty": [],
        "middle": ["--a", "{prompt}", "--b"],
    }
    modes = _js(tmp_path, *[("promptMode", [_filled(presets["custom"], cli={"args": a, "output": "text"})]) for a in odd.values()])
    assert modes == ["custom"] * len(odd)
    # 이상한 모양에서 방식을 고르면 {prompt} 를 싣던 인자를 걷고 그 방식으로 다시 짓는다
    from_inline = _apply(tmp_path, _filled(presets["custom"], cli={"args": odd["inline"], "output": "text"}), "flag", "--message")
    assert from_inline["cli"]["args"] == ["agent", "--message", "{prompt}"]
    from_first = _apply(tmp_path, _filled(presets["custom"], cli={"args": odd["prompt first"], "output": "text"}), "last")
    assert from_first["cli"]["args"] == ["--stream", "{prompt}"]
    from_twice = _apply(tmp_path, _filled(presets["custom"], cli={"args": odd["twice"], "output": "text"}), "last")
    assert from_twice["cli"]["args"] == ["--again", "{prompt}"]
    from_empty = _apply(tmp_path, _filled(presets["custom"], cli={"args": [], "output": "text"}), "flag", "")
    assert from_empty["cli"]["args"] == ["-p", "{prompt}"]


def test_a_subcommand_before_the_prompt_is_not_a_flag(tmp_path, presets):
    run = _filled(presets["custom"], cli={"args": ["run", "{prompt}"], "output": "text"})
    other = _filled(presets["custom"], cli={"args": ["--model", "x", "{prompt}"], "output": "text"})
    dash = _filled(presets["custom"], cli={"args": ["-", "{prompt}"], "output": "text"})
    assert _js(tmp_path, ("promptMode", [run]), ("promptMode", [other]), ("promptMode", [dash])) == ["last", "last", "last"]
    assert _js(tmp_path, ("flagOf", [run]), ("flagOf", [other])) == ["", ""]


def test_acp_is_the_acp_preset_and_back_is_the_other_command_preset(tmp_path, presets):
    custom = _filled(presets["custom"], notes="my note")
    to_acp = _apply(tmp_path, custom, "acp")
    assert to_acp == _filled(presets["acp"], notes="my note")      # ACP 프리셋의 모양 - id · 명령 · 메모는 그대로
    back = _apply(tmp_path, to_acp, "last")
    assert back == custom
    assert _apply(tmp_path, to_acp, "acp") == to_acp               # 이미 ACP 면 그대로(시동 인자를 지우지 않는다)
    edited = copy.deepcopy(to_acp)
    edited["acp"]["args"] = ["agent", "stdio"]
    assert _apply(tmp_path, edited, "acp")["acp"]["args"] == ["agent", "stdio"]
    # 사람이 고른 기본 모델은 두 갈래를 오갈 때 지켜진다
    named = _filled(presets["custom"], cli_model="my-model", submodels=["my-model"])
    assert _apply(tmp_path, named, "acp")["cli_model"] == "my-model"
    assert _apply(tmp_path, _apply(tmp_path, named, "acp"), "flag", "-p")["cli_model"] == "my-model"
    # 세션 인자가 있던 명령은 ACP 를 거치며 잃는다(ACP 는 세션을 늘 쓴다) - 돌아오면 세션 인자가 없는 선언이다
    hermes_back = _apply(tmp_path, _apply(tmp_path, _filled(presets["hermes"]), "acp"), "last")
    assert hermes_back["supports_session"] is False and "session_args" not in hermes_back["cli"]
    # 알 수 없는 방식은 선언을 그대로 둔다
    assert _apply(tmp_path, custom, "custom") == custom


def test_the_input_entry_is_never_mutated(tmp_path, presets):
    entry = _filled(presets["openclaw"])
    snapshot = copy.deepcopy(entry)
    runner = tmp_path / "mutation.mjs"
    runner.write_text(
        "import { pathToFileURL } from 'node:url'\n"
        "const m = await import(pathToFileURL(process.argv[2]).href)\n"
        "const e = JSON.parse(process.argv[3])\n"
        "const frozen = JSON.stringify(e)\n"
        "for (const mode of ['last', 'flag', 'acp', 'custom']) m.applyPromptMode(e, mode, '--x')\n"
        "process.stdout.write(JSON.stringify(JSON.stringify(e) === frozen))\n", encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(MODULE), json.dumps(entry)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout) is True and entry == snapshot


@pytest.mark.parametrize("key,mode,flag", [
    ("custom", "last", ""), ("custom", "flag", "-p"), ("custom", "flag", "message"), ("custom", "acp", ""),
    ("openclaw", "last", ""), ("openclaw", "flag", "--message"), ("openclaw", "acp", ""),
    ("acp", "acp", ""), ("acp", "last", ""), ("acp", "flag", "-p"),
])
def test_every_declaration_the_form_can_make_passes_the_backend_registration_check(tmp_path, presets, key, mode, flag):
    entry = _apply(tmp_path, _filled(presets[key]), mode, flag)
    assert storage.validate_model_entry(entry) == []
    assert entry["cli_model"] in entry["submodels"]                 # 불변식: 기본 모델은 submodels 안에 있다


def test_hermes_keeps_passing_with_a_profile_in_the_arguments(tmp_path, presets):
    entry = _filled(presets["hermes"], id="hermes-work", command="hermes")
    entry["cli"]["args"] = ["--profile", "work", "-z", "{prompt}"]
    (mode,) = _js(tmp_path, ("promptMode", [entry]))
    assert mode == "flag"
    assert _apply(tmp_path, entry, "flag", "-z") == entry
    assert storage.validate_model_entry(entry) == []
    as_last = _apply(tmp_path, entry, "last")
    assert as_last["cli"]["args"] == ["--profile", "work", "{prompt}"]       # 프로필 인자는 남는다
    assert storage.validate_model_entry(as_last) == []


def test_flags_typed_by_a_person_become_one_argument(tmp_path):
    out = _js(tmp_path, *[("normalizeFlag", [x]) for x in ["-p", "--message", "p", "message", "", "  ", None, "-", "--", " --msg  extra", "{prompt}", "--x={y}", 7]])
    assert out == ["-p", "--message", "-p", "--message", "-p", "-p", "-p", "-p", "-p", "--msg", "--prompt", "--x=y", "-7"]


def test_arguments_are_edited_one_per_line(tmp_path):
    out = _js(tmp_path,
              ("argsText", [["-z", "{prompt}"]]),
              ("argsText", [None]),
              ("parseArgs", ["-z\n  {prompt}  \n\n"]),
              ("parseArgs", [""]),
              ("parseArgs", [None]),
              ("parseArgs", ["a b\nc"]))
    assert out == ["-z\n{prompt}", "", ["-z", "{prompt}"], [], [], ["a b", "c"]]       # 한 줄이 인자 하나 - 공백을 쪼개지 않는다


# ── 오류가 가리키는 칸 ───────────────────────────────────────────────────────────────────────────────
def _server_errors(entry):
    return "; ".join(storage.validate_model_entry(entry))


def test_server_validation_messages_point_at_the_right_field(tmp_path, presets):
    good = _filled(presets["custom"])
    cases = {
        "id": _server_errors({**good, "id": ""}),
        "id-pattern": _server_errors({**good, "id": "bad id!"}),
        "args-empty": _server_errors({**good, "cli": {"args": [], "output": "text"}}),
        "args-no-prompt": _server_errors({**good, "cli": {"args": ["run"], "output": "text"}}),
        "acp-args": _server_errors({**_filled(presets["acp"]), "acp": {"args": []}}),
        "hermes": _server_errors(_filled(presets["hermes"], id="hermes-x", command="hermes")),
        "command": _server_errors({**good, "command": ""}),
        "cli-default": _server_errors({**good, "cli_model": "", "submodels": []}),
    }
    api = {"id": "my-api", "interface": "api", "provider": "external", "tier": "mid", "agentic": False, "supports_session": False,
           "api": {"format": "openai_compat", "base_url": "https://example.test/v1", "api_key_env": None, "model": "m"}, "submodels": ["m"], "notes": ""}
    cases["base-url"] = _server_errors({**api, "api": {**api["api"], "base_url": "ftp://nope"}})
    cases["key-name"] = _server_errors({**api, "api": {**api["api"], "api_key_env": "NOTIFY_SLACK_WEBHOOK"}})
    cases["api-default"] = _server_errors({**api, "api": {**api["api"], "model": ""}, "submodels": []})
    assert all(cases.values()), cases
    fields = _js(tmp_path, *[("errorField", [text, "http" if name in ("base-url", "key-name", "api-default") else "cli"]) for name, text in cases.items()])
    got = dict(zip(cases, fields))
    assert got["id"] == "id" and got["id-pattern"] == "id"
    assert got["args-empty"] == "args" and got["args-no-prompt"] == "args"
    assert got["acp-args"] == "acp-args"
    assert got["hermes"] == "hermes-profile"
    assert got["command"] == "command"
    assert got["cli-default"] == "default-model"
    assert got["base-url"] == "base-url" and got["key-name"] == "key-name"
    assert got["api-default"] == "model"                           # API 의 기본 모델은 보이는 Model 칸이다


def test_the_form_opens_advanced_only_for_fields_inside_it(tmp_path):
    out = _js(tmp_path,
              ("errorInAdvanced", ["id is empty"]),
              ("errorInAdvanced", ["command is empty"]),
              ("errorInAdvanced", ["command is empty; id is empty"]),                    # 여럿 중 하나라도 안쪽 칸이면
              ("errorInAdvanced", ["Hermes command requires an explicit profile (no silent default)."]),
              ("errorInAdvanced", ["Nabla cannot cap what this connection test would spend (price)."]),
              ("errorInAdvanced", ["connect ECONNREFUSED 127.0.0.1:9"]),                 # 연결 오류는 어느 칸도 가리키지 않는다
              ("errorInAdvanced", ["no default model — CLI needs cli_model, API needs api.model", "http"]),
              ("errorInAdvanced", ["no default model — CLI needs cli_model, API needs api.model", "cli"]),
              ("errorInAdvanced", [""]),
              ("errorInAdvanced", [None]))
    assert out == [True, False, True, True, True, False, False, True, False, False]


def test_advanced_fields_are_the_ones_the_brief_hides(tmp_path):
    (fields,) = _js(tmp_path, ("ADVANCED_FIELDS", []))
    assert set(fields) == {"id", "args", "model-flag", "resume-flag", "answer-field", "acp-args", "default-model",
                           "hermes-profile", "notes", "base-url", "key-name", "price"}
    assert not {"name", "command", "prompt", "output", "provider", "api-key", "model"} & set(fields)     # 보이는 칸은 접히지 않는다


def test_a_name_a_person_typed_is_kept_when_the_hermes_profile_changes(tmp_path):
    out = _js(tmp_path,
              ("isAutoName", [""]), ("isAutoName", [None]), ("isAutoName", ["  "]), ("isAutoName", ["Hermes"]),
              ("isAutoName", ["Hermes · work"]), ("isAutoName", ["My helper"]), ("isAutoName", ["Hermes helper"]))
    assert out == [True, True, True, True, True, False, False]
