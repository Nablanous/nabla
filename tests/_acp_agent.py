"""가짜 ACP 에이전트 — 테스트가 자식 프로세스로 띄운다(`python _acp_agent.py <시나리오.json>`). 표준 라이브러리만 쓴다.

실 에이전트(kimi·grok·opencode·hermes)가 2026-09-28 에 이 기계에서 보인 모양을 흉내 낸다: 줄 단위 JSON, 에이전트가 보내는
요청의 id 는 0 부터, 승인 요청 앞뒤로 흩어져 오는 도구 호출 알림. 모델은 없다 — 시나리오가 턴을 적는다.

시나리오(JSON 파일):
  initialize   `initialize` 응답에 덮어쓸 칸
  session      `session/new`·`session/load`·`session/resume` 응답에 더할 칸(modes·configOptions·models)
  replay       `session/load` 가 응답 전에 다시 흘릴 update 목록
  errors       {"<method>": {"code": …, "message": …}} — 그 요청에 오류로 답한다
  turn         `session/prompt` 가 도는 단계 목록(아래). turns 가 있으면 프롬프트마다 다음 것을 쓴다
  stop         턴의 stopReason(기본 end_turn) · result 응답에 더할 칸
  log          받은 메시지를 한 줄씩 남길 파일(테스트가 읽는다)
  silent       이 목록의 메서드에는 답하지 않는다(멈춘 에이전트)
  banner       시작할 때 stdout 에 찍을 줄(JSON 이 아닌 잡음)
  pidfile      자기 pid 를 적을 파일
  v2           ACP v2 모양으로 말한다(`info` · `capabilities` · `auth/login` · 승인의 `subject` · 도구는 `tool_call_update` 뿐 ·
               프롬프트 응답은 접수이고 턴 끝은 `state_update` idle)
  auth         {"methods": [...], "accept": 방법 id} — 그 방법으로 인증하기 전까지 세션 열기에 auth_required(-32000)로 답한다
  never_read_stdin  True 면 stdin 을 한 번도 읽지 않고 잠든다(파이프 역압 · `stdin.drain()` 멈춤 재현)
  stop_reading_after 이 메서드를 읽은 뒤 stdin 읽기를 멈춘다(후속 요청이 OS 파이프 버퍼에서 막히도록)
  ignore_cancel True 면 `session/cancel` 알림을 기록만 하고 턴을 멈추지 않는다

단계: {"say": 글, "id": 메시지 id} · {"think": 글} · {"tool": {...}} · {"tool_update": {...}} · {"usage": {...}} ·
  {"notify": {"method", "params"}} · {"raw": 줄} · {"stderr": 글} · {"sleep": 초} · {"exit": 코드} ·
  {"write": {"path", "text"}} · {"call": {"method", "params"}} ·
  {"ask": {toolCall…, "options": […]}, "allowed": [단계…], "rejected": [단계…], "cancelled": [단계…]} ·
  {"ask_again": {…}, "limit": N}  — 거절당할 때마다 같은 것을 다시 묻는다(끊길 때까지, 많아야 N 번)
"""
import json
import queue
import sys
import threading
import time

scenario = json.loads(open(sys.argv[1], encoding="utf-8").read()) if len(sys.argv) > 1 else {}
inbox = queue.Queue()
state = {"ask_id": 0, "cancelled": False, "prompts": 0, "sessions": 0, "signed_in": False}
V2 = bool(scenario.get("v2"))
AUTH = scenario.get("auth") or {}
NEVER_READ = bool(scenario.get("never_read_stdin"))
STOP_AFTER = scenario.get("stop_reading_after")
IGNORE_CANCEL = bool(scenario.get("ignore_cancel"))


def log(entry):
    if scenario.get("log"):
        with open(scenario["log"], "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def send(message):
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def reader():
    while True:
        raw = sys.stdin.buffer.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        inbox.put(message)
        if STOP_AFTER and message.get("method") == STOP_AFTER:
            return
    inbox.put(None)


def update(session_id, body):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session_id, "update": body}})


