"""녹화 transcript 를 재생하는 가짜 ACP 에이전트 — `python _acp_transcript_peer.py <transcript> [<옵션 JSON>]`. 표준 라이브러리만 쓴다.

transcript 는 채팅 엔진의 replay 형식이다(`runtime/apps/server/src/orchestration-v2/testkit` 의 `*_transcript.ndjson`). 줄마다
`expect_outbound`(클라이언트가 보내야 할 프레임) · `emit_inbound`(에이전트가 보낼 프레임) · `runtime_exit` 가 순서대로 온다.
값 `<any>` 는 무엇이든, `<workspace>` 는 절대 경로와 맞는다. 딕셔너리는 키 집합까지 같아야 한다.

옵션:
  loose         params 를 대조하지 않을 라벨(메서드 이름만 본다) — 프롬프트 글처럼 클라이언트마다 다른 칸
  expect_error  결과 대신 오류로 답해야 할 라벨 — 이 클라이언트가 광고하지 않은 요청(elicitation 따위)

어긋나면 stderr 에 까닭을 쓰고 코드 3 으로 끝난다(어댑터는 "the agent exited … — <까닭>" 으로 실패한다).
"""
import json
import os
import sys

transcript = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
options = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
loose = set(options.get("loose") or [])
expect_error = set(options.get("expect_error") or [])


def die(label, why):
    sys.stderr.write(f"transcript mismatch at {label}: {why}\n")
    sys.stderr.flush()
    os._exit(3)


def send(message):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def receive(label):
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").strip()
        if line:
            return json.loads(line)
    die(label, "the client closed the stream")


def matches(expected, actual):
    if expected == "<any>":
        return True
    if expected == "<workspace>":
        return isinstance(actual, str) and os.path.isabs(actual)
    if isinstance(expected, dict):
        return isinstance(actual, dict) and set(expected) == set(actual) and all(
            matches(value, actual[key]) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(map(matches, expected, actual))
    return expected == actual


asked = {}        # 클라이언트 요청의 메서드 → id(응답을 그 id 로 보낸다)
our_request = {}  # 우리가 보낸 요청의 메서드 → id(클라이언트의 응답을 그 id 로 기다린다)
next_id = 0
for step in transcript:
    label, frame = step.get("label"), step.get("frame") or {}
    kind = step.get("type")
    if kind == "expect_outbound" and frame.get("kind") == "request":
        got = receive(label)
        if got.get("method") != frame["method"] or "id" not in got:
            die(label, f"expected request {frame['method']}, got {json.dumps(got)[:300]}")
        if label not in loose and not matches(frame.get("params"), got.get("params")):
            die(label, f"params differ: {json.dumps(got.get('params'))[:600]}")
        asked[frame["method"]] = got["id"]
    elif kind == "expect_outbound" and frame.get("kind") == "response":
        got = receive(label)
        if got.get("id") != our_request.get(frame["method"]) or "method" in got:
            die(label, f"expected the answer to {frame['method']}, got {json.dumps(got)[:300]}")
        if label in expect_error:
            if "error" not in got or "result" in got:
                die(label, f"expected an error answer, got {json.dumps(got)[:300]}")
        elif not matches(frame.get("result"), got.get("result")):
            die(label, f"result differs: {json.dumps(got)[:300]}")
    elif kind == "emit_inbound" and frame.get("kind") == "response":
        send({"id": asked.pop(frame["method"]), "result": frame.get("result") or {}})
    elif kind == "emit_inbound" and frame.get("kind") == "request":
        our_request[frame["method"]] = next_id
        send({"id": next_id, "method": frame["method"], "params": frame.get("params") or {}})
        next_id += 1
    elif kind == "emit_inbound" and frame.get("kind") == "notification":
        send({"method": frame["method"], "params": frame.get("params") or {}})
    elif kind == "runtime_exit":
        break
# 클라이언트가 stdin 을 닫을 때까지 남는다(그 전에 끝나면 연결이 끊긴 것으로 읽힌다)
for _ in sys.stdin.buffer:
    pass
