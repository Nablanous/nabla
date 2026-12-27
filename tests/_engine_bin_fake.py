"""가짜 채팅 엔진 서버 - 관리 모드(D659) 감독 시험이 엔진 층의 `server/apps/server/dist/bin.mjs` 자리에 복사해 파이썬으로 띄운다.

`python bin.mjs serve --base-dir <홈> --host 127.0.0.1 --port <포트> [--exit-on-stdin-eof]` 를 받아 진짜 `serve` 의 몫을 흉내 낸다: 홈의 소유 락(못 잡으면
종료 코드 78 - 포크의 `SERVER_EXIT_CODE_STATE_DIR_OWNED`)과 `userdata/server-runtime.json`, `instance`(`NABLA_ENGINE_INSTANCE`)를 말하는
`GET /api/nabla/health`, 비밀 머리를 재는 `POST /api/nabla/embed-ticket`, stdout 의 시작 짝짓기 블록(토큰 · 짝짓기 주소 · 앱 링크 · QR - S6 의 엔진은
찍지 않지만 감독의 가리기를 재려고 남긴다), 그리고 수명 신호(`--exit-on-stdin-eof` 면 stdin 이 닫힐 때 스스로 끝남). 표준 라이브러리만 쓴다(venv 없이
기반 파이썬으로 돈다).

행동은 홈의 `fake-engine.json` 이 정한다(없으면 기본): `version`, `instance`(건강이 말할 instance - 문자열 또는 null), `omit_instance`(건강에 그 칸이
없음 - S6 전의 엔진), `ignore_stdin`(stdin 이 닫혀도 끝나지 않음), `exit`(곧바로 그 코드로 끝남), `exit_after` · `exit_code`(그 초 뒤에 끝남),
`stop_health_after`(그 초 뒤에 HTTP 를 닫고 산 채로 남음), `delay`(듣기 전에 쉼). 홈의 `fake-impostor.json`(`{pid, instance}`)이 그 pid 를 가리키면
그 프로세스의 건강은 그 instance 를 말한다(묻을 때마다 읽는다 - 돌던 엔진의 포트를 남이 잡은 판). 띄울 때마다 홈의 `fake-starts.jsonl` 에 한 줄(pid ·
포트 · 인자 · 환경 이름과 몇 값)을, stdin 이 닫혀 스스로 끝날 때 `fake-exits.jsonl` 에 한 줄을 남기고, 시험이 찾을 수 있게 그 판의 가짜 토큰을
`fake-token.txt` 에 둔다. 시험 밖에서는 쓰지 않는다.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

QR = ["█▀▀▀▀▀█ ▄▀▄ █▀▀▀▀▀█",
      "█ ███ █ ▀▄▀ █ ███ █",
      "▀▀▀▀▀▀▀ ▀ ▀ ▀▀▀▀▀▀▀"]
#: 환경에서 값까지 적는 이름 - 경로 · 주소 · 봉인 · instance 뿐이다(열쇠 · 비밀의 값이 아니다)
SHOWN = ("NABLA_FRAME_ANCESTORS", "PYTHON_KEYRING_BACKEND", "NABLA_CONTROL_PLANE_URL", "NABLA_CONNECTION_ID", "NABLA_CONNECTION_KEY_FILE",
         "NABLA_EMBED_SECRET_FILE", "NABLA_APP_ORIGINS", "NABLA_ENGINE_INSTANCE")
#: 값을 받지 않는 플래그
SWITCHES = ("exit-on-stdin-eof",)


def _args(argv: list[str]) -> dict[str, str]:
    out, i = {"command": argv[0] if argv else ""}, 1
    while i < len(argv):
        name = argv[i].lstrip("-")
        if name in SWITCHES:
            out[name] = "true"
            i += 1
            continue
        if i + 1 < len(argv):
            out[name] = argv[i + 1]
        i += 2
    return out


def _impostor(home: str) -> object:
    """이 프로세스의 건강이 대신 말할 instance - 홈의 `fake-impostor.json` 이 이 pid 를 가리킬 때만. 아니면 `_SAME`."""
    try:
        with open(os.path.join(home, "fake-impostor.json"), encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return _SAME
    return doc.get("instance") if isinstance(doc, dict) and doc.get("pid") == os.getpid() else _SAME


_SAME = object()


def _lifeline(home: str, ignore: bool) -> None:
    """수명 신호 - stdin 을 끝까지 읽어 버리고, 닫히면 진짜 엔진처럼 정리한 뒤 130 으로 끝난다(`ignore_stdin` 이면 그대로 남는다)."""
    try:
        while sys.stdin.buffer.read(65536):
            pass
    except (OSError, ValueError):
        pass
    if ignore:
        return
    _append(os.path.join(home, "fake-exits.jsonl"), {"pid": os.getpid(), "how": "stdin"})
    os._exit(130)


def _append(path: str, doc: dict) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(doc) + "\n")


def _lock(path: str):
    """홈의 소유 락 - 진짜 엔진의 `server-owner.sqlite` 대신 파일 바이트 락이다. 쥔 프로세스가 죽으면 OS 가 푼다."""
    handle = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")            # 진짜 엔진(node)처럼 - 기본값이 cp949 인 한국어 Windows 는 QR 줄을 찍다 죽는다
    args = _args(argv)
    home, port = args["base-dir"], int(args["port"])
    try:
        with open(os.path.join(home, "fake-engine.json"), encoding="utf-8") as handle:
            plan = json.load(handle)
    except OSError:
        plan = {}
    # 굽힌 엔진처럼 자기 층의 판을 말한다(`<층>/server/apps/server/dist/bin.mjs` 에서 네 칸 위의 매니페스트) - `version` 이 있으면 그 판
    layer = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    try:
        with open(os.path.join(layer, ".nabla-engine.json"), encoding="utf-8") as handle:
            baked = json.load(handle).get("version")
    except (OSError, ValueError):
        baked = None
    version = plan.get("version", baked or "0.0.0-unknown")
    env_names = sorted(os.environ)
    _append(os.path.join(home, "fake-starts.jsonl"), {
        "pid": os.getpid(), "port": port, "argv": argv, "cwd": os.getcwd(), "env": env_names,
        "values": {name: os.environ.get(name) for name in SHOWN},
        "path_head": (os.environ.get("PATH") or "").split(os.pathsep)[0]})
    if plan.get("exit") is not None:
        return int(plan["exit"])
    instance = plan["instance"] if "instance" in plan else os.environ.get("NABLA_ENGINE_INSTANCE")
    userdata = os.path.join(home, "userdata")
    os.makedirs(userdata, exist_ok=True)
    owner = _lock(os.path.join(userdata, "fake-owner.lock"))
    if owner is None:
        print("A server already owns this home.", file=sys.stderr, flush=True)
        return 78
    # 홈을 쥔 뒤에만 - stdin 읽기에 막힌 데몬 스레드를 둔 채 인터프리터가 끝나면(위의 78) Windows 에서 접근 위반으로 죽는다
    if args.get("exit-on-stdin-eof") == "true":
        threading.Thread(target=_lifeline, args=(home, bool(plan.get("ignore_stdin"))), daemon=True).start()
    time.sleep(float(plan.get("delay", 0)))
    secret_file = os.environ.get("NABLA_EMBED_SECRET_FILE")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status: int, doc: dict) -> None:
            data = json.dumps(doc).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/nabla/health":
                doc = {"ok": True, "product": "Nabla", "version": version}
                if not plan.get("omit_instance"):
                    impostor = _impostor(home)
                    doc["instance"] = instance if impostor is _SAME else impostor
                self._send(200, doc)
            else:
                self._send(404, {})

        def do_POST(self):
            if self.path != "/api/nabla/embed-ticket":
                self._send(404, {})
                return
            try:
                with open(secret_file or "", encoding="utf-8") as handle:
                    expected = handle.read().strip()
            except OSError:
                expected = ""
            ok = bool(expected) and self.headers.get("X-Nabla-Embed-Secret") == expected
            _append(os.path.join(home, "fake-tickets.jsonl"), {"ok": ok})
            if ok:
                self._send(200, {"path": "/#token=one-time-test", "expiresAt": "2026-11-17T00:02:00Z"})
            else:
                self._send(401, {"error": {"code": "embed_secret_invalid", "message": "no"}})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    with open(os.path.join(userdata, "server-runtime.json"), "w", encoding="utf-8") as handle:
        json.dump({"version": 1, "pid": os.getpid(), "port": port, "origin": f"http://127.0.0.1:{port}",
                   "startedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}, handle)
    token = "fake" + secrets.token_hex(12)
    with open(os.path.join(home, "fake-token.txt"), "w", encoding="utf-8") as handle:
        handle.write(token)
    pairing = f"http://127.0.0.1:{port}/pair#token={token}"
    for line in ["Nabla chat engine is ready.", f"Connection string: http://127.0.0.1:{port}", f"Token: {token}",
                 f"Pairing URL: {pairing}", f"App link: nabla-engine://pair?url={pairing}", "", *QR, ""]:
        print(line, flush=True)
    time.sleep(0.3)                                                # stdout 의 토큰 줄을 감독이 먼저 읽게 - 본 값은 다른 줄기에서도 가린다
    print(f"later: the startup pairing token {token} expires in 5 minutes", file=sys.stderr, flush=True)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    if plan.get("stop_health_after") is not None:
        time.sleep(float(plan["stop_health_after"]))
        server.shutdown()
        server.server_close()
        while True:
            time.sleep(1)
    if plan.get("exit_after") is not None:
        time.sleep(float(plan["exit_after"]))
        os._exit(int(plan.get("exit_code", 0)))
    while True:
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