def cancelled(message):
    if message.get("method") != "session/cancel":
        return False
    log({"method": "session/cancel", "params": message.get("params")})
    if not IGNORE_CANCEL:
        state["cancelled"] = True
    return True


def drain():
    """밀린 메시지에서 취소 알림만 집는다 — 나머지는 순서대로 다시 넣는다."""
    held = []
    while True:
        try:
            message = inbox.get_nowait()
        except queue.Empty:
            break
        if message is None:
            sys.exit(0)
        if not cancelled(message):
            held.append(message)
    for message in held:
        inbox.put(message)


def wait_for(predicate, timeout=30.0):
    """inbox 에서 조건에 맞는 메시지를 기다린다. 그 사이의 취소 알림은 표시만 하고, 다른 요청은 미뤄 둔다."""
    end = time.time() + timeout
    held = []
    try:
        while time.time() < end:
            try:
                message = inbox.get(timeout=0.05)
            except queue.Empty:
                continue
            if message is None:
                sys.exit(0)
            if cancelled(message):
                continue
            if predicate(message):
                return message
            held.append(message)
        return None
    finally:
        for message in held:
            inbox.put(message)


def ask(session_id, body):
    ask_id = state["ask_id"]
    state["ask_id"] += 1
    options = body.get("options") or [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                                       {"optionId": "no", "name": "Reject", "kind": "reject_once"}]
    call = {k: v for k, v in body.items() if k != "options"}
    params = {"sessionId": session_id, "toolCall": call, "options": options}
    if V2:
        params = {"sessionId": session_id, "title": call.get("title") or "tool", "options": options,
                  "subject": {"type": "tool_call", "toolCall": call}}
    send({"jsonrpc": "2.0", "id": ask_id, "method": "session/request_permission", "params": params})
    answer = wait_for(lambda m: "method" not in m and m.get("id") == ask_id)
    outcome = ((answer or {}).get("result") or {}).get("outcome") or {}
    log({"permission_answer": outcome, "error": (answer or {}).get("error")})
    if outcome.get("outcome") != "selected":
        return "cancelled"
    kind = next((o.get("kind") for o in options if o.get("optionId") == outcome.get("optionId")), "")
    return "allowed" if str(kind).startswith("allow") else "rejected"


def run(session_id, steps):
    for step in steps:
        drain()
        if state["cancelled"]:
            return
        if "say" in step:
            body = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": step["say"]}}
            if "id" in step:
                body["messageId"] = step["id"]
            update(session_id, body)
        elif "think" in step:
            update(session_id, {"sessionUpdate": "agent_thought_chunk",
                                "content": {"type": "text", "text": step["think"]}})
        elif "tool" in step:
            update(session_id, {"sessionUpdate": "tool_call_update" if V2 else "tool_call", **step["tool"]})
        elif "tool_update" in step:
            update(session_id, {"sessionUpdate": "tool_call_update", **step["tool_update"]})
        elif "usage" in step:
            update(session_id, {"sessionUpdate": "usage_update", **step["usage"]})
        elif "notify" in step:
            send({"jsonrpc": "2.0", **step["notify"]})
        elif "raw" in step:
            sys.stdout.write(step["raw"] + "\n")
            sys.stdout.flush()
        elif "stderr" in step:
            sys.stderr.write(step["stderr"])
            sys.stderr.flush()
        elif "sleep" in step:
            end = time.time() + float(step["sleep"])
            while time.time() < end and not state["cancelled"]:
                time.sleep(0.02)
                drain()
        elif "exit" in step:
            # 죽는 에이전트 — 정리 없이 끝난다(`sys.exit` 은 stdin 을 읽는 스레드 때문에 인터프리터 종료가 꼬인다)
            import os

            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(int(step["exit"]))
        elif "write" in step:
            with open(step["write"]["path"], "w", encoding="utf-8") as fh:
                fh.write(step["write"].get("text", ""))
        elif "call" in step:
            # 승인 말고 다른 것을 클라이언트에 요청한다(파일 읽기 따위) — 받은 답을 기록에 남긴다
            call_id = state["ask_id"]
            state["ask_id"] += 1
            send({"jsonrpc": "2.0", "id": call_id, **step["call"]})
            got = wait_for(lambda m: "method" not in m and m.get("id") == call_id)
            log({"call_answer": {k: v for k, v in (got or {}).items() if k in ("result", "error")}})
        elif "ask" in step:
            run(session_id, step.get(ask(session_id, step["ask"])) or [])
        elif "ask_again" in step:
            for _ in range(int(step.get("limit", 50))):
                if state["cancelled"] or ask(session_id, step["ask_again"]) != "rejected":
                    break
                update(session_id, {"sessionUpdate": "agent_message_chunk",
                                    "content": {"type": "text", "text": "Let me ask again. "}})


