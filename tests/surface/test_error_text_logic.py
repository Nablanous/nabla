"""오류 한 줄 + 접힌 원문 판정 — `frontend/src/lib/errorText.js` 를 node 로 불러 잰다(ui-overhaul S74 · C6).

`api.js` 의 `J()` 가 던지는 Error(`status` · `code` · `body`)의 꼴마다 한 줄(`line`)과 종류(`kind`)를 표로 잰다 - 서버 `detail` 의 꼴, 상태별 거절, 네트워크 · 취소,
비용 문의 `code`, Error 가 아닌 입력, 기술 문장. 끝의 시험은 모든 입력(표 + 결정론 퍼즈 + 별난 값)의 불변식과 그 스캐너의 음성 대조다. node 가 없으면 skip 이다
(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "errorText.js"
FALLBACK, WAIT = "Something went wrong", "Waiting for your approval in Inbox"
SERVER, OFFLINE_LINE = "The service had a problem", "Can't reach Nabla"
KINDS = ["auth", "denied", "session", "missing", "conflict", "invalid", "limit", "server", "offline", "cancelled", "cost", "unknown"]
PAID = "This uses a paid API. Approve its cost in Inbox > Cost approvals, then send it again."
BOUND = "Nabla cannot cap what this would spend, so it won't send. Use a subscription login or a model with a measured output cap (Settings › Spend)."
RESERVED = "An earlier attempt to approve this already set aside $0.5. Approve it with that amount, or reject it"   # 정확히 100자
PREFLIGHT = "Unavailable models in structure — blocked before run: "
UNTESTED = "Node 'a': agent 'Crush' has not passed Test connection yet — test it in Agent Hub first, or set transport: pty on this node"
ENDED = PREFLIGHT + "Node 'read' → openai-deep-research: model retired (o3-deep-research, 2026-07-23 — 157d ago). Choose another model"
REPLACED = "This approval no longer holds any budget. Approve the new cost request in Inbox > Cost approvals"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
const boom = () => { throw new Error('boom') }
const SPECIAL = {
  undefined: () => undefined, symbol: () => Symbol('boom'), fn: () => function boom() {}, bigint: () => 10n, nullproto: () => Object.create(null), huge: () => 'word '.repeat(200000),
  cycle: () => { const o = { message: 'loop' }; o.self = o; return o },
  throwing: () => ({ get message() { boom() }, get status() { boom() }, get code() { boom() } }),
  partial_throw: () => ({ message: 'readable text', get status() { boom() } }),
  proxy: () => new Proxy({}, { get: boom, ownKeys: boom, getPrototypeOf: boom }),
  revoked: () => { const r = Proxy.revocable({}, {}); r.revoke(); return r.proxy },
  symbol_loc: () => ({ detail: [{ loc: [Symbol('q')], msg: 'x' }] }),
  object_message: () => ({ message: { nested: 1 }, status: 500 }),
  dom_abort: () => new DOMException('The operation was aborted.', 'AbortError'),
}
const build = (s) => {
  if (s.t === 'raw') return s.v
  if (s.t === 'special') return SPECIAL[s.name]()
  const e = new (s.cls === 'TypeError' ? TypeError : Error)(s.message)
  if (s.name) e.name = s.name
  return Object.assign(e, s.props)
}
const run = (c) => { try { return mod.errorText(build(c.input), c.opts) } catch (err) { return { threw: String(err) } } }
process.stdout.write(JSON.stringify({ kinds: mod.ERROR_KINDS, frozen: Object.isFrozen(mod.ERROR_KINDS), exports: Object.keys(mod).sort(), results: calls.map(run) }))
"""


def err(message, status=None, *, cls="Error", name=None, **props):
    """`api.js` 의 J() 가 던지는 Error 한 개 - `status` · `code` · `body` 가 props 다."""
    return {"t": "error", "cls": cls, "name": name, "message": message, "props": {**({"status": status} if status else {}), **props}}


raw = lambda value: {"t": "raw", "v": value}  # noqa: E731
special = lambda name: {"t": "special", "name": name}  # noqa: E731
doing = lambda text: {"doing": text}  # noqa: E731

# (id, 입력, kind, line[, detail])
ROWS = [
    ("string-409", err("A team with that name already exists", 409), "conflict", "A team with that name already exists", "HTTP 409 · A team with that name already exists"),
    ("two-sentences-409", err("The design changed. Refresh and review the latest plan.", 409), "conflict", "The design changed. Refresh and review the latest plan"),
    ("jsonish-409", err('{"code":"x","retry":true}', 409), "conflict", "That changed or already exists", 'HTTP 409 · {"code":"x","retry":true}'),
    ("status-text-409", err("Conflict", 409), "conflict", "That changed or already exists", ""),
    ("locked-423", err("Resource is locked", 423), "conflict", "Resource is locked"),
    ("array-422", err("name: Field required; model: Field required", 422), "invalid", "Field required", "HTTP 422 · name: Field required; model: Field required"),
    ("pydantic-prefix-422", err("agents.0.role: Value error, role must not be empty", 422), "invalid", "Role must not be empty"),
    ("sentence-400", err("Choose Slack or Buzz", 400), "invalid", "Choose Slack or Buzz"),
    ("object-detail-400", err('{"reason":"bad shape"}', 400), "invalid", "Check what you entered"),
    # 실행 전 검사의 머리는 무엇이 막혔는지 말하지 않는다 - 줄에는 그 뒤의 까닭이 서고, 까닭이 한 낱말뿐이면 머리까지 그대로다
    ("preflight-ended-model-400", err(ENDED, 400), "invalid", "O3-deep-research ended on 2026-07-23. Choose another model", f"HTTP 400 · {ENDED}"),
    ("preflight-single-model-400", err("Model 'agy' is unavailable — blocked before run: model retired (GPT-OSS 120B (Medium), 2026-11-02 — 55d ago). Choose another model", 400),
     "invalid", "GPT-OSS 120B (Medium) ended on 2026-11-02. Choose another model"),
    ("preflight-no-key-400", err(PREFLIGHT + "Node 'read' → openai-api: No API key (add OPENAI_API_KEY in Settings › API keys)", 400), "invalid", "No API key"),
    ("preflight-two-nodes-400", err(PREFLIGHT + "Node 'a' → claude-code: Not signed in. Select Sign in in Nabla.; Node 'b' → codex-cli: Agent disabled", 400), "invalid", "Not signed in. Select Sign in in Nabla"),
    ("preflight-one-word-400", err(PREFLIGHT + "e2e-stub", 400), "invalid", "Unavailable models in structure — blocked before run: e2e-stub"),
    ("team-check-400", err(UNTESTED, 400), "invalid", "Agent 'Crush' has not passed Test connection yet", f"HTTP 400 · {UNTESTED}"),
    ("team-check-after-flattening-400", err(f"Flattened structure invalid: {UNTESTED}; Node 'b': agent_ref 'gone' is not in registry/roster/", 400), "invalid",
     "Agent 'Crush' has not passed Test connection yet"),
    ("team-check-machine-words-400", err("Flattened structure invalid: Node 'a': agent_ref 'gone' is not in registry/roster/", 400), "invalid", "Flattened structure invalid"),
    ("http-500", err("HTTP 500", 500), "server", SERVER, ""),
    ("status-text-500", err("Internal Server Error", 500), "server", SERVER, ""),
    ("human-503-stays-generic", err("Session storage is busy — try again", 503), "server", SERVER, "HTTP 503 · Session storage is busy — try again"),
    ("empty-message-500", err("", 500), "server", SERVER, ""),
    ("timeout-408", err("Request Timeout", 408), "server", "This took too long"),
    ("status-text-404", err("Not Found", 404), "missing", "Not found", ""),
    ("sentence-404", err("Run not found (already finished, or the server restarted)", 404), "missing", "Run not found (already finished, or the server restarted)"),
    ("gone-410", err("Gone", 410), "missing", "Not found"),
    ("login-401", err("Authentication required", 401), "auth", "Sign in again", ""),
    ("wrong-token-401", err("Wrong token", 401), "auth", "Sign in again"),
    ("session-403", err("Forbidden", 403, body={"needs": "session"}), "session", "Sign in to Nabla in the browser to do this"),
    ("session-plain-object", raw({"message": "x", "needs": "session"}), "session", "Sign in to Nabla in the browser to do this"),
    ("denied-403", err("A Bearer token is required to issue memory keys", 403), "denied", "You do not have access"),
    ("too-large-413", err("Payload Too Large", 413), "invalid", "That is too large"),
    ("too-large-sentence-413", err("An eval is limited to 128 KB", 413), "invalid", "An eval is limited to 128 KB"),
    ("limit-429", err("Too many attempts — wait a minute", 429), "limit", "Too many attempts — wait a minute"),
    ("limit-429-env-clause", err("Too many runs in progress (2/2) — wait for one to finish or raise NABLA_MAX_CONCURRENT_RUNS", 429), "limit", "Too many runs in progress (2/2)"),
    ("status-text-429", err("Too Many Requests", 429), "limit", "Too many requests"),
    ("unhandled-405", err("Method Not Allowed", 405), "unknown", FALLBACK),
    ("invalid-status-ignored", err("Name is required", 999), "unknown", "Name is required", "Name is required"),
    ("cost-wait-202", err(PAID, 202, code="needs_cost_approval"), "cost", WAIT),
    ("cost-wait-from-text", raw("needs_cost_approval: day_changed"), "cost", WAIT),
    ("cost-daily-cap-409", err("Today's cap does not have room for this approval", 409, code="daily_cap_reached"), "cost", "Today's cap does not have room for this approval"),
    ("cost-code-from-body", err("Today's cap is used up", 409, body={"code": "daily_cap_reached"}), "cost", "Today's cap is used up"),
    ("cost-bound-first-sentence", err(BOUND, 422, code="cost_bound_unavailable"), "cost", "Nabla cannot cap what this would spend, so it won't send"),
    ("cost-two-sentences", err(REPLACED, 409, code="approval_replaced"), "cost", REPLACED),
    ("cost-fixed-fallback", err('{"daily":{"remaining_usd":0.2}}', 409, code="estimate_grew"), "cost", "Approve the new estimate in Inbox"),
    ("cost-code-beats-status", err("Conflict", 409, code="reservation_differs"), "cost", "Check the amount in Inbox"),
    ("cost-spend-limit-text", raw("api: spend limit reached ($0.50 of $0.50)"), "cost", "Spend limit reached ($0.50 of $0.50)"),
    ("offline-chromium", err("Failed to fetch", cls="TypeError"), "offline", OFFLINE_LINE, ""),
    # `api.js` 의 경계가 사람이 읽는 문장으로 바꿔 던진 Error - 판정은 원문(`raw`)으로 한다
    ("offline-behind-the-boundary", err("Could not connect.", raw="Failed to fetch"), "offline", OFFLINE_LINE, ""),
    ("server-behind-the-boundary", err("Something went wrong.", 500, raw="KeyError: 'x'"), "server", SERVER, "HTTP 500 · KeyError: 'x'"),
    ("not-offline-with-a-tail", raw("Load failed: Agent not found"), "unknown", "Load failed: Agent not found"),
    ("abort-error", err("The operation was aborted.", name="AbortError"), "cancelled", "Cancelled"),
    ("abort-domexception", special("dom_abort"), "cancelled", "Cancelled", "The operation was aborted."),
    ("abort-plain-object", raw({"name": "AbortError"}), "cancelled", "Cancelled", "AbortError"),
    ("abort-string", raw("The operation was aborted."), "cancelled", "Cancelled", "The operation was aborted."),
    ("plain-string", raw("Name is required"), "unknown", "Name is required", "Name is required"),
    ("plain-string-period", raw("Name is required."), "unknown", "Name is required", "Name is required."),
    ("plain-string-colon", raw("Name is required:"), "unknown", "Name is required"),
    ("abort-word-with-a-status", err("Aborted: the run already finished", 409), "conflict", "Aborted: the run already finished"),
    ("error-prefix", raw("Error: Name is required"), "unknown", "Name is required", "Error: Name is required"),
    ("status-name-string", raw("Not Found"), "missing", "Not found", ""),
    ("null", raw(None), "unknown", FALLBACK, ""),
    ("undefined", special("undefined"), "unknown", FALLBACK, ""),
    ("number", raw(42), "unknown", FALLBACK, "42"),
    ("object-with-message", raw({"message": "Disk is full"}), "unknown", "Disk is full", "Disk is full"),
    ("object-without-message", raw({"a": 1}), "unknown", FALLBACK, '{"a":1}'),
    ("object-message-field", special("object_message"), "server", SERVER, 'HTTP 500 · {"nested":1}'),
    ("raw-fastapi-body", raw({"detail": [{"loc": ["body", "name"], "msg": "Field required"}]}), "invalid", "Field required", "name: Field required"),
    ("getter-throws-on-status", special("partial_throw"), "unknown", "Readable text", "readable text"),
    ("huge-string", special("huge"), "unknown", FALLBACK),
    ("stack-like", err("Request failed\n" + "    at fetchThing (http://localhost:5173/src/api.js:81:15)\n" * 60), "unknown", FALLBACK),
    ("object-object-text", err("[object Object]"), "unknown", FALLBACK, "(object)"),
    ("posix-path-clause", err("No such file or directory: /var/lib/nabla/x"), "unknown", "No such file or directory"),
    ("path-in-later-clause", err("Already running in this repository: C:\\work\\repo", 409), "conflict", "Already running in this repository"),
    ("decision-in-later-clause", err("Model not found — see D118 for the rename", 404), "missing", "Model not found"),
    ("implementation-word", err("No harness for this agent", 404), "missing", "Not found"),
]
# 규칙마다 하나씩 - 사람이 읽을 문장이 아니거나(기술 문장 · 아무것도 알려 주지 않는 말) 고정 문구(unknown)로 떨어지는 메시지
TECHNICAL = [
    "Something went wrong", "An error occurred", "Request failed",
    "Cannot write C:\\Users\\someone\\config\\agents.json", "NABLA_API_TOKEN is not set", "Not allowed here (D118)", '{"detail":{"code":"x"}}', "task_ids must be a list of ids",
    "Cannot read properties of undefined (reading 'name')", "ValueError: invalid literal for int()", "connect ECONNREFUSED", "Cannot reach 127.0.0.1", "Cannot reach localhost:8000",
    "policy.workspace is empty", "agentRef is required", "Unhandled exception while saving", "Failed at load (step 3)", "Invalid value at line 3", "Upstream answered HTTP 502 for it",
    "Saved with warnings!", "Saved \u2705 with warnings", "12 34", "Timeout", "Name is taken\nTry another", "Go to https://example.org/help",
]
OFFLINE = ["Load failed", "NetworkError when attempting to fetch resource.", "TypeError: Failed to fetch", "fetch failed", "The network connection was lost."]
# (입력, 옵션, 기대하는 줄) - 까닭만 줄고 verb phrase 는 그대로, 실패가 아닌 결과는 접두 없이
DOING = [
    (err("A team with that name already exists", 409), doing("rename the team"), "Couldn't rename the team — a team with that name already exists"),
    (err("Failed to fetch", cls="TypeError"), doing("save the team"), "Couldn't save the team — can't reach Nabla"),
    (err("Authentication required", 401), doing("save the team."), "Couldn't save the team — sign in again"),
    (err("Claude is not signed in", 409), doing("start the run"), "Couldn't start the run — Claude is not signed in"),
    (err(ENDED, 400), doing("start the run"), "Couldn't start the run — o3-deep-research ended on 2026-07-23. Choose another model"),
    (err(RESERVED, 409, code="reservation_differs"), doing("save it"), "Couldn't save it — an earlier attempt to approve this already set aside $0.5"),
    (err("Too Many Requests", 429), doing("x" * 60), "Couldn't " + "x" * 60 + " — too many requests"),
    (err("x", 202, code="needs_cost_approval"), doing("start the run"), WAIT),
    (err("The operation was aborted.", name="AbortError"), doing("save the team"), "Cancelled"),
    (raw(None), doing("export"), "Couldn't export"),                                    # 알려 줄 까닭이 없으면 한 일만 말한다
    (err("boom", 500), doing("save the team"), "Couldn't save the team"),
    (err("Not Found", 404), doing("open the team {id}"), "Not found"),
    (err("Not Found", 404), doing(5), "Not found"),
    (err("Not Found", 404), None, "Not found"),
]
# 상태의 이름 · 네트워크 실패 문구뿐인 원문 - 줄이 이미 한 말이라 `detail` 이 비어도 된다
SAID = {"http 500", "internal server error", "request timeout", "not found", "gone", "authentication required", "forbidden", "payload too large",
        "too many requests", "method not allowed", "conflict", "failed to fetch"}