def session_reply(extra=None):
    return {**(scenario.get("session") or {}), **(extra or {})}


def handle(message):
    method, params, mid = message.get("method"), message.get("params") or {}, message.get("id")
    log({"method": method, "params": params})
    if mid is None or method in (scenario.get("silent") or []):
        if method == "session/cancel" and not IGNORE_CANCEL:
            state["cancelled"] = True
        return
    failure = (scenario.get("errors") or {}).get(method)
    if failure:
        send({"jsonrpc": "2.0", "id": mid, "error": failure})
        return
    if method in ("session/new", "session/load", "session/resume") and AUTH and not state["signed_in"]:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "Authentication required"}})
        return
    if method == ("auth/login" if V2 else "authenticate"):
        if AUTH.get("accept") != params.get("methodId"):
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "sign-in refused"}})
            return
        state["signed_in"] = True
        result = {}
    elif method == "initialize" and V2:
        result = {"protocolVersion": 2, "info": {"name": "fake-agent", "version": "9.9.9"},
                  "capabilities": {"session": {"mcp": {"stdio": {}}}}, "authMethods": AUTH.get("methods") or []}
        result.update(scenario.get("initialize") or {})
    elif method == "initialize":
        result = {"protocolVersion": 1,
                  "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"resume": {}, "close": {}},
                                        "mcpCapabilities": {"http": False, "sse": False}},
                  "authMethods": AUTH.get("methods") or [], "agentInfo": {"name": "fake-agent", "version": "9.9.9"}}
        result.update(scenario.get("initialize") or {})
    elif method == "session/new":
        state["sessions"] += 1
        result = session_reply({"sessionId": f"sess-{state['sessions']}"})
    elif method == "session/load":
        for body in scenario.get("replay") or []:
            update(params.get("sessionId"), body)
        result = session_reply()
    elif method == "session/resume":
        result = session_reply()
    elif method == "session/set_config_option":
        replies = scenario.get("set_option_replies") or {}
        key = f"{params.get('configId')}={params.get('value')}"
        result = replies.get(key) or replies.get(str(params.get("configId") or "")) or {}
    elif method in ("session/set_mode", "session/set_model"):
        result = {}
    elif method == "session/prompt":
        state["cancelled"] = False
        turns = scenario.get("turns")
        steps = turns[min(state["prompts"], len(turns) - 1)] if turns else (scenario.get("turn") or [])
        state["prompts"] += 1
        if V2:
            # 접수만 답하고 턴은 뒤에서 돈다 — 끝은 idle 이 알린다
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        run(params.get("sessionId"), steps)
        result = {"stopReason": "cancelled"} if state["cancelled"] else {"stopReason": "end_turn"}
        if not state["cancelled"]:
            result.update(scenario.get("stop") or {})
        if V2:
            update(params.get("sessionId"), {"sessionUpdate": "state_update", "state": "idle", **result})
            return
    else:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})
        return
    send({"jsonrpc": "2.0", "id": mid, "result": result})


if scenario.get("pidfile"):
    import os

    with open(scenario["pidfile"], "w", encoding="utf-8") as pid_fh:
        pid_fh.write(str(os.getpid()))
for line in scenario.get("banner") or []:
    sys.stdout.write(line + "\n")
sys.stdout.flush()
if NEVER_READ:
    while True:
        time.sleep(1.0)
threading.Thread(target=reader, daemon=True).start()
while True:
    incoming = inbox.get()
    if incoming is None:
        break
    if "method" in incoming:
        handle(incoming)