FORBIDDEN = {"object": r"\[object", "brace": r"[{}]", "empty": r"(?i)undefined|null", "stack": r"\bat\s+[\w$.]+\s*\(|:\d+:\d+", "path": r"[\\/]",
             "env": r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", "decision": r"\b[DS]\d{1,4}\b"}


def leaks(line: str) -> list[str]:
    """줄에 새면 안 되는 것 - 비어 있으면 깨끗하다. 분수(`2/2`)는 경로가 아니다."""
    plain = re.sub(r"\d+/\d+", "", line)
    found = [name for name, pat in FORBIDDEN.items() if re.search(pat, plain)]
    return found + (["newline"] if re.search(r"[\r\n]", line) else []) + ([] if 1 <= len(line) <= 100 else ["length"])


def fuzz_calls(n: int = 300):
    """결정론 퍼즈 - 조각을 이은 메시지 x 상태 x 비용 코드 x doing."""
    rnd = random.Random(20261022)
    frags = ["Not found", "name already exists", "Field required", "TypeError", "at foo (x.js:1:2)", "C:\\Users\\x", "/var/log/x", "NABLA_API_TOKEN", "undefined", "null",
             "[object Object]", '{"a":1}', "D118", "S13", "harness", "\n", "\t", " - ", " \u2014 ", "; ", ": ", ". ", "!", "`x`", "<tag>", "The operation was aborted.", "Failed to fetch",
             "HTTP 500", "needs_cost_approval", "a/b", "2/2", "caf\u00e9", "\ud55c\uad6d\uc5b4", "\U0001f600", "\x00", "\ud83d", "x" * 150, "Settings > Spend", "can't", "constructor"]
    statuses, codes = [None, 202, 400, 401, 403, 404, 409, 413, 422, 429, 500, 502, 999], [None, None, "needs_cost_approval", "daily_cap_reached", "constructor", "__proto__"]
    for i in range(n):
        message = "".join(rnd.choice(frags) + rnd.choice(["", " "]) for _ in range(rnd.randint(1, 4)))
        props = {"code": rnd.choice(codes)} if rnd.random() < 0.3 else {}
        spec = err(message, rnd.choice(statuses), cls=rnd.choice(["Error", "TypeError"]), name=rnd.choice([None, None, None, "AbortError"]), **props)
        yield {"id": f"fuzz:{i}", "input": spec, "opts": rnd.choice([None, doing("save the team"), doing("y" * 95), doing("save {x}"), {}])}


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    """모든 입력을 node 한 번으로 돌린다 - `by_id` 가 호출 id -> 결과다."""
    node = shutil.which("node")
    if not node:
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    calls = [{"id": f"row:{row[0]}", "input": row[1]} for row in ROWS]
    calls += [{"id": f"tech:{i}", "input": raw(text)} for i, text in enumerate(TECHNICAL)]
    calls += [{"id": f"offline:{i}", "input": raw(text)} for i, text in enumerate(OFFLINE)]
    calls += [{"id": f"doing:{i}", "input": inp, "opts": opts} for i, (inp, opts, _want) in enumerate(DOING)]
    calls += [{"id": "doing-long", "input": err("Too Many Requests", 429), "opts": doing("y" * 95)}, {"id": "detail-cap", "input": err("x" * 5000 + " tail", 500)}]
    calls += [{"id": f"special:{name}", "input": special(name)} for name in ("throwing", "proxy", "revoked", "symbol", "fn", "bigint", "nullproto", "symbol_loc", "cycle")]
    calls += list(fuzz_calls())
    work = tmp_path_factory.mktemp("error-text")
    (work / "run.mjs").write_text(RUNNER, encoding="utf-8")
    (work / "calls.json").write_text(json.dumps(calls), encoding="utf-8")
    proc = subprocess.run([node, str(work / "run.mjs"), str(MODULE), str(work / "calls.json")], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    data = json.loads(proc.stdout)
    return {**data, "calls": calls, "by_id": {c["id"]: res for c, res in zip(calls, data["results"])}}


@pytest.mark.parametrize("row", ROWS, ids=[row[0] for row in ROWS])
def test_each_error_shape_gets_its_kind_and_line(out, row):
    rid, _spec, kind, line, *detail = row
    got = out["by_id"][f"row:{rid}"]
    assert (got["kind"], got["line"]) == (kind, line)
    if detail:
        assert got["detail"] == detail[0]


def test_technical_text_falls_back_and_network_phrasings_are_offline(out):
    for i, text in enumerate(TECHNICAL):
        got = out["by_id"][f"tech:{i}"]
        assert (got["kind"], got["line"], got["detail"]) == ("unknown", FALLBACK, text.strip()), text
    for i, text in enumerate(OFFLINE):
        assert (out["by_id"][f"offline:{i}"]["kind"], out["by_id"][f"offline:{i}"]["line"]) == ("offline", OFFLINE_LINE), text


def test_doing_builds_a_couldnt_line_and_only_the_reason_gets_shorter(out):
    for i, (_inp, _opts, want) in enumerate(DOING):
        assert out["by_id"][f"doing:{i}"]["line"] == want, i
    long_line = out["by_id"]["doing-long"]["line"]          # 까닭을 다 줄여도 안 들어가는 doing 만 마지막에 잘린다
    assert len(long_line) == 100 and long_line.startswith("Couldn't " + "y" * 20) and long_line.endswith("…")
    cap = out["by_id"]["detail-cap"]["detail"]               # 원문은 2000자에서 …로 자른다
    assert len(cap) == 2000 and cap.startswith("HTTP 500 · xxx") and cap.endswith("…")
    assert out["by_id"]["special:symbol"]["detail"] == "Symbol(boom)" and out["by_id"]["special:bigint"]["detail"] == "10"


def test_invariants_hold_for_every_row_and_fuzz_input(out):
    specs = {c["id"]: c["input"] for c in out["calls"]}
    assert len(out["by_id"]) == len(out["calls"]) > 350          # 호출 id 가 겹쳐 입력이 조용히 줄지 않았다
    for cid, got in out["by_id"].items():
        assert "threw" not in got, (cid, got)
        assert got["kind"] in KINDS and isinstance(got["detail"], str), (cid, got)
        assert leaks(got["line"]) == [], (cid, got["line"])
        assert len(got["detail"]) <= 2000 and "[object Object]" not in got["detail"], cid
        spec = specs[cid]
        original = (spec["props"].get("raw") or spec["message"]).strip() if spec["t"] == "error" else ""
        if original and original.lower() not in SAID:
            assert got["detail"], (cid, "원문이 비어 있다")


def test_the_leak_scanner_fails_on_bad_samples():
    """음성 대조 - 스캐너가 실제로 걸러 내는지 자기검증."""
    for sample in ["[object Object]", '{"a":1}', "at fetchThing (x.js:1:2)", "C:\\Users\\x", "/var/log/x", "NABLA_API_TOKEN is unset", "value is undefined",
                   "it was null", "x" * 101, "two\nlines", "see D118", "token S13", ""]:
        assert leaks(sample), sample
    assert leaks("Too many runs in progress (2/2)") == [] and leaks("Couldn't save — that name exists") == []


def test_the_module_is_small_pure_and_clean(out):
    assert out["exports"] == ["ERROR_KINDS", "errorText"]
    assert out["kinds"] == KINDS and out["frozen"] is True
    src = MODULE.read_text(encoding="utf-8")
    assert re.findall(r"^import .+ from '(.+)'$", src, re.M) == ["./plainText.js", "./spend.js"]        # React · DOM · api.js 를 부르지 않는다
    assert "\r" not in src and not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(", src)
    assert chr(0x2013) not in src and chr(0x2013) not in Path(__file__).read_text(encoding="utf-8")
