"""채팅 엔진의 관리 모드(D659) — 데스크톱 앱의 백엔드가 엔진 층(`resources\\engine`)의 엔진을 띄우고 지키고 끈다.

셸(Electron main)은 엔진 층의 경로와 판의 기준 포트만 넘기고, 띄우기 · 건강 · 다시 띄우기 · 끄기는 이 모듈이 한다. 백엔드가 자기를 넣은 kill-on-close
Job(D117) 안에서 띄우므로 창 닫기 · 업데이트 설치 · 백엔드 충돌의 수명 규칙(D146 · D148)이 엔진에도 그대로 걸린다. 엔진마다 따로 kill-on-close 잡을 하나
더 두어(`_winexec.ProcessTree`) 다시 띄울 때 엔진의 자식(conpty 의 `OpenConsole.exe` 등)까지 트리째 끝낸다.

- **켜는 법.** 셸이 `--nabla-names` 로 넘긴 이름(serve 가 `note_launcher_names` 로 적는다)에 `NABLA_ENGINE_MANAGED` 가 있고 그 값이 `1` 일 때만 켠다.
  데이터 뿌리의 `.env` 한 줄로는 켜지지 않는다 - 개발 · 상주 백엔드는 serve 를 거치지 않아 그 기록이 비어 있다. 나머지 다섯(`NABLA_ENGINE_NODE` ·
  `NABLA_ENGINE_DIR` · `NABLA_ENGINE_HOME` · `NABLA_ENGINE_PORT` · `NABLA_ENGINE_DIGEST`)도 셸이 넘긴 이름이어야 한다.
- **내장 런타임(D685 M2.5).** 셸이 띄우지 않은 판(개발 · 상주 · 미리보기 백엔드)은 이 체크아웃의 엔진을 같은 감독으로 띄운다(`builtin_config`) - 스테이징 층
  (`desktop/staging/engine`, 자기 매니페스트로 파일 · node 를 맞댄다) 또는 모노레포 `runtime/` 의 서버 빌드(`apps/server/dist/bin.mjs` 와 그 곁의
  `claude-history-worker.mjs`, 판은 `apps/server/package.json`, node 는 `package.json` 의 `engines.node` 하나 - 엔진 웹은 화면 묶음이 굽는다). 켜지 않는 판은 셸이 띄운 백엔드(`NABLA_DESKTOP_SHELL=1` -
  층 · digest 가 빠진 설치본도 물러나지 않는다), 바깥 엔진을 가리킨 판(`NABLA_ENGINE_SERVER_ORIGIN` · `NABLA_ENGINE_WEB_ORIGIN` · `NABLA_RUNTIME_PROXY_TARGET` -
  그 엔진을 가로채지 않는다), 모의 · 시험(`NABLA_MOCK` · `PYTEST_CURRENT_TEST`), 끔(`NABLA_ENGINE_AUTOSTART=0` · `NABLA_ENGINE_DISABLE=1`), 자기 주소
  (`NABLA_API_BASE`)를 모르는 판(D645 - 짐작하지 않는다), 빌드나 node 후보가 없는 판, 빌드의 어느 칸이든 링크인 판(`plain_path` - 읽거나 띄우기 전에 잰다)이다.
  발견은 lifespan 기동이 부르므로 node 를 돌리지 않는다 - 후보만 싣고 감독 스레드가 판을 잰다(`Supervisor._pick_node`, 모두 합쳐 `node_search` 초). 서버는
  늘 `/api/runtime` 아래에서 돈다 - Nabla 의 네이티브 런타임(D685 M3)이 그 하나로 닿으므로 엔진 웹을 어떻게 구웠는지는 띄우는 판정에 들지 않는다. 홈은 데이터
  뿌리마다 하나인 `~/.nabla-runtime/<뿌리 이름>-<해시>` 다 - 데이터 뿌리 안(아래 「띄우기 전」 - 푼 자리로도 잰다)도 라이브 설치본 안도 아니다. 그 뒤의 규칙(홈
  확인 · setup · 수명 신호 · 잡 · 환경 · 건강 · 멈춤)은 데스크톱과 한 벌이다.
- **띄우기 전.** 홈이 라이브 T3 설치본(`%USERPROFILE%\\.t3`) 안이면 글자로 먼저 거절하고(그 뒤에 링크를 푼 자리도 잰다), 층을 셸이 믿는 값에 맞댄 뒤
  (`read_layer` - 매니페스트 바이트의 sha256 이 `NABLA_ENGINE_DIGEST` 이고, 층의 파일 하나하나와 띄울 node 가 매니페스트의 sha256 이다. node 를 처음
  돌리기 전이다) node 의 판을 재고, 더 새 앱이 쓴 홈(표지 `.nabla-managed.json`)이면 띄우지 않는다. 그다음 `chat_engine.setup(repair=False)` 를 프로세스 안에서
  부른다 - 사람이 끈 능력 · 거둔 열쇠는 다시 열지 않고 `refused` 로 선다(상주 띄우개의 `--no-repair` 와 같은 규칙).
- **포트.** 홈이 기억한 포트 → 기준 포트 → 10 칸씩 20 칸의 사다리. 라이브 T3 · 상주 · 개발판의 포트(`FORBIDDEN_PORTS`)는 묶어 보지도 찔러 보지도 않는다.
- **준비 · 건강.** 시작마다 새 instance(`NABLA_ENGINE_INSTANCE`)를 지어 엔진에 준다. `GET /api/nabla/health` 가 200 · `product: Nabla` · 층이 고정한
  판 · 그 instance 일 때 준비다(첫 시도 90초 - 빈 DB 의 마이그레이션, 그 뒤 30초). 다른 instance(또는 없음)의 답은 그 포트를 잡은 남이라 준비가 아니다 -
  자기 엔진을 끝내고 실패로 센다(S6, 포크 계약 3). 그 뒤 15초마다 찔러 세 번 잇달아 실패하면 트리째 끝내고 다시 띄우고, 다른 instance 가 답하면 기다리지
  않고 곧바로 그렇게 한다. 예상하지 못한 종료(코드 0 포함 - 엔진의 Reclaim 은 다시 띄우기를 기대한다)는 0.5초에서 두 배씩 10초까지 기다린 뒤 다시
  띄우고, 준비 전에 세 번 잇달아 실패하면 `failed` 로 멈춘다. 60초 건강했으면 기다림을 처음으로 돌린다.
- **고아(종료 코드 78).** 홈의 `userdata\\server-runtime.json` 이 가리키는 살아 있는 프로세스가 이 층의 node 이고 그 기록보다 먼저 떴으면 자기 옛
  엔진이다 - 한 번만 끝내고 다시 띄운다. 아니면 남의 것이라 끝내지 않고 `refused` 다(셸의 `classifyHolder` 와 같은 원칙).
- **환경.** `cli_common.clean_env()` 에서 `NABLA_*` · `T3CODE_*` · `NABLAENGINE_*` · `CLAUDE_*` · `ANTHROPIC_*` · `ORCA_*` · `OP_SESSION_*`, 이름이 `_KEY` · `_TOKEN` ·
  `_SECRET` · `PASSWORD` · `_CREDENTIALS` · `_PWD` · `_PAT` · `_AUTHTOKEN` · `_AUTH` · `_DSN` · `_CONNECTION_STRING` 로 끝나는 것, `CLAUDECODE` · `AI_AGENT` ·
  `VITE_HTTP_URL` · `VITE_WS_URL` · `ELECTRON_RUN_AS_NODE` · `NODE_OPTIONS` · `PWD` · `OLDPWD` · `DATABASE_URL` · `BW_SESSION` · `SSH_AUTH_SOCK` · `GPG_AGENT_INFO` ·
  `DOCKER_AUTH_CONFIG` · `GIT_CONFIG_PARAMETERS`, 사용자 정보(`user:pass@`)를 실은 `_URL` · `_URI` 값(감싼 따옴표를 벗기고 잰다)을 더 걷고(프록시 이름은 사용자 정보를
  실었어도 둔다 - D659 2 「환경」)(띄우개 둘의 `scripts/windows/engine-guard.ps1` 과 같은 규칙 - 아래 `STRIPPED_*`) 엔진의 이름(setup 이 찍는 다섯 · `NABLA_FRAME_ANCESTORS`)과 키링 봉인을 싣는다. 사람이 다른 도구를 위해 둔 `NODE_OPTIONS`(`--inspect` 등)가 엔진에
  실리면 이 PC 의 어떤 프로세스든 그 디버거로 붙어 비용 문을 건너뛸 수 있다. PATH 앞에 묶은 node 를 두지 않는다 - 엔진은 자기 일꾼을
  `process.execPath` 로 띄운다.
- **기록.** 엔진의 stdout · stderr 는 시작 짝짓기 토큰 · 그 주소 · QR 을 가린 뒤에만 `<데이터 뿌리>\\logs\\engine.log` 에 쓰고(5 MB 에서
  `engine.history.log` 로 한 벌), 준비되면 `<데이터 뿌리>\\engine.json`(셸이 PID · 출처를 읽는다)과 홈의 표지를 쓴다. 열쇠 · 비밀은 경로로만 넘기고
  이 모듈은 그 값을 읽지 않는다. embed 비밀을 받은 엔진은 시작 짝짓기 토큰을 만들지 않으므로(포크 계약 6) 가리기는 겹 막이다.
- **수명 신호(S6).** 엔진을 `serve --exit-on-stdin-eof` 로 띄우고 그 stdin 파이프의 쓰는 끝을 쥔다. 이 백엔드가 죽으면 OS 가 파이프를 닫아 엔진이 스스로
  끝난다 - Job(D117)이 없는 자리(POSIX)에서도 엔진이 백엔드보다 오래 살지 않는다.
- **멈춤.** 백엔드의 lifespan 종료가 `stop()` 을 부른다 - 수명 신호를 먼저 닫아 엔진이 provider 세션을 멈추고 DB 를 닫은 뒤 스스로 끝나기를 5초까지 기다리고,
  그 뒤에 트리째 끝낸다(남은 자식까지). 모두 8초 안에 돌아온다(셸의 정상 종료 상한 20초 안).

`status()` 의 `managed` 칸 · embed 의 문은 `backend/chat_engine.py` 가 이 모듈의 `view()` · `engine_alive()` 로 짓는다 - 엔진이 살아 있고 그 포트의 건강이
감독이 준 instance 를 말할 때만 embed 비밀을 보낸다(죽은 사이 같은 포트를 남이 잡았을 때 그쪽에 비밀이 가지 않게). instance 는 건강 답으로 누구에게나
보이므로 그것만으로는 되풀이하는 가로채기를 막지 못한다 - 그래서 비밀을 싣는 연결은 모든 모드에서 그 연결의 저쪽 끝이 이 OS 사용자의 프로세스인지를 OS 의
연결표로 잰 뒤에만 쓴다(`chat_engine.secret_client` · `backend/loopback_peer.py`, 데스크톱 설계 §16 의 6).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from backend import layer_files

_log = logging.getLogger("nabla.engine")

# ── 이름과 기본값 ──────────────────────────────────────────────────────────────
MANAGED_ENV = "NABLA_ENGINE_MANAGED"
NODE_ENV = "NABLA_ENGINE_NODE"
DIR_ENV = "NABLA_ENGINE_DIR"
HOME_ENV = "NABLA_ENGINE_HOME"
PORT_ENV = "NABLA_ENGINE_PORT"
#: 층을 믿는 값 - 층 매니페스트 바이트의 sha256. 설치본은 빌드가 셸의 패키지 정체성(app.asar 안의 package.json 의 `nablaDesktop.engineLayer`)에 실은 값이다
#: (`desktop/src/layout.js` 의 engineTrust, R2 P2). 층 옆의 매니페스트는 스스로를 증명하지 못한다 - 매니페스트와 파일을 함께 바꾸면 그 대조만으로는 지난다
DIGEST_ENV = "NABLA_ENGINE_DIGEST"
#: 셸이 엔진 층이 있을 때만 싣는 여섯 이름(`desktop/src/env.js` 의 `engineEnv`) - 모두 `--nabla-names` 로 와야 한다
SHELL_NAMES = (MANAGED_ENV, NODE_ENV, DIR_ENV, HOME_ENV, PORT_ENV, DIGEST_ENV)
API_BASE_ENV = "NABLA_API_BASE"                    # serve 가 묶은 포트로 올리는 이 백엔드의 출처
#: 어떤 판도 묶어 보지도 찔러 보지도 않는 포트 - 라이브 T3(3773 · 13773) · 상주 Nabla(8000 · 5173) · 개발 worktree(8100 · 5273) · 상주 · 개발 엔진(43773 · 43733)
FORBIDDEN_PORTS = frozenset({3773, 13773, 8000, 5173, 8100, 5273, 43773, 43733})
LADDER_STEP = 10                                   # 셸의 백엔드 사다리(`desktop/src/port.js`)와 같은 간격 · 칸 수
LADDER_SIZE = 20
MANIFEST = ".nabla-engine.json"                    # 엔진 층의 매니페스트(포크 계약 2a)
MARKER = ".nabla-managed.json"                     # 홈의 표지 - 마지막으로 쓴 앱 판 · 엔진 판 · 포트
STATE_FILE = "engine.json"                         # 데이터 뿌리의 상태 파일 - 셸이 엔진의 PID · 출처를 읽는다
LOG_NAME, HISTORY_NAME = "engine.log", "engine.history.log"
LOG_CAP = 5 * 1024 * 1024                          # 셸의 `backend.log` 와 같은 상한(`desktop/src/log.js`)
EXIT_STATE_DIR_OWNED = 78                          # 포크의 `SERVER_EXIT_CODE_STATE_DIR_OWNED` - 다른 서버가 그 홈을 쥐고 있다
SEALED_KEYRING = "keyring.backends.fail.Keyring"   # 엔진(과 엔진이 띄우는 이 venv 의 stdio 서버)은 주인의 OS 키링을 읽지 않는다
#: `nabla engine setup` 이 엔진에 주는 다섯(포크 계약 3절) - 경로와 주소뿐이다
ENGINE_NAMES = ("NABLA_CONTROL_PLANE_URL", "NABLA_CONNECTION_ID", "NABLA_CONNECTION_KEY_FILE", "NABLA_EMBED_SECRET_FILE", "NABLA_APP_ORIGINS")
FRAME_ANCESTORS_ENV = "NABLA_FRAME_ANCESTORS"
INSTANCE_ENV = "NABLA_ENGINE_INSTANCE"            # 시작마다 새로 짓는 표지 - 엔진의 건강이 그대로 말한다(포크 계약 3 · 6, S6)
CONNECT_TUNNEL_SECRET_ENV = "NABLA_CONNECT_TUNNEL_SECRET_FILE"
CONNECT_DIRECT_MODE_ENV = "NABLA_CONNECT_DIRECT_MODE"
CONNECT_ENV_NAMES = (CONNECT_TUNNEL_SECRET_ENV, CONNECT_DIRECT_MODE_ENV)
RUNTIME_BASE_PATH_ENV = "NABLA_RUNTIME_BASE_PATH"
#: 셸이 `NABLA_PATH_REFRESH=1` 을 넘겨(이 백엔드가 저장된 PATH 를 다시 읽었다) 엔진에 넘기는 PATH 가 이미 준비됐다는 표지(Windows 와 macOS, PATH 가 비지 않았을 때 `1`) -
#: 엔진은 이것을 보면 기동 때 PowerShell 로 PATH 를 다시 읽지 않고 알려진 CLI 경로만 프로세스 안에서 합친다.
SHELL_ENV_PREPARED_ENV = "NABLA_SHELL_ENV_PREPARED"
LIFELINE_FLAG = "--exit-on-stdin-eof"             # 엔진의 stdin 이 수명 신호다 - 감독이 쥔 파이프가 닫히면 엔진이 스스로 정리하고 끝난다(포크 계약 3)
#: `clean_env()` 뒤에 더 걷는 이름 - 띄우개 둘(`scripts/windows/engine-guard.ps1` 의 `Test-Stripped`)과 같은 규칙이다(시험이 두 구현을 맞댄다).
#: 띄우개는 `clean_env()` 없이 이 규칙 하나로 걷으므로 이름을 하나씩 적지 않고 이 PC 의 도구가 자격 · 세션 표지에 쓰는 꼴로 뺀다 - 띄운 에이전트 세션
#: (`CLAUDE_*` · `ANTHROPIC_*` - 메시징 토큰 · 인증 토큰), Orca 창(`ORCA_*` - 훅 · 실행 토큰), 흔한 자격 꼴(`*_KEY` 가 `*_API_KEY` 를 품는다).
#: 기본 계정의 폴더(`CLAUDE_CONFIG_DIR` - 자격이 아닌 경로)는 `CODEX_HOME` 처럼 둔다. 빼면 Agent Hub · 팀은 그 폴더의 계정으로, Chat 만 `~/.claude` 의
#: 다른 계정으로 돈다. 둘째 계정의 폴더는 엔진이 instance 마다 정한다(포크 계약 4 `homePath`)
#: 뒤 꼴의 `PASSWORD`(밑줄 없음)는 `PGPASSWORD` 를, `_PWD` 는 `MYSQL_PWD` 를, `_AUTHTOKEN` · `_AUTH` 는 npm 의 `npm_config__authToken` · `npm_config__auth` 를,
#: `_PAT` 는 `GITHUB_PAT` 같은 개인 접근 토큰을 잡는다. `OP_SESSION_*`(1Password CLI) · `BW_SESSION`(Bitwarden CLI)은 금고를 연 세션이고 `SSH_AUTH_SOCK` 은
#: ssh-agent 의 열쇠를 쓰게 하는 소켓이다. `DATABASE_URL` 은 값과 상관없이 뺀다(#663 R1 · 감사 B/P3). 재검토가 더한 것: `_DSN`(`SENTRY_DSN` 의 열쇠),
#: `_CONNECTION_STRING`(`AccountKey=`), `GPG_AGENT_INFO`(gpg-agent 소켓), `DOCKER_AUTH_CONFIG`(레지스트리 자격), `GIT_CONFIG_PARAMETERS`(`git -c` 의
#: `http.extraheader` bearer). 프록시(`HTTP_PROXY` · `HTTPS_PROXY` · `ALL_PROXY`)는 사용자 정보를 실었어도 둔다 - 엔진이 바깥에 닿는 길이다(D659 2 「환경」)
#: Git 의 실행 중 설정은 번호 붙은 꼴(`GIT_CONFIG_COUNT` · `GIT_CONFIG_KEY_<n>` · `GIT_CONFIG_VALUE_<n>`)로도 온다 - 물려받은 `http.extraHeader` 가 부모의
#: 인증 머리를 엔진에 싣는다(#663 재검토 R6-A A3). `GIT_CONFIG_PARAMETERS` 와 한 가족으로 모두 뺀다(`clean_env()` 도 같은 가족을 걷는다)
STRIPPED_PREFIXES = ("NABLA_", "T3CODE_", "NABLAENGINE_", "CLAUDE_", "ANTHROPIC_", "ORCA_", "OP_SESSION_", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
STRIPPED_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "PASSWORD", "_CREDENTIALS", "_PWD", "_PAT", "_AUTHTOKEN", "_AUTH", "_DSN", "_CONNECTION_STRING")
STRIPPED_NAMES = frozenset({"CLAUDECODE", "AI_AGENT", "VITE_HTTP_URL", "VITE_WS_URL", "ELECTRON_RUN_AS_NODE", "NODE_OPTIONS", "PWD", "OLDPWD",
                            "DATABASE_URL", "BW_SESSION", "SSH_AUTH_SOCK", "GPG_AGENT_INFO", "DOCKER_AUTH_CONFIG", "GIT_CONFIG_PARAMETERS",
                            "GIT_CONFIG_COUNT"})
#: 값으로 빼는 꼴 - 이름이 `_URL` · `_URI` 로 끝나고 값이 사용자 정보(`scheme://user:pass@host`)를 실은 주소면 뺀다(`REDIS_URL` 등의 비밀번호).
#: 공백과 값을 감싼 따옴표(Windows 의 `set NAME="..."` 실수)는 벗기고 잰다
STRIPPED_URL_SUFFIXES = ("_URL", "_URI")
_USERINFO_URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://[^/?#@\s]*@")
#: 꼴에 걸려도 두는 이름 - Windows 의 claude 가 Git Bash 를 찾는 사람의 설정과 기본 계정의 폴더(자격이 아닌 경로, `clean_env()` 도 둔다)
STRIPPED_KEPT = frozenset({"CLAUDE_CODE_GIT_BASH_PATH", "CLAUDE_CONFIG_DIR"})
BIN_PARTS = ("server", "apps", "server", "dist", "bin.mjs")
LIVE_INSTALL = ".t3"                               # 라이브 T3 설치본의 홈(`%USERPROFILE%\.t3`) - 어떤 판도 그 안을 홈으로 쓰지 않는다
#: 감독이 띄우는 엔진의 출처 - 셸이 넘긴 층(데스크톱) · 이 체크아웃의 스테이징 층 · 모노레포 `runtime/` 빌드(D685 M2.5)
DESKTOP, STAGED, RUNTIME = "desktop", "staged", "runtime"
REPO = Path(__file__).resolve().parents[1]
STAGED_PARTS = ("desktop", "staging", "engine")
RUNTIME_BIN_PARTS = ("apps", "server", "dist", "bin.mjs")
RUNTIME_WORKER_PARTS = ("apps", "server", "dist", "claude-history-worker.mjs")   # 서버 빌드가 진입점과 함께 쓰는 일꾼 - 빌드가 끝났다는 표시다
RUNTIME_PACKAGE_PARTS = ("apps", "server", "package.json")
NODE_NAME = "node.exe" if os.name == "nt" else "node"
#: 셸이 띄운 백엔드의 표지(`desktop/src/env.js` 의 `backendExtra` - 엔진 층이 있든 없든 싣는다). 셸이 띄웠으면 엔진은 셸의 몫이다 - 층 · digest 가 빠진
#: 설치본도 내장 런타임으로 물러나지 않는다
SHELL_ENV = "NABLA_DESKTOP_SHELL"
AUTOSTART_ENV, DISABLE_ENV = "NABLA_ENGINE_AUTOSTART", "NABLA_ENGINE_DISABLE"
AUTOSTART_OFF = frozenset({"0", "false", "off", "no"})
QUIET_ENVS = ("NABLA_MOCK", "PYTEST_CURRENT_TEST")   # 모의 · 시험 - 진짜 node 를 띄우지 않는다
#: 내장 런타임의 기준 포트 - 데스크톱 판의 기준(47221 · 47222 · 47223)과 10 칸 사다리가 겹치지 않는 자리
BUILTIN_PORT = 47224
BUILTIN_HOMES = ".nabla-runtime"                   # 내장 엔진의 홈들(`~/.nabla-runtime/<뿌리 이름>-<해시>`)
TOOLCHAIN_DIR = ".nabla-toolchain"                 # 상주 띄우개와 같은 자리(`node-v<판>-<플랫폼>`)
REINSTALL = "Reinstall Nabla."
BUILTIN_HINT = "Rebuild the chat runtime in runtime/ (or stage it again), or set NABLA_ENGINE_AUTOSTART=0, then restart Nabla."

STARTING, RUNNING, REFUSED, FAILED, STOPPED = "starting", "running", "refused", "failed", "stopped"
_NODE_VERSION_RE = re.compile(r"^v(\d+\.\d+\.\d+)$")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
#: 매니페스트의 파일 이름 - 층 안의 `/` 상대 경로(빈 조각 · `.` · `..` · 드라이브 · 역슬래시 · 제어 문자 없음)
_LAYER_REL_RE = re.compile(r"^(?!.*(?:^|/)\.{0,2}(?:/|$))[^\\:\x00-\x1f]{1,1024}$")
_ENGINE_VERSION_RE = re.compile(r"^[\x21-\x7e]{1,64}$")


@dataclass(frozen=True)
class Timings:
    """감독의 시계(초) - 시험이 줄인다. 값은 WS14 설계 §6 의 것이다."""
    first_ready: float = 90.0          # 이 감독의 첫 시도 - 빈 홈의 DB 마이그레이션
    ready: float = 30.0                # 그 뒤의 시도
    ready_poll: float = 0.25
    health_every: float = 15.0
    health_misses: int = 3
    backoff_first: float = 0.5         # 상류 데스크톱의 `calculateRestartDelay` 와 같은 값
    backoff_max: float = 10.0
    healthy_reset: float = 60.0
    start_misses: int = 3              # 준비 전에 잇달아 실패하면 `failed`
    again_first: float = 30.0          # 시간이 모자라 `failed` 로 멈춘 엔진을 스스로 다시 해 보기까지(D791) - 거듭하면 두 배씩
    again_max: float = 300.0
    node_probe: float = 10.0
    node_search: float = 15.0          # 모노레포 빌드의 node 후보를 모두 재는 상한 - 감독 스레드에서 돈다
    exit_wait: float = 5.0             # 끝낸 트리 · 옛 엔진이 사라지기를 기다리는 상한
    graceful: float = 5.0              # 수명 신호를 닫은 뒤 엔진이 스스로 끝나기를 기다리는 상한 - 그 뒤에 트리째 끝낸다
    stop: float = 8.0                  # lifespan 종료의 상한


#: 준비 기다리기의 처음 몇 번은 짧게 찌른다 - 엔진은 보통 1초 안에 듣기 시작한다. 그 뒤는 `Timings.ready_poll` 이고, 그보다 긴 칸은 그 값으로 줄인다
READY_RAMP = (0.025, 0.05, 0.1, 0.15, 0.25)
#: 준비 기다리기의 연결 상한 - 아직 듣지 않는 포트에 Windows 가 SYN 을 다시 보내는 동안(건강 상한 2초를 다 쓴다) 기다리지 않는다. 루프백의 리스너는 곧바로 받는다
READY_CONNECT = 0.15


@contextmanager
def quick_turns():
    """엔진을 띄우는 짧은 동안 스레드의 차례(GIL)를 빨리 넘긴다. 기본값 5ms 는 Windows 의 시계 눈금 때문에 15ms 까지 늘어나, 앱의 import 와 겹치면 작은 파일
    하나마다 그만큼 기다려 40ms 일이 300ms 가 된다. 프로세스 전체의 값이고, 늘 짧으면 셈이 많은 스레드끼리 서로를 자주 끊으므로 끝나면 되돌린다."""
    usual = sys.getswitchinterval()
    sys.setswitchinterval(0.0005)
    try:
        yield
    finally:
        sys.setswitchinterval(usual)


def ready_delay(polls: int, ready_poll: float) -> float:
    """`polls` 번째(0부터) 준비 찌르기 뒤에 쉴 초 - `READY_RAMP` 를 차례로 쓰되 `ready_poll` 보다 길게 쉬지 않고, 다 쓰면 `ready_poll` 이다."""
    return min(READY_RAMP[polls], ready_poll) if polls < len(READY_RAMP) else ready_poll


class EngineProblem(Exception):
    """띄우지 못한 까닭 하나 - `state` 는 `refused`(사람이 정한 것 · 남의 것이라 멈춘다) 또는 `failed`. 문장은 화면에 그대로 뜨는 영어다.
    `retry` 는 준비 전의 종료 · 시간 넘김처럼 다시 해 볼 만한 실패다(잇달아 세 번이면 그때 `failed`). `slow` 는 그 가운데 시간이 모자랐던 것이다 - PC 가
    한가해지면 저절로 낫는 실패라 `failed` 뒤에도 사람을 기다리지 않고 띄엄띄엄 다시 해 본다(D791)."""

    def __init__(self, state: str, code: str, message: str, hint: Optional[str] = None,
                 *, exit_code: Optional[int] = None, diagnostic: Optional[str] = None):
        super().__init__(message)
        self.state, self.code, self.message, self.hint = state, code, message, hint
        self.exit_code, self.diagnostic = exit_code, diagnostic
        self.retry = self.slow = False


def _failed(code: str, message: str, hint: Optional[str] = None,
            *, exit_code: Optional[int] = None, diagnostic: Optional[str] = None) -> EngineProblem:
    return EngineProblem(FAILED, code, message, hint, exit_code=exit_code, diagnostic=diagnostic)


def _too_slow(code: str, diagnostic: Optional[str] = None) -> EngineProblem:
    problem = _failed(code, "Chat engine did not start in time. Try again.", diagnostic=diagnostic)
    problem.retry = problem.slow = True
    return problem


def _refused(code: str, message: str, hint: Optional[str] = None) -> EngineProblem:
    return EngineProblem(REFUSED, code, message, hint)


# ── 셸이 넘긴 이름(serve 가 적는다) ─────────────────────────────────────────────
_LAUNCHER_LOCK = threading.Lock()
_LAUNCHER_NAMES: set[str] = set()


def _norm(name: str) -> str:
    return name.upper() if os.name == "nt" else name     # Windows 의 환경 변수 이름은 대소문자를 가리지 않는다


def note_launcher_names(names: Iterable[str]) -> None:
    """셸이 `--nabla-names` 로 넘긴 이름을 적는다 - serve 의 `publish_env` 만 부른다. `.env` 가 올린 이름은 여기 들지 않는다."""
    with _LAUNCHER_LOCK:
        _LAUNCHER_NAMES.update(_norm(name) for name in names if isinstance(name, str) and name)


def launcher_names() -> frozenset[str]:
    with _LAUNCHER_LOCK:
        return frozenset(_LAUNCHER_NAMES)


def _forget_launcher_names() -> None:
    """시험용 - 한 프로세스에서 여러 판을 재는 시험이 기록을 비운다."""
    with _LAUNCHER_LOCK:
        _LAUNCHER_NAMES.clear()


# ── 설정 ──────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Config:
    node: Optional[Path]   # 띄울 node - None 이면 감독 스레드가 `nodes` 가운데 층의 판인 첫 것을 고른다(모노레포 빌드)
    layer: Path
    home: Path
    port: int
    api_base: str          # 이 백엔드의 출처 - 엔진이 부르는 제어면이고 엔진을 틀에 넣는 앱 문서의 출처다
    digest: str            # 층을 믿는 값(`DIGEST_ENV`) - 층 매니페스트 바이트의 sha256. 데스크톱 출처만 쓴다
    source: str = DESKTOP  # 층을 읽는 규칙(`load_layer`)
    ancestors: str = ""    # 엔진을 틀에 넣어도 되는 출처 - 비면 이 백엔드의 출처 둘(`frame_ancestors`)
    nodes: tuple[Path, ...] = ()   # `node` 가 None 일 때 차례로 잴 후보
    repo: Optional[Path] = None    # 내장 런타임의 체크아웃 - 그 안의 node 후보(스테이징 층의 node)는 돌리기 직전에 `plain_path` 로 다시 잰다


def managed_requested() -> bool:
    """셸이 관리 모드를 켰는가 - `NABLA_ENGINE_MANAGED` 가 셸이 넘긴 이름이고 그 값이 `1` 이다."""
    return _norm(MANAGED_ENV) in launcher_names() and os.environ.get(MANAGED_ENV) == "1"


def config() -> Optional[Config]:
    """관리 모드의 설정 - 셸이 켜지 않았으면 None. 켰는데 이름이 빠졌거나 값이 틀리면 `EngineProblem`(failed)."""
    if not managed_requested():
        return None
    names = launcher_names()
    missing = [name for name in SHELL_NAMES[1:] if _norm(name) not in names or not (os.environ.get(name) or "").strip()]
    if missing:
        raise _failed("launch_settings", "The desktop app did not pass the chat engine settings: " + ", ".join(missing),
                      "Reinstall Nabla.")
    paths = {}
    for name in (NODE_ENV, DIR_ENV, HOME_ENV):
        path = Path(os.environ[name].strip())
        if not path.is_absolute():
            raise _failed("launch_settings", f"{name} must be an absolute path", "Reinstall Nabla.")
        paths[name] = path
    raw_port = os.environ[PORT_ENV].strip()
    port = int(raw_port) if raw_port.isdigit() else 0
    if not 0 < port <= 65535:
        raise _failed("launch_settings", f"{PORT_ENV} must be a TCP port", "Reinstall Nabla.")
    digest = os.environ[DIGEST_ENV].strip()
    if not _DIGEST_RE.fullmatch(digest):
        raise _failed("launch_settings", f"{DIGEST_ENV} must be the sha256 of the chat engine manifest", "Reinstall Nabla.")
    from backend.self_address import loopback_origin

    api_base = loopback_origin(os.environ.get(API_BASE_ENV))
    if api_base is None or not api_base.startswith("http://") or _origin_port(api_base) is None:
        raise _failed("launch_settings", "Nabla could not name its own loopback address for the chat engine")
    return Config(node=paths[NODE_ENV], layer=paths[DIR_ENV], home=paths[HOME_ENV], port=port, api_base=api_base, digest=digest)


def _origin_port(origin: str) -> Optional[int]:
    match = re.fullmatch(r"https?://[^/]+:(\d{1,5})", origin)
    return int(match.group(1)) if match else None


# ── 층 · 경로 확인 ────────────────────────────────────────────────────────────
_D684_RUNTIME_MARKERS = (
    b"connectProtocolVersion",
    b"NABLA_CONNECT_DIRECT_MODE",
    b"NABLA_CONNECT_TUNNEL_SECRET_FILE",
    b"connect_tunnel_invalid",
    b"connect_cookie_refused",
    b"connect_path_refused",
    b"--lan",
)


@dataclass(frozen=True)
class Layer:
    version: str           # 층이 고정한 엔진 판 - 건강 답의 `version` 이 이것이어야 준비다
    node_version: str      # 층을 구운 Node 판(매니페스트의 `node.version`)
    bin: Path
    connect_protocol: Any = None        # 매니페스트가 적은 `connectProtocolVersion` - 없으면 None 이고 번들이 말한다
    verified_layer_node: bool = False

    @cached_property
    def supports_connect(self) -> bool:
        """맞대기를 마친 이 빌드가 D684(--lan Mode 4 / Mode 3)를 지원하는가 - 닫힌 쪽으로 판정한다. 번들을 뒤지는 일이라(0.3초) 물을 때만 한다 - 다른 기기에
        직접 여는 모드(`private`)가 아니면 아무도 묻지 않는다."""
        stated = self.connect_protocol
        if stated is not None:
            return isinstance(stated, int) and not isinstance(stated, bool) and stated >= 1
        return _dist_supports_connect(self.bin.parent)


def _dist_supports_connect(dist_dir: Path) -> bool:
    """빌드된 서버(`apps/server/dist`)의 번들이 D684 의 표지를 모두 싣는가."""
    if not dist_dir.is_dir():
        return False
    remaining = set(_D684_RUNTIME_MARKERS)
    try:
        for entry in sorted(dist_dir.glob("*.mjs")):
            if not entry.is_file() or entry.is_symlink():
                continue
            blob = entry.read_bytes()
            matched = {marker for marker in remaining if marker in blob}
            remaining -= matched
            if not remaining:
                return True
    except OSError:
        return False
    return False


_DAMAGED = ("The chat engine files in this app are missing or damaged", REINSTALL)
#: 층이 이 판의 매니페스트와 어긋났다 - 바뀐 · 빠진 · 더한 파일, 링크, 다른 node, 믿는 값과 다른 매니페스트. 옛 판을 지우지 못한 설치 위에 새 판을 덮어 풀면
#: 옛 판의 번들 조각이 더한 파일로 남는다(2026-12-11) - 심은 파일과 가려낼 수 없어 똑같이 거절하되, 문장은 둘 다에 참인 "맞지 않는다"로 말한다
_ALTERED = ("The chat engine files don't match this version of Nabla, so Nabla did not start them", REINSTALL)
_NAMED = 5                                         # 거절 기록이 갈래마다 적는 이름의 수 - 나머지는 수로만 적는다


#: 파일이 이보다 많은 층은 다른 프로세스가 훑고 잰다. 작은 층은 프로세스를 띄우는 값이 더 크다
APART_FILES = 100
APART_SEC = 60.0
APART_SCRIPT = Path(__file__).with_name("layer_files.py")


def _measure_apart(layer: Path, listed: list[str]) -> Optional[dict[str, Any]]:
    """다른 프로세스가 잰 답(`layer_files.measure`) - 띄우지 못했거나, 시간을 넘겼거나, 답이 온전하지 않으면 None 이고 부른 쪽이 스스로 잰다."""
    from backend import _winexec

    flags = _winexec.NO_WINDOW | _winexec.ABOVE_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0
    try:
        done = subprocess.run([sys.executable, "-I", "-S", "-B", str(APART_SCRIPT), str(layer), MANIFEST], input=json.dumps(listed).encode(),
                              capture_output=True, timeout=APART_SEC, creationflags=flags, check=True)
        seen = json.loads(done.stdout)
        if seen["link"] is not None or (set(seen["hashes"]) == set(listed) & set(seen["found"])
                                        and all(sha is None or _DIGEST_RE.fullmatch(sha) for sha in seen["hashes"].values())):
            return seen
        reason = "incomplete answer"
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        reason = type(exc).__name__
    _log.info("the chat engine files are checked in this process (%s)", reason)
    return None


def _measure(layer: Path, listed: list[str]) -> tuple[set[str], dict[str, str]]:
    """층에 있는 모든 파일의 이름과, 그 가운데 `listed` 에 든 것의 sha256. 링크 · 접합점(junction)이 하나라도 있으면 손댄 층이다 - 설치 파일은 링크를 싣지
    못하고, 링크는 층 밖의 파일을 층의 이름으로 들인다. 읽지 못한 파일은 그 `OSError` 다."""
    seen = _measure_apart(layer, listed) if len(listed) >= APART_FILES else None
    if seen is None:
        seen = layer_files.measure(str(layer), listed, MANIFEST)
    if seen["link"] is not None:
        raise _failed("engine_layer", *_ALTERED, diagnostic=f"link in the layer: {_shown(seen['link'])}")
    return set(seen["found"]), {rel: sha or layer_files.sha256(layer / rel) for rel, sha in seen["hashes"].items()}


def _shown(rel: str) -> str:
    """기록에 적을 층 안의 이름 - 출력할 수 없는 글자는 `?`, 긴 이름은 줄인다(파일 이름이 기록의 줄을 깨지 못하게)."""
    text = "".join(ch if ch.isprintable() else "?" for ch in rel)
    return text if len(text) <= 120 else text[:117] + "..."


def _drift(extra: list[str], missing: list[str], changed: list[str], node_differs: bool) -> str:
    """층이 매니페스트와 어긋난 모양 - 거절의 까닭(`EngineProblem.diagnostic`, 엔진 기록에 실린다). 갈래마다 수와 앞의 이름 몇(층 안의 `/` 상대 경로)이다."""
    def part(label: str, names: list[str]) -> str:
        more = f" +{len(names) - _NAMED} more" if len(names) > _NAMED else ""
        return f"{len(names)} {label}" + (f" [{', '.join(map(_shown, names[:_NAMED]))}{more}]" if names else "")
    return "; ".join([part("extra", extra), part("missing", missing), part("changed", changed), *(["node differs"] if node_differs else [])])


def _unreadable(exc: OSError, layer: Path, node: Optional[Path]) -> str:
    """읽지 못한 파일의 거절 까닭 - 층 안이면 그 상대 이름, 층 밖의 node 면 `the node binary` 다. 사용자 폴더가 든 절대 경로는 적지 않는다."""
    failed = Path(exc.filename) if isinstance(exc.filename, (str, os.PathLike)) else None
    if failed is not None and failed.is_relative_to(layer):
        rel = failed.relative_to(layer).as_posix()
        where = "the layer" if rel == "." else _shown(rel)
    elif failed is not None and failed == node:
        where = "the node binary"
    else:
        where = "a layer file"
    return f"{where} is unreadable ({type(exc).__name__})"


def read_layer(layer: Path, *, digest: str, node: Optional[Path] = None) -> Layer:
    """엔진 층을 셸이 믿는 값에 맞대고 매니페스트(포크 계약 2a)를 읽는다 - 엔진의 node 를 처음 돌리기(판 조회) 전에 부른다(R2 P2).

    1. 매니페스트 바이트의 sha256 이 `digest`(셸의 패키지 정체성이 고정한 값 - `DIGEST_ENV`)다. 매니페스트와 파일을 함께 바꾼 층은 여기서 걸린다.
    2. 층 아래 모든 파일이 매니페스트의 `files` 에 있고 그 sha256 이 맞다 - 빠진 · 더한 · 바뀐 파일, 링크가 없다. 진입점(`bin.mjs`)은 그 목록에 있어야 한다.
    3. 띄울 node(`node` - 셸이 넘긴 `NABLA_ENGINE_NODE`, 설치본에서는 층의 `node/node.exe`)의 sha256 이 매니페스트의 `node.sha256` 이다.

    막는 것은 빌드 · 설치 뒤에 층의 파일이 바뀐 경우다(설치 폴더는 같은 사용자가 쓸 수 있다). 막지 못하는 것: 서명 · 빌드 기계가 뚫린 경우(그 기계가 값을
    정한다), 같은 사용자가 셸의 패키지 정체성(시험판은 asar 검증 fuse 가 없다)이나 이 백엔드의 코드(`resources\\app` - 층처럼 낱개 파일이다)까지 바꾼 경우,
    잰 뒤 띄우기 전의 짧은 틈에 파일을 바꾸는 경우. 실패는 모두 `engine_layer` 이고 엔진을 띄우지 않는다. 판마다 층 전체(약 410 MB)를 다시 잰다 - 어긋나도
    끝까지 재서 거절의 까닭(`EngineProblem.diagnostic`)에 어긋난 모양을 싣는다(`_drift` - 층 안의 상대 이름만, 사용자 폴더는 적지 않는다)."""
    try:
        raw = (layer / MANIFEST).read_bytes()
    except OSError as exc:
        raise _failed("engine_layer", *_DAMAGED, diagnostic=f"manifest unreadable ({type(exc).__name__})") from None
    if not _DIGEST_RE.fullmatch(digest or ""):
        raise _failed("engine_layer", *_ALTERED, diagnostic="the app gave no trusted manifest digest")
    manifest_sha = hashlib.sha256(raw).hexdigest()
    if manifest_sha != digest:
        raise _failed("engine_layer", *_ALTERED, diagnostic=f"manifest sha256 {manifest_sha[:12]} is not the app's {digest[:12]}")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise _failed("engine_layer", *_DAMAGED, diagnostic="manifest is not JSON") from None
    node_info = doc.get("node") if isinstance(doc, dict) and isinstance(doc.get("node"), dict) else {}
    version = doc.get("version") if isinstance(doc, dict) else None
    listed = doc.get("files") if isinstance(doc, dict) else None
    if (not isinstance(doc, dict) or doc.get("schema") != 1 or doc.get("dirty") is not False
            or not isinstance(version, str) or not _ENGINE_VERSION_RE.fullmatch(version)
            or not isinstance(node_info.get("version"), str) or not re.fullmatch(r"\d+\.\d+\.\d+", node_info["version"])
            or not isinstance(node_info.get("sha256"), str) or not _DIGEST_RE.fullmatch(node_info["sha256"])
            or not isinstance(listed, dict) or "/".join(BIN_PARTS) not in listed
            or not all(isinstance(rel, str) and _LAYER_REL_RE.fullmatch(rel) and isinstance(sha, str) and _DIGEST_RE.fullmatch(sha)
                       for rel, sha in listed.items())):
        raise _failed("engine_layer", *_DAMAGED, diagnostic="manifest fields are malformed")
    try:
        found, hashed = _measure(layer, list(listed))
        node_rel = node.relative_to(layer).as_posix() if node is not None and node.is_relative_to(layer) else None
        verified_layer_node = node_rel in hashed            # 층의 목록에 든 node 는 위에서 쟀다 - 다시 읽지 않는다
        # 층의 목록에 든 node 가 층에 없으면(백신이 격리한 node.exe) 빠진 파일로 센다 - 읽지 못한 파일로 바꾸어 이름을 잃지 않는다
        missing_layer_node = node_rel is not None and node_rel in listed and node_rel not in found
        node_differs = (node is not None and not missing_layer_node
                        and (hashed[node_rel] if verified_layer_node else layer_files.sha256(node)) != node_info["sha256"])
    except OSError as exc:
        raise _failed("engine_layer", *_DAMAGED, diagnostic=f"engine {version}: {_unreadable(exc, layer, node)}") from None
    extra, missing = sorted(found - set(listed)), sorted(set(listed) - found)
    changed = sorted(rel for rel, actual in hashed.items() if actual != listed[rel])
    if extra or missing or changed or node_differs:
        raise _failed("engine_layer", *_ALTERED, diagnostic=f"engine {version}: {_drift(extra, missing, changed, node_differs)}")
    connect = doc.get("connectProtocolVersion")
    if connect is None and isinstance(doc.get("capabilities"), dict):
        connect = doc["capabilities"].get("connectProtocolVersion")
    return Layer(
        version=version,
        node_version=node_info["version"],
        bin=layer.joinpath(*BIN_PARTS),
        verified_layer_node=verified_layer_node,
        connect_protocol=connect,
    )


def plain_path(base: Path, *parts: str, directory: bool = False) -> Optional[Path]:
    """`base` 아래 `parts` 의 자리 - 없으면 None. `base` 부터 끝까지 칸마다 링크(심볼릭 링크 · junction 같은 재해석 지점)가 아니고, 끝이 보통 파일(`directory` 면
    폴더)이며, 운영체제가 푼 자리가 `base` 를 푼 자리 안일 때만 그 자리를 돌려준다. 아니면 `engine_layer` 실패다 - 열거나 node 로 띄우기 전에 잰다(빌드 밖의
    파일을 빌드의 이름으로 읽거나 띄우지 않는다)."""
    path, held = base, None
    for step in (None, *parts):
        path = path if step is None else path / step
        try:
            held = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            raise _failed("engine_layer", f"Nabla cannot read {path} in the built-in chat runtime, so it does not start it", BUILTIN_HINT) from None
        if stat.S_ISLNK(held.st_mode) or getattr(held, "st_file_attributes", 0) & 0x400:      # FILE_ATTRIBUTE_REPARSE_POINT - junction 도 여기 걸린다
            raise _failed("engine_layer", f"The built-in chat runtime holds a link ({path}), so Nabla does not start it", BUILTIN_HINT)
    kind_ok = stat.S_ISDIR(held.st_mode) if directory else stat.S_ISREG(held.st_mode)
    try:
        inside = _inside(Path(os.path.realpath(path)), Path(os.path.realpath(base)))
    except (OSError, ValueError):
        inside = False
    if not kind_ok or not inside:
        raise _failed("engine_layer", f"{path} is not a plain {'folder' if directory else 'file'} of the built-in chat runtime, so Nabla does not start it",
                      BUILTIN_HINT)
    return path


_NOT_BUILT = ("The built-in chat runtime in runtime/ is not built", BUILTIN_HINT)


def read_runtime(runtime: Path) -> Layer:
    """모노레포 `runtime/` 의 빌드 - 매니페스트가 없는 개발 빌드다. 판은 `apps/server/package.json` 의 `version`(엔진의 건강이 말하는 판 - 빌드에 박힌다),
    node 는 `package.json` 의 `engines.node` 하나(상주 띄우개와 같은 규칙)다. 서버 빌드의 일꾼(`claude-history-worker.mjs`)은 빌드가 끝났다는 표시로만 본다.
    읽는 · 띄우는 파일은 모두 `plain_path` 를 먼저 지난다."""
    found = {name: plain_path(runtime, *parts) for name, parts in (("root", ("package.json",)), ("server", RUNTIME_PACKAGE_PARTS),
                                                                    ("bin", RUNTIME_BIN_PARTS), ("worker", RUNTIME_WORKER_PARTS))}
    if None in found.values():
        raise _failed("engine_layer", *_NOT_BUILT)
    try:
        server = json.loads(found["server"].read_text(encoding="utf-8"))
        root = json.loads(found["root"].read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        raise _failed("engine_layer", "The built-in chat runtime's package files are missing or damaged", BUILTIN_HINT) from None
    version = server.get("version") if isinstance(server, dict) else None
    pinned = runtime_node_pin(root)
    if not isinstance(version, str) or not _ENGINE_VERSION_RE.fullmatch(version) or pinned is None:
        raise _failed("engine_layer", *_NOT_BUILT)
    return Layer(version=version, node_version=pinned, bin=found["bin"])


def runtime_node_pin(package: Any) -> Optional[str]:
    """`runtime/package.json` 의 `engines.node` 가 판 하나(`26.13.1` 꼴)면 그 판, 아니면 None."""
    engines = package.get("engines") if isinstance(package, dict) else None
    pinned = engines.get("node") if isinstance(engines, dict) else None
    return pinned if isinstance(pinned, str) and re.fullmatch(r"\d+\.\d+\.\d+", pinned) else None


def load_layer(cfg: Config) -> Layer:
    """감독이 띄울 층을 그 출처의 규칙으로 읽는다. 데스크톱은 셸이 믿는 값(`read_layer`)이다. 체크아웃의 스테이징 층은 믿는 값을 줄 셸이 없어 매니페스트 자신의
    sha256 으로 같은 대조(빠진 · 더한 · 바뀐 파일, 링크, node)를 한다 - 굽는 도중 · 덜 지운 층을 띄우지 않는다. 층 폴더와 매니페스트는 읽기 전에 `plain_path` 를
    지난다. 모노레포 빌드는 `read_runtime` 이다."""
    if cfg.source == RUNTIME:
        return read_runtime(cfg.layer)
    digest = cfg.digest
    if cfg.source == STAGED:
        layer = plain_path(cfg.layer.parent, cfg.layer.name, directory=True)
        manifest = plain_path(cfg.layer, MANIFEST) if layer is not None else None
        if manifest is None:
            raise _failed("engine_layer", *_DAMAGED, diagnostic="the staged layer or its manifest is missing")
        try:
            digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        except OSError as exc:
            raise _failed("engine_layer", *_DAMAGED, diagnostic=f"manifest unreadable ({type(exc).__name__})") from None
    return read_layer(cfg.layer, digest=digest, node=cfg.node)


def node_version(node: Path, *, env: dict[str, str], timeout: float) -> Optional[str]:
    """`node --version` 의 판(`26.13.1` 꼴) - 못 돌리거나 꼴이 아니면 None, `timeout` 초 안에 답하지 않으면 `TimeoutError`(PC 가 바쁜 것이지 판이 다른 것이
    아니다). 걷은 환경으로 돌린다(`NODE_OPTIONS` 없이)."""
    from backend import _winexec

    try:
        done = subprocess.run([str(node), "--version"], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              creationflags=_winexec.NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"{node.name} --version did not answer in {timeout:g}s") from None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return parse_node_version(done.stdout.decode("ascii", "replace")) if done.returncode == 0 else None


def parse_node_version(text: str) -> Optional[str]:
    match = _NODE_VERSION_RE.fullmatch((text or "").strip())
    return match.group(1) if match else None


def _inside(path: Path, parent: Path) -> bool:
    """글자로 잰 포함 - 파일 시스템에 묻지 않는다(Windows 는 대소문자를 가리지 않는다)."""
    child = os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")
    root = os.path.normcase(os.path.abspath(str(parent))).rstrip("\\/")
    return child == root or child.startswith(root + os.sep)


def check_home(home: Path, *, data_root: Path) -> None:
    """엔진 홈이 쓸 수 있는 자리인가 - 라이브 T3 설치본 안이면 거절(글자로 먼저, 그다음 링크를 푼 자리), 데이터 뿌리 안이면 실패다
    (데이터 뿌리는 백업 · 내보내기가 다루는 자리라 엔진의 비밀 · worktree 가 휩쓸린다 - 홈은 그 형제여야 한다).

    링크는 홈이 아직 없어도 푼다 - `realpath` 는 있는 조상까지 모든 칸의 junction · 심볼릭 링크 · 짧은 이름을 풀고 없는 나머지를 붙인다. 홈이 있을 때만
    풀면 부모 폴더가 설치본으로 가는 junction 일 때 감독이 그 아래에 홈을 지었다(#663 R1). 설치본 쪽도 푼 자리와 함께 잰다. 데이터 뿌리도 같다 - 조상이
    데이터 뿌리로 가는 junction 인 홈은 글자로는 형제여도 뿌리 안에 쓴다."""
    live = Path.home() / LIVE_INSTALL
    inside_root = ("launch_settings", "The chat engine home is inside Nabla's data folder", "Reinstall Nabla.")
    if _inside(home, live):
        raise _refused("live_install_home", "The chat engine home is inside the T3 Code install folder, so Nabla does not start it",
                       "Reinstall Nabla.")
    if _inside(home, data_root):
        raise _failed(*inside_root)
    try:
        real, live_real, root_real = (Path(os.path.realpath(path)) for path in (home, live, data_root))
    except (OSError, ValueError):
        raise _refused("live_install_home", "Nabla cannot tell where the chat engine home leads, so it does not start it", "Reinstall Nabla.")
    if _inside(real, data_root) or _inside(real, root_real):
        raise _failed(*inside_root)
    # Windows 에서 홈은 드라이브 경로여야 한다 - UNC 공유(`\\localhost\C$\...`) · `net use` 드라이브(`realpath` 가 UNC 로 푼다) · 장치 경로(`\\?\`)는
    # 설치본을 다른 글자로 불러 위 · 아래의 맞대기를 지나간다(#663 재검토)
    if os.name == "nt" and not (_drive_path(home) and _drive_path(real)):
        raise _refused("live_install_home", "The chat engine home is not a local drive path, so Nabla does not start it", "Reinstall Nabla.")
    if _inside(real, live) or _inside(real, live_real):
        raise _refused("live_install_home", "The chat engine home links into the T3 Code install folder, so Nabla does not start it",
                       "Reinstall Nabla.")
    found = _home_link(real)
    if found is not None:
        path, kind = found
        if kind == "hardlink":
            raise _refused("live_install_home",
                           f"The chat engine home holds a hard link ({path}) whose other name Nabla could not find in the first three levels of the home, "
                           "so Nabla does not start it",
                           f"Delete {path}: this removes only that name, and the file under its other name stays. Then start chat again.")
        if kind == "link":
            raise _refused("live_install_home", f"The chat engine home holds a link ({path}), so Nabla does not start it",
                           "Remove that link from the chat engine home (this removes only the link, not what it points to), or reinstall Nabla.")
        raise _refused("live_install_home", f"Nabla cannot tell whether {path} in the chat engine home is a link, so it does not start it",
                       "Check that you can read the chat engine home, or reinstall Nabla.")


def _drive_path(path: Path) -> bool:
    drive = os.path.splitdrive(os.path.abspath(str(path)))[0]
    return len(drive) == 2 and drive[1] == ":"


def _home_link(home: Path) -> Optional[tuple[Path, str]]:
    """있는 홈의 첫 두 칸(엔진이 DB · 설정 · 기록을 두는 `<home>/userdata/*`)에서 링크를 찾아 `(그 칸, 종류)` 를 돌려준다 - 종류는 `link`(심볼릭 링크 ·
    junction - 재해석 지점 모두), `hardlink`(홈 밖에 다른 이름이 있는 하드 링크), `unreadable`(열 수 없는 칸 - 거절한다).
    홈 자리를 풀어도 그 **안의** 링크는 엔진의 쓰기를 홈 밖(라이브 설치본의 DB 일 수도 있다)으로 보낸다(#663 재검토). 재해석 지점은 가리키는 곳을 따지지 않고
    링크면 거절한다. 하드 링크는 그 파일의 이름을 홈의 첫 세 칸에서 모두 찾으면 엔진 자신의 것이다 - 포크는 파일을 임시 이름으로 다 쓴 뒤 하드 링크로 내놓고
    임시 이름을 지우므로(`userdata/.environment-id-*` → `environment-id`, `userdata/.v2-import-<pid>-*/snapshot.sqlite` → `statev2.sqlite`) 그 사이에 엔진이
    끝나면 이름이 둘인 파일이 남고, 그것을 거절하면 엔진 자신의 정리가 돌기 전에 매번 멈췄다(감사 B/P3). 첫 세 칸에서 다 찾지 못한 이름은 홈 밖에 있다고
    본다(넷째 칸부터는 찾지 않으므로 홈 안 더 깊은 이름도 거절이다 - 닫힌 쪽).
    띄우개의 `Get-HomeLinkRefusal`(`scripts/windows/engine-guard.ps1`)과 같은 규칙이다."""
    try:
        top = list(os.scandir(home))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        return home, "unreadable"
    inner = _open_dirs(top)
    if isinstance(inner, Path):
        return inner, "unreadable"
    third: Optional[list[os.DirEntry]] = None
    for entry in top + inner:
        path = Path(entry.path)
        try:
            if _is_link(path):
                return path, "link"
            if entry.is_dir(follow_symlinks=False):
                continue
            # DirEntry.stat() 은 Windows 에서 st_nlink 를 0 으로 둔다 - lstat 으로 다시 읽는다
            st = os.lstat(path)
            if st.st_nlink < 1:
                return path, "unreadable"
            if st.st_nlink == 1:
                continue
            if third is None:
                opened = _open_dirs(inner)
                if isinstance(opened, Path):
                    return opened, "unreadable"
                third = opened
            names = 0
            for other in top + inner + third:
                other_path = Path(other.path)
                if other.is_dir(follow_symlinks=False) or _is_link(other_path):
                    continue
                same = os.lstat(other_path)
                if (same.st_dev, same.st_ino) == (st.st_dev, st.st_ino):
                    names += 1
            if names < st.st_nlink:
                return path, "hardlink"
        except OSError:
            return path, "unreadable"
    return None


def _open_dirs(entries: list[os.DirEntry]) -> list[os.DirEntry] | Path:
    """링크가 아닌 폴더들 안의 칸 - 열 수 없는 폴더가 있으면 그 자리(Path)를 돌려준다(거절). 링크 폴더는 열지 않는다(부른 쪽이 이미 거절한다)."""
    out: list[os.DirEntry] = []
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False) and not _is_link(Path(entry.path)):
                out.extend(os.scandir(entry.path))
        except OSError:
            return Path(entry.path)
    return out


def _is_link(path: Path) -> bool:
    st = os.lstat(path)
    return path.is_symlink() or bool(getattr(st, "st_file_attributes", 0) & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT


def read_marker(home: Path) -> Optional[dict[str, Any]]:
    try:
        doc = json.loads((home / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def marker_port(marker: Optional[dict[str, Any]]) -> Optional[int]:
    port = (marker or {}).get("port")
    return port if isinstance(port, int) and not isinstance(port, bool) and 0 < port <= 65535 else None


def check_marker(marker: Optional[dict[str, Any]], app_version: str) -> None:
    """더 새 앱이 쓴 홈이면 띄우지 않는다 - 엔진의 DB 마이그레이션은 되돌릴 수 없다(데이터 뿌리의 `root_newer` 와 같은 규칙, D147)."""
    from backend import bootstrap

    written = (marker or {}).get("appVersion")
    if isinstance(written, str) and written.strip() and bootstrap.version_key(written) > bootstrap.version_key(app_version):
        raise _refused("home_newer", f"Nabla {written[:40]} last used this chat engine, which is newer than this app ({app_version})",
                       "Update Nabla to use chat.")


# ── 포트 ──────────────────────────────────────────────────────────────────────
def candidates(base: int, remembered: Optional[int], avoid: Iterable[int] = ()) -> list[int]:
    """시도할 포트 차례 - 홈이 기억한 포트, 기준 포트, 사다리(기준 + 10 · 20 · … · 200). 금지 포트와 `avoid`(이 백엔드의 포트)는 뺀다."""
    avoid = set(avoid)
    out: list[int] = []
    for port in ([remembered] if remembered else []) + [base + LADDER_STEP * k for k in range(LADDER_SIZE + 1)]:
        if (isinstance(port, int) and not isinstance(port, bool) and 0 < port <= 65535 and port not in FORBIDDEN_PORTS
                and port not in avoid and port not in out):
            out.append(port)
    return out


def port_free(port: int) -> bool:
    """그 루프백 포트를 엔진이 묶을 수 있는가 - 누가 연결을 받으면 아니다(Windows 는 남이 `0.0.0.0:P` 를 쥐어도 `127.0.0.1:P` 바인드를 허락한다 -
    serve 의 `_someone_accepts` 와 같은 까닭), 그다음 잠깐 묶어 본다. `SO_EXCLUSIVEADDRUSE` 는 쓰지 않는다 - 직전 엔진이 남긴 TIME_WAIT 연결까지 막아
    다시 띄울 때마다 포트(곧 엔진 웹의 출처와 그 저장소)가 바뀐다. 금지 포트는 묻지도 않는다. 누가 받는지는 serve 와 같은 길(`loopback_listener` - Windows 의
    연결표, 모르면 짧게 찔러 보기)로 잰다."""
    if port in FORBIDDEN_PORTS:
        return False
    from backend.serve import _someone_accepts

    if _someone_accepts(port):
        return False
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            # POSIX 리스너와 같은 조건으로 검사해야 종료 직후 TIME_WAIT 만 남은 포트를 다시 쓴다.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def frame_ancestors(api_base: str) -> str:
    """엔진을 틀에 넣어도 되는 출처 - 이 앱 문서의 출처 둘(127.0.0.1 · localhost). 백엔드 포트가 사다리로 옮겨도 매 기동 그 값이다."""
    port = _origin_port(api_base)
    return f"http://127.0.0.1:{port} http://localhost:{port}"


# ── 환경 ──────────────────────────────────────────────────────────────────────
def stripped(name: str, value: Optional[str] = None) -> bool:
    """`clean_env()` 뒤에 더 걷는 이름인가 - 이름은 대소문자를 가리지 않는다. `value` 를 주면 `_URL` · `_URI` 이름의 사용자 정보 주소도 걷는다."""
    upper = name.upper()
    if upper in STRIPPED_KEPT:
        return False
    if upper.startswith(STRIPPED_PREFIXES) or upper.endswith(STRIPPED_SUFFIXES) or upper in STRIPPED_NAMES:
        return True
    return bool(value) and upper.endswith(STRIPPED_URL_SUFFIXES) and _USERINFO_URL_RE.match(value.strip().strip("\"'").strip()) is not None


def base_env() -> dict[str, str]:
    """엔진이 받는 바탕 환경 - Nabla 의 이름 · API 키 · 부모 세션 표지를 걷은 `clean_env()` 에서 `stripped` 이름을 더 걷는다. PATH 는 그대로다."""
    from backend.executor.adapters import cli_common

    return {name: value for name, value in cli_common.clean_env().items() if not stripped(name, value)}


# ── Nabla Connect 터널 비밀 · Direct 모드(D684) ───────────────────────────────
_CONNECT_SECRET_LOCK = threading.Lock()
_CONNECT_SECRET_BY_ROOT: dict[Path, tuple[Path, str]] = {}
_CONNECT_SECRET_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def connect_tunnel_secret_file(root: Optional[Path] = None) -> Path:
    """`<NABLA_ROOT>/config/connect/tunnel-secret` — 기동마다 한 번 생성되는 32바이트 16진수 비밀 파일."""
    from backend import storage

    base = Path(root) if root is not None else storage.root()
    return base / "config" / "connect" / "tunnel-secret"


def _write_connect_tunnel_secret(path: Path, secret: str) -> None:
    from backend import atomic_io

    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    else:
        try:
            from backend import private_paths

            private_paths.private_directory(path.parent)
        except OSError:
            pass
    atomic_io.write_text(path, secret + "\n", mode=0o600)
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def ensure_connect_tunnel_secret(root: Optional[Path] = None) -> tuple[Path, str]:
    """기동당 1개의 32바이트 난수 16진수 터널 비밀을 원자적으로 `0600` 파일에 쓰고 `(경로, 비밀)` 을 돌려준다."""
    path = connect_tunnel_secret_file(root).absolute()
    key = path.parent
    with _CONNECT_SECRET_LOCK:
        cached = _CONNECT_SECRET_BY_ROOT.get(key)
        if cached is not None and cached[0] == path and path.is_file():
            return cached
        secret = cached[1] if cached is not None else secrets.token_bytes(32).hex()
        _write_connect_tunnel_secret(path, secret)
        pair = (path, secret)
        _CONNECT_SECRET_BY_ROOT[key] = pair
        return pair


def rotate_connect_tunnel_secret(root: Optional[Path] = None) -> tuple[Path, str]:
    """엔진 기동·재기동마다 새 32바이트 난수 16진수 터널 비밀로 회전해 원자적으로 `0600` 파일에 쓴다."""
    path = connect_tunnel_secret_file(root).absolute()
    key = path.parent
    with _CONNECT_SECRET_LOCK:
        secret = secrets.token_bytes(32).hex()
        _write_connect_tunnel_secret(path, secret)
        pair = (path, secret)
        _CONNECT_SECRET_BY_ROOT[key] = pair
        return pair


def get_connect_tunnel_secret(root: Optional[Path] = None) -> str:
    """엔진과 호스트 터널 클라이언트가 공유하는 이번 기동의 64자리 16진수 터널 비밀."""
    env_path = (os.environ.get(CONNECT_TUNNEL_SECRET_ENV) or "").strip()
    if root is None and env_path:
        candidate = Path(env_path)
        if candidate.is_absolute() and candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8-sig").strip().lower()
                if _CONNECT_SECRET_HEX_RE.fullmatch(text):
                    return text
            except OSError:
                pass
    _, secret = ensure_connect_tunnel_secret(root)
    return secret


def connect_direct_mode(root: Optional[Path] = None) -> str:
    """`<NABLA_ROOT>/config/connect/connect.sqlite` 의 `direct_mode` 설정을 읽는다(`"private"` 아니면 `"off"`). 파일이 없으면 만들지 않는다."""
    from backend import storage

    base = Path(root) if root is not None else storage.root()
    db_path = base / "config" / "connect" / "connect.sqlite"
    if not db_path.is_file():
        return "off"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            row = conn.execute("SELECT value_json FROM settings WHERE key = 'direct_mode'").fetchone()
            if row and isinstance(row[0], str):
                val = json.loads(row[0])
                if val == "private":
                    return "private"
        finally:
            conn.close()
    except (sqlite3.Error, ValueError, OSError):
        return "off"
    return "off"


def shell_path_prepared() -> bool:
    """셸이 `NABLA_PATH_REFRESH=1` 을 넘겼고 이 백엔드가 저장된 PATH 를 실제로 읽어 반영했는가 - 참이면 엔진은 Windows 에서는 기본 PowerShell 조회만, macOS 에서는
    로그인 셸 조회(5초까지)를 건너뛴다. 이 백엔드의 셸 조회가 실패했으면 거짓이라 엔진이 스스로 다시 묻는다."""
    from backend import hostpath

    return ((os.name == "nt" or hostpath.IS_MAC) and _norm(hostpath.PATH_REFRESH_ENV) in launcher_names()
            and os.environ.get(hostpath.PATH_REFRESH_ENV) == "1" and hostpath.path_refreshed())


def engine_env(setup_env: dict[str, str], api_base: str, instance: str, *, root: Optional[Path] = None,
               direct_mode: Optional[str] = None, rotate_tunnel_secret: bool = False, ancestors: str = "") -> dict[str, str]:
    """엔진의 환경 - 바탕에 setup 이 찍은 다섯(경로와 주소), 틀 출처, 이 시작의 instance, Connect 터널 비밀 · 모드, 키링 봉인, 그리고 서버의 베이스
    경로(`/api/runtime` - Nabla 의 네이티브 런타임은 그 하나로 엔진에 닿는다, D685 M3). 서버의 쿠키 경로가 그 자리와 같아야 한다.
    PATH 에는 CLI 가 깔리는 폴더를 아직 없는 것까지 더한다(`hostpath.with_known_folders`) - 엔진은 켠 뒤로 PATH 를 다시 읽지 않는다."""
    from backend import hostpath

    env = {name: hostpath.with_known_folders(value) if name.upper() == "PATH" and value.strip() else value for name, value in base_env().items()}
    env.update({name: str(setup_env[name]) for name in ENGINE_NAMES})
    env[FRAME_ANCESTORS_ENV] = ancestors or frame_ancestors(api_base)
    env[INSTANCE_ENV] = instance
    secret_path, _ = rotate_connect_tunnel_secret(root) if rotate_tunnel_secret else ensure_connect_tunnel_secret(root)
    mode = direct_mode if direct_mode in ("off", "private") else connect_direct_mode(root)
    env[CONNECT_TUNNEL_SECRET_ENV] = str(secret_path)
    env[CONNECT_DIRECT_MODE_ENV] = mode
    from backend import chat_engine

    env[RUNTIME_BASE_PATH_ENV] = chat_engine.RUNTIME_BASE_PATH
    env["PYTHON_KEYRING_BACKEND"] = SEALED_KEYRING
    if shell_path_prepared() and any(value.strip() for name, value in env.items() if name.upper() == "PATH"):
        env[SHELL_ENV_PREPARED_ENV] = "1"
    return env


def foreign_answer(port: int, instance: Optional[str]) -> str:
    """그 포트에서 감독이 준 것이 아닌 instance 가 답했을 때의 문장 - instance 가 없으면 이 앱이 띄운 엔진이 아니거나 S6 전의 엔진 층이다."""
    if instance is None:
        return f"The program on the chat engine's port {port} did not report the instance Nabla started it with"
    return f"Another program answered on the chat engine's port {port} (another instance)"


# ── 짝짓기 토큰 가리기 ────────────────────────────────────────────────────────
# `serve` 는 시작할 때 한 번 쓰는 관리자 짝짓기 토큰(5분)과 그 주소 · QR 을 stdout 에 찍는다(포크의 `formatHeadlessServeOutput`). 상주 띄우개의
# `Hide-Credential`(`scripts/windows/serve-engine.ps1`)과 같은 규칙이다 - QR 줄(블록 글자뿐인 줄)은 버리고, `token:` · `pairing url:` · `app link:` 의
# 값과 `#token=` · `?token=` · `&token=` 의 값을 가리고, 한 번 본 토큰 값은 뒤의 줄에서도 가린다. 같은 시험 문장을 두 구현에 돌린다.
_QR_ROW = re.compile("^[\\s▀▄█]*[▀▄█][\\s▀▄█]*$")
# 줄을 먼저 고른다(#663 재검토 R6-A A4) - ANSI 이스케이프를 벗기고(`cli_common.ANSI_RE` 와 같은 꼴), 이름표는 줄 머리가 아니어도 알아본다(앞이 글자 · 숫자가
# 아닐 때). 기억하는 값은 줄 머리의 `token:` 값(길이와 상관없이 - 예전 규칙)과 줄 가운데의 `token:` 값 가운데 8자 이상인 것이다(`engine-guard.ps1` 과 같다)
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_SECRET_LABEL = re.compile(r"(?i)(^|[^A-Za-z0-9])((?:token|pairing ?url|app link)\s*:\s*)\S.*$")
_TOKEN_LABEL = re.compile(r"(?i)(^|[^A-Za-z0-9])token\s*:\s*(\S+)")
_TOKEN_AT_START = re.compile(r"(?i)^\s*token\s*:")
_REMEMBER_MID_LINE = 8
_TOKEN_PARAM = re.compile(r"(?i)([#?&]token=)[^&\s\"'<>]+")
HIDDEN = "<hidden>"


class Redactor:
    """한 엔진 기록의 가리개 - 본 토큰 값을 기억해 stdout · stderr 의 뒤의 줄에서도 가린다(스레드 둘이 나눠 쓴다)."""

    def __init__(self) -> None:
        self._seen: list[str] = []
        self._lock = threading.Lock()

    def line(self, text: str) -> Optional[str]:
        """가린 줄, 버릴 줄이면 None."""
        text = _ANSI.sub("", text)
        if _QR_ROW.match(text):
            return None
        with self._lock:
            # 줄의 모든 `token:` 이름표를 본다(R7-A F5) - 앞의 짧은 진단 이름표가 뒤의 짝짓기 알림을 가리지 않게. 짧은 값의 규칙은 이름표마다 따로 선다
            at_start = bool(_TOKEN_AT_START.match(text))
            for index, match in enumerate(_TOKEN_LABEL.finditer(text)):
                value = match.group(2)
                if ((index == 0 and at_start) or len(value) >= _REMEMBER_MID_LINE) and value not in self._seen:
                    self._seen.append(value)
            for value in self._seen:
                text = text.replace(value, HIDDEN)
        text = _SECRET_LABEL.sub(lambda m: m.group(1) + m.group(2) + HIDDEN, text)
        return _TOKEN_PARAM.sub(lambda m: m.group(1) + HIDDEN, text)


# ── 기록 파일 ─────────────────────────────────────────────────────────────────
class EngineLog:
    """`<데이터 뿌리>\\logs\\engine.log` - 엔진의 가린 출력과 감독의 줄. 5 MB 를 넘으면 `engine.history.log` 로 한 벌만 넘긴다(셸의 `backend.log`
    와 같은 규칙). 쓰기 실패는 삼킨다 - 기록 때문에 엔진의 출력 파이프가 막히면 안 된다(읽기는 계속 비운다)."""

    def __init__(self, path: Path, *, cap: Optional[int] = None):
        self.path, self.history = path, path.with_name(HISTORY_NAME)
        self.cap = LOG_CAP if cap is None else cap
        self._lock = threading.Lock()
        self._handle: Any = None
        self._closed = False

    def _rotate(self) -> None:
        from backend import atomic_io

        try:
            if self.path.stat().st_size > self.cap:
                atomic_io.replace(self.path, self.history)
        except OSError:
            pass                                             # 없는 파일(처음) · 쥐여 있는 history - 이어서 쓴다

    def _open(self, *, rotate: bool) -> None:
        self._close()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if rotate:
                self._rotate()
            self._handle = open(self.path, "ab")
        except OSError:
            self._handle = None

    def open(self) -> None:
        """새 시도의 머리 - 상한을 넘었으면 넘기고 이어 쓴다."""
        with self._lock:
            if not self._closed:
                self._open(rotate=True)

    def write(self, text: str) -> None:
        with self._lock:
            if self._closed:
                return
            if self._handle is None:
                self._open(rotate=False)
                if self._handle is None:
                    return
            try:
                self._handle.write(text.encode("utf-8", "replace") + b"\n")
                self._handle.flush()
                if self._handle.tell() > self.cap:
                    self._open(rotate=True)
            except (OSError, ValueError):
                self._close()

    def note(self, text: str) -> None:
        self.write(f"----- {_now()} {text} -----")

    def _close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def close(self) -> None:
        """마지막 닫기 - 그 뒤의 쓰기(늦게 끝난 읽기 스레드)는 버린다."""
        with self._lock:
            self._closed = True
            self._close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_json(path: Path, doc: dict[str, Any]) -> None:
    from backend import atomic_io

    try:
        atomic_io.write_json(path, doc)
    except OSError as exc:
        _log.warning("chat engine: could not write %s (%s)", path.name, type(exc).__name__)


def _remove(path: Path) -> None:
    from backend import atomic_io

    try:
        atomic_io.unlink(path, missing_ok=True)
    except OSError:
        pass


# ── 프로세스 ──────────────────────────────────────────────────────────────────
def _image_of(pid: int) -> Optional[str]:
    """살아 있는 프로세스의 실행 파일 경로 - 모르면 None."""
    if sys.platform == "darwin":
        from backend import _macos

        try:
            return _macos.image(pid)
        except OSError:
            return None
    if os.name != "nt":
        try:
            return os.path.realpath(f"/proc/{pid}/exe")
        except OSError:
            return None
    import ctypes
    from ctypes import wintypes

    from backend import _winexec

    k = _winexec._kernel32()
    handle = k.OpenProcess(0x1000, False, int(pid))             # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        return buf.value if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else None
    finally:
        k.CloseHandle(handle)


def _same_file(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(str(b)))
    except OSError:
        return False


def _end_pid_tree(pid: int) -> None:
    """남은 프로세스 트리를 끝낸다(Windows `taskkill /T /F`) - 실패는 무시한다(뒤의 기다림이 잰다)."""
    from backend import _winexec

    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
                           creationflags=_winexec.NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    import signal

    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass


def _gone(pid: int, timeout: float) -> bool:
    from backend import procinfo

    deadline = time.monotonic() + timeout
    while procinfo.started_at(pid) is not None:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _parse_iso(text: Any) -> Optional[float]:
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class _Engine:
    """띄운 엔진 하나 - 프로세스, 그 시작의 instance, 엔진마다의 kill-on-close 잡, 출력을 비우는 읽기 스레드 둘. stdin 파이프의 쓰는 끝이 수명 신호다."""

    def __init__(self, proc: subprocess.Popen, tree: Any, port: int, instance: str):
        self.proc, self.tree, self.port, self.instance = proc, tree, port, instance
        self.origin = f"http://127.0.0.1:{port}"
        self.readers: list[threading.Thread] = []
        self.stop_reading = threading.Event()
        self.ready_at: Optional[float] = None

    def alive(self) -> bool:
        return self.proc.poll() is None

    def release(self) -> None:
        """수명 신호를 닫는다 - 엔진이 스스로 정리하고 끝나기 시작한다(포크의 `--exit-on-stdin-eof`). 몇 번 불려도 안전하다."""
        if self.proc.stdin is not None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass

    def terminate(self) -> None:
        """트리째 끝낸다 - Windows 에는 정상 종료 신호가 없다(상류 데스크톱도 SIGTERM 이 곧 강제 종료다). 잡을 못 끝내면 부모 링크로
        트리를 찾는다(POSIX 는 새 세션의 그룹)."""
        if self.tree is not None and self.tree.terminate():
            return
        # POSIX 는 start_new_session 으로 만든 그룹을 소유한다. 리더가 먼저 끝나도 자손은 남는다.
        if os.name != "nt" or self.alive():
            _end_pid_tree(self.proc.pid)
        try:
            self.proc.kill()
        except OSError:
            pass

    def wait(self, timeout: float) -> Optional[int]:
        try:
            return self.proc.wait(timeout=max(0.0, timeout))
        except subprocess.TimeoutExpired:
            return None

    def close(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        self.release()
        self.stop_reading.set()
        for reader in self.readers:
            reader.join(max(0.0, deadline - time.monotonic()))
        if self.tree is not None:
            self.tree.close()


# ── 감독 ──────────────────────────────────────────────────────────────────────
class Supervisor:
    """관리 모드의 엔진 하나를 지킨다 - 자기 스레드에서 띄우기 · 준비 · 건강 · 다시 띄우기를 돌고 `stop()` 에서 트리째 끝낸다."""

    def __init__(self, cfg: Config, *, root: Path, app_version: str, timings: Timings = Timings(), ground: Optional[threading.Event] = None):
        from backend import hostpath

        self.cfg, self.root, self.app_version, self.t = cfg, Path(root), app_version, timings
        self._ground = ground                                # 서면 띄워도 되는 문(`start`) - 없으면 바닥이 이미 서 있다
        self.log_path = hostpath.log_folder(self.root) / LOG_NAME
        self.state_path = self.root / STATE_FILE
        self._log = EngineLog(self.log_path)
        self._redactor = Redactor()
        self._lock = threading.RLock()
        self._state, self._code, self._message, self._hint = STARTING, None, None, None
        self._exit_code: Optional[int] = None
        self._version: Optional[str] = None
        self._node: Optional[Path] = cfg.node              # 이 시도에 띄울 node(`_pick_node`)
        self._engine: Optional[_Engine] = None
        self._ready_once = False
        self._stop = threading.Event()
        self._poke = threading.Event()                       # 멈춤 · 엔진 종료 · 다시 띄우기 청이 감독을 깨운다
        self._restart = False
        self._reload = False
        self._thread: Optional[threading.Thread] = None

    # ── 밖에서 부르는 것 ──
    def start(self) -> None:
        self._thread = threading.Thread(target=self._main, name="nabla-chat-engine", daemon=True)
        self._thread.start()

    def view(self) -> dict[str, Any]:
        """화면이 읽는 상태(`status().managed`) - 값(열쇠 · 비밀 · 토큰)은 싣지 않는다. `instance` 는 `chat_engine` 의 생존 확인 · embed 의 문만 쓰고 화면의
        상태에는 싣지 않는다."""
        with self._lock:
            engine = self._engine
            running = self._state == RUNNING and engine is not None
            return {"state": self._state, "code": self._code, "message": self._message, "hint": self._hint,
                    "exit_code": self._exit_code,
                    "origin": engine.origin if running else None, "port": engine.port if running else None,
                    "instance": engine.instance if running else None, "version": self._version, "log": str(self.log_path)}

    def engine_alive(self) -> bool:
        """준비된 엔진이 지금 살아 있는가 - embed 비밀은 이때만 보낸다."""
        with self._lock:
            return self._state == RUNNING and self._engine is not None and self._engine.alive()

    def process_alive(self) -> bool:
        """감독이 띄운 엔진 프로세스가 준비 여부와 무관하게 지금 살아 있는가 - 끝내기 · 업데이트 앞의 물음(`engine_threads.active_threads`)이 "엔진이 없으니 끊길
        차례도 없다" 고 말해도 되는지를 이것으로 정한다. 준비 전 · 건강을 잃은 채 살아 있는 엔진은 묻지 못하므로 그쪽은 모름이다."""
        with self._lock:
            return self._engine is not None and self._engine.alive()

    def process_instance(self) -> Optional[str]:
        """살아 있는 엔진 프로세스의 instance(시작마다 새로 짓는 표지) - 준비 여부와 무관하다. 프로세스가 없으면 None. 비용 문이 허락한 차례를 엔진 프로세스
        하나에 묶는 데 쓴다(`engine_threads.note_admitted_turn`) - 다시 띄운 엔진의 차례는 새 instance 아래에서 다시 허락받는다."""
        with self._lock:
            engine = self._engine
            return engine.instance if engine is not None and engine.alive() else None

    def running_engine_snapshot(self) -> Optional[dict[str, Any]]:
        """실행 중(`RUNNING`)인 엔진의 원자적 스냅샷(`origin`, `port`, `pid`, `instance`) - 준비 전이거나 종료됐으면 None."""
        with self._lock:
            engine = self._engine
            if self._state != RUNNING or engine is None or not engine.alive():
                return None
            return {
                "origin": engine.origin,
                "port": int(engine.port),
                "pid": int(engine.proc.pid),
                "instance": engine.instance,
            }

    def request_restart(self) -> bool:
        """`refused` · `failed` 로 멈춘 감독을 다시 시도하게 한다(사람이 다시 연 뒤). 멈춘 상태가 아니면 아무것도 하지 않는다."""
        with self._lock:
            if self._stop.is_set() or self._state not in (REFUSED, FAILED):
                return False
            self._restart = True
            self._set(STARTING)
        self._poke.set()
        return True

    def request_reload(self) -> bool:
        """실행 중인 엔진을 정상 종료(수명 신호) 후 새 Connect 설정(`direct_mode`/`--lan`)으로 다시 띄운다."""
        with self._lock:
            if self._stop.is_set() or self._state != RUNNING:
                return False
            self._reload = True
        self._poke.set()
        return True

    def stop(self, timeout: Optional[float] = None) -> None:
        """엔진을 끝내고 감독 스레드를 거둔다 - `timeout`(기본 8초) 안에 돌아온다. 몇 번 불려도 안전하다. 수명 신호를 먼저 닫아 엔진이 provider 세션을 멈추고
        DB 를 닫은 뒤 스스로 끝나게 하고(5초까지), 그 뒤에 트리째 끝낸다(남은 자식까지). 멈추는 중에는 감독 스레드가 엔진을 끝내지 않는다(`_drop_engine`)."""
        deadline = time.monotonic() + (self.t.stop if timeout is None else timeout)
        self._stop.set()
        self._poke.set()
        if self._ground is not None:
            self._ground.set()                               # 바닥을 기다리는 감독도 깨운다 - 멈춤을 보고 띄우지 않는다
        with self._lock:
            engine = self._engine
        if engine is not None:
            engine.release()
            engine.wait(min(self.t.graceful, max(0.0, deadline - time.monotonic())))
            engine.terminate()
            engine.wait(min(self.t.exit_wait, max(0.0, deadline - time.monotonic())))
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(max(0.0, deadline - time.monotonic()))
        if engine is not None:
            engine.close(max(0.0, deadline - time.monotonic()))
        _remove(self.state_path)
        with self._lock:
            self._engine = None
            self._set(STOPPED)
        self._log.close()

    # ── 상태 ──
    def _set(self, state: str, problem: Optional[EngineProblem] = None) -> None:
        hint = problem.hint if problem else None
        if hint == REINSTALL and self.cfg.source != DESKTOP:
            hint = BUILTIN_HINT                              # 내장 런타임은 설치본이 아니다 - 다시 굽거나 끄는 길을 말한다
        with self._lock:
            self._state = state
            self._code = problem.code if problem else None
            self._message = problem.message if problem else None
            self._hint = hint
            self._exit_code = problem.exit_code if problem else None

    def _wait(self, seconds: float) -> bool:
        """`seconds` 동안 쉰다 - 멈춤이면 True."""
        if seconds > 0:
            self._poke.wait(seconds)
        self._poke.clear()
        return self._stop.is_set()

    def _idle(self, again: Optional[float] = None) -> bool:
        """`refused` · `failed` 에서 사람의 다시 시도 청이나 멈춤을 기다린다 - `again` 초가 지나면 청이 없어도 다시 해 본다. 다시 시도면 False."""
        deadline = None if again is None else time.monotonic() + again
        while not self._stop.is_set():
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                self._set(STARTING)
                return False
            self._poke.wait(left)
            self._poke.clear()
            with self._lock:
                if self._restart:
                    self._restart = False
                    return False
        return True

    def _backoff(self, restarts: int) -> float:
        return min(self.t.backoff_first * (2 ** restarts), self.t.backoff_max)

    def _health(self, origin: str, *, connect: Optional[float] = None) -> Any:
        """그 출처의 건강 답(`chat_engine.EngineHealth` - 판 · instance), 닿지 않았으면 None. `connect` 는 연결 단계만의 상한이다(`_await_ready`)."""
        from backend import chat_engine

        return chat_engine.health_answer(origin, connect=connect)

    # ── 돌기 ──
    def _main(self) -> None:
        """감독 스레드 - 띄우고 지키고, 끝나면 기다림 뒤 다시 띄운다. `refused` · `failed` 에서는 사람의 다시 시도 청이나 멈춤을 기다린다. 준비된 엔진이
        `healthy_reset` 을 버티지 못하고 끝나기(코드 0 이 아닌 종료 · 건강 실패)를 잇달아 `start_misses` 번 하면 준비 전의 실패처럼 `failed` 로 멈춘다 -
        끝없이 다시 띄우면 Chat 탭이 Starting 과 죽은 틀 사이를 오가고 사람은 까닭을 보지 못한다. 코드 0(엔진의 Reclaim)은 세지 않는다."""
        restarts = misses = quick = waits = 0
        while not self._stop.is_set():
            try:
                ran, ended = self._run_once()
            except EngineProblem as problem:
                self._drop_engine()
                if self._stop.is_set():
                    break
                diag = f" ({problem.diagnostic})" if problem.diagnostic else ""
                self._log.note(f"{problem.state}: {problem.message}{diag}")
                _log.warning("chat engine %s (%s%s)", problem.state, problem.code, diag)
                if problem.retry:
                    misses += 1
                    if misses < self.t.start_misses:
                        # 준비 전의 종료 · 시간 넘김은 사다리 없이 다시 해 본다 - 세 번 잇달아면 멈춘다
                        self._set(STARTING, problem)
                        if self._wait(self._backoff(restarts)):
                            break
                        restarts += 1
                        continue
                self._set(problem.state, problem)
                misses = restarts = quick = 0
                again = min(self.t.again_first * 2 ** waits, self.t.again_max) if problem.slow else None
                waits = waits + 1 if problem.slow else 0
                if self._idle(again):
                    break
                continue
            except Exception as exc:  # noqa: BLE001 - 감독의 뜻밖의 실패가 백엔드를 죽이지 않고 화면에 까닭이 선다
                _log.exception("chat engine supervisor failed")
                self._drop_engine()
                if self._stop.is_set():
                    break
                self._set(FAILED, _failed("supervisor", "Chat engine failed. Try again.", "Restart Nabla.",
                                          diagnostic=type(exc).__name__))
                misses = restarts = quick = 0
                if self._idle():
                    break
                continue
            if self._stop.is_set():
                break
            # 준비됐던 엔진이 끝났다(예상하지 못한 종료 · 건강 실패) - 기다림 뒤 다시 띄운다. 60초 건강했으면 기다림을 처음으로 돌린다
            misses = waits = 0
            quick = 0 if ran >= self.t.healthy_reset or ended == 0 else quick + 1
            if quick >= self.t.start_misses:
                exit_code = ended if isinstance(ended, int) else None
                why = f"exit code {ended}" if isinstance(ended, int) else (ended or "unknown exit")
                if ended == "another program answered on its port":
                    message = "Chat engine port is in use. Try again."
                elif ended == "it stopped answering":
                    message = "Chat engine stopped responding. Try again."
                else:
                    message = "Chat engine stopped unexpectedly. Try again."
                problem = _failed("unstable", message, None, exit_code=exit_code, diagnostic=f"quick={quick} {why}")
                self._log.note(f"{problem.state}: {problem.message} ({problem.diagnostic})")
                _log.warning("chat engine %s (%s: %s)", problem.state, problem.code, problem.diagnostic)
                self._set(FAILED, problem)
                misses = restarts = quick = 0
                if self._idle():
                    break
                continue
            if ran >= self.t.healthy_reset or ended == 0:
                restarts = 0
            self._set(STARTING)
            if self._wait(self._backoff(restarts)):
                break
            restarts += 1
        self._drop_engine()

    def _run_once(self) -> tuple[float, Any]:
        """한 번 띄우고 준비를 기다린 뒤 끝날 때까지 지킨다 - 건강했던 초와 끝난 까닭(`_watch`)을 돌려준다. 띄우지 못했으면 `EngineProblem`."""
        cfg = self.cfg
        self._log.open()
        check_home(cfg.home, data_root=self.root)
        layer = load_layer(cfg)                                               # 층을 믿는 값에 맞댄다 - node 를 처음 돌리기 전이다(R2 P2)
        with self._lock:
            self._version = layer.version
        node = self._pick_node(layer)
        with self._lock:
            self._node = node
        with quick_turns():
            marker = read_marker(cfg.home)
            check_marker(marker, self.app_version)
            if self._ground is not None:
                self._ground.wait()                                           # 여기까지는 엔진의 파일만 읽는다. 다음부터 데이터 뿌리에 쓰고 이 환경을 물려준다
            if self._stop.is_set():
                raise _failed("stopping", "Nabla is closing")
            setup_env = self._setup()
        tried_orphan = False
        while True:
            with quick_turns():
                engine = self._launch(layer, setup_env, marker_port(marker))
            outcome = self._await_ready(engine, layer)
            if outcome == "ready":
                break
            self._drop_engine()
            if outcome == EXIT_STATE_DIR_OWNED:
                # 다른 서버가 이 홈을 쥐고 있다 - 자기 옛 엔진이면 한 번만 끝내고 기다림 없이 다시, 남의 것이면 끝내지 않고 거절한다
                if not tried_orphan and self._end_own_orphan():
                    tried_orphan = True
                    continue
                raise _refused("home_in_use", "Another chat engine uses this app's chat engine folder, so Nabla did not start a second one",
                               "Quit the other program that uses it, then restart Nabla.")
            if outcome == "timeout":
                raise _too_slow("not_ready")
            exit_code = outcome if isinstance(outcome, int) else None
            diagnostic = f"exit code {outcome}" if isinstance(outcome, int) else (None if isinstance(outcome, str) else "unknown exit")
            problem = _failed("not_ready", self._not_ready_message(outcome), None,
                              exit_code=exit_code, diagnostic=diagnostic)
            problem.retry = True
            raise problem
        self._ready(engine, layer)
        return self._watch(engine, layer)

    def _pick_node(self, layer: Layer) -> Path:
        """이 시도에 띄울 node. 정해진 node(데스크톱 · 스테이징 층)는 층의 판에 맞댄다(층이 sha256 으로 맞댄 node 면 돌려 보지 않는다). 모노레포 빌드는 후보 가운데
        판이 층의 판인 첫 것이다 - 이 감독 스레드에서 재므로 lifespan 기동과 `/health` 는 node 를 기다리지 않고, 후보 모두를 합쳐 `node_search` 초 안에 끝난다."""
        cfg = self.cfg
        if cfg.node is not None:
            if not layer.verified_layer_node:
                try:
                    seen = node_version(cfg.node, env=base_env(), timeout=self.t.node_probe)
                except TimeoutError as exc:
                    raise _too_slow("node_version", str(exc)) from None
                if seen != layer.node_version:
                    raise _failed("node_version", f"The chat engine needs Node {layer.node_version}, but {cfg.node.name} is "
                                                  f"{seen or 'not runnable'}", REINSTALL)
            return cfg.node
        deadline = time.monotonic() + self.t.node_search
        probe_env = base_env()
        late: Optional[str] = None                                            # 판을 못 잰 후보 - 그 가운데 맞는 판이 있을 수 있다
        for node in cfg.nodes:
            left = deadline - time.monotonic()
            if left <= 0 or self._stop.is_set():
                late = late or "ran out of time"
                break
            if cfg.repo is not None and _inside(node, cfg.repo):
                # 체크아웃 안의 후보는 발견 뒤에 링크로 바뀌었을 수 있다 - `--version` 을 돌리기 직전에 다시 잰다(링크면 실패, 없어졌으면 다음 후보)
                node = plain_path(cfg.repo, *node.relative_to(cfg.repo).parts)
                if node is None:
                    continue
            try:
                if node.is_file() and node_version(node, env=probe_env, timeout=min(self.t.node_probe, left)) == layer.node_version:
                    return node
            except TimeoutError as exc:
                late = str(exc)
        if late is not None:
            raise _too_slow("node_version", late)
        raise _failed("node_version", f"The chat engine needs Node {layer.node_version}, and Nabla found no Node of that version",
                      f"Put Node {layer.node_version} in ~/{TOOLCHAIN_DIR}/node-v{layer.node_version}-<platform> or on PATH, "
                      f"or set {AUTOSTART_ENV}=0, then restart Nabla.")

    def _not_ready_message(self, outcome: Any) -> str:
        if isinstance(outcome, str):
            return outcome
        return "Chat engine failed to start. Try again."

    def _setup(self) -> dict[str, str]:
        """`nabla engine setup --no-repair` 와 같은 준비 - 연결 · 첫 열쇠 · embed 비밀(있으면 그대로). 사람이 끈 능력 · 거둔 열쇠 · 철회한 연결은 거절이다."""
        from backend import chat_engine

        try:
            done = chat_engine.setup(repair=False, server=self.cfg.api_base)
        except chat_engine.EngineError as exc:
            if exc.status == 409:
                raise _refused(exc.code, exc.message, exc.hint) from None
            raise _failed(exc.code, exc.message, exc.hint) from None
        if done.get("changed"):
            self._log.note("chat engine setup: " + ", ".join(done["changed"]))
        return done["env"]

    def _pick_port(self, remembered: Optional[int]) -> int:
        for port in candidates(self.cfg.port, remembered, avoid=[_origin_port(self.cfg.api_base)]):
            if port_free(port):
                return port
        raise _failed("no_free_port", f"No free port for the chat engine (tried from {self.cfg.port})", "Restart Nabla.")

    def _launch(self, layer: Layer, setup_env: dict[str, str], remembered: Optional[int]) -> _Engine:
        """포트를 고르고 띄운다 - Windows 는 일시정지로 띄워 이 엔진만의 kill-on-close 잡에 넣은 뒤에 깨운다(잡에 들기 전에 손자가 생기는 틈이 없다).
        stdin 은 이 감독이 쓰는 끝을 쥔 파이프다(수명 신호 - 아무것도 쓰지 않고 멈출 때 닫는다). 시작마다 새 instance 를 짓는다.
        멈추는 중이면 띄우지 않는다 - 멈춤(`stop`)과 띄우기는 같은 잠금 아래에서 엔진을 넘겨받는다."""
        from backend import _winexec

        if self._stop.is_set():
            raise _failed("stopping", "Nabla is closing")
        port = self._pick_port(remembered)
        self.cfg.home.mkdir(parents=True, exist_ok=True)
        requested_direct_mode = connect_direct_mode(self.root)
        if requested_direct_mode == "private" and not layer.supports_connect:
            self._log.note(
                f"direct_mode=private refused for engine layer {layer.version}: "
                "artifact lacks verified D684 Connect capability; binding loopback only"
            )
            _log.warning(
                "chat engine layer %s lacks D684 Connect capability; binding loopback only instead of --lan",
                layer.version,
            )
            direct_mode = "off"
        else:
            direct_mode = requested_direct_mode
        if direct_mode == "private":
            argv = [str(self._node), str(layer.bin), "serve", "--base-dir", str(self.cfg.home), "--port", str(port),
                    "--lan", LIFELINE_FLAG]
        else:
            argv = [str(self._node), str(layer.bin), "serve", "--base-dir", str(self.cfg.home), "--host", "127.0.0.1", "--port", str(port),
                    LIFELINE_FLAG]
        instance = str(uuid.uuid4())
        env = engine_env(
            setup_env,
            self.cfg.api_base,
            instance,
            root=self.root,
            direct_mode=direct_mode,
            rotate_tunnel_secret=True,
            ancestors=self.cfg.ancestors,
        )
        self._log.note(f"engine start port={port} version={layer.version}")
        with self._lock:
            if self._stop.is_set():
                raise _failed("stopping", "Nabla is closing")
            try:
                if os.name == "nt":
                    proc = subprocess.Popen(argv, cwd=str(self.cfg.home), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE,
                                            # 화면이 기다리는 서버라 서버(`serve.raise_priority`)와 같은 칸에 둔다 - 엔진이 띄우는 에이전트는 물려받지 않는다
                                            creationflags=_winexec.NO_WINDOW | _winexec.CREATE_SUSPENDED | _winexec.ABOVE_NORMAL_PRIORITY_CLASS)
                    tree = _winexec.ProcessTree.attach(proc.pid, kill_on_close=True)
                    if tree is None or not _winexec.resume(proc.pid):
                        if tree is not None:
                            tree.terminate()
                            tree.close()
                        proc.kill()
                        proc.wait(timeout=self.t.exit_wait)
                        raise _failed(
                            "launch",
                            "Chat engine failed to start. Try again.",
                            diagnostic="process tree attach or resume failed",
                        )
                else:
                    proc = subprocess.Popen(argv, cwd=str(self.cfg.home), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, start_new_session=True)
                    tree = None
            except (OSError, subprocess.SubprocessError) as exc:
                from backend import api_errors
                raise _failed(
                    "launch",
                    "Chat engine failed to start. Try again.",
                    diagnostic=f"launch failed ({type(exc).__name__}): {api_errors.redact_log_text(str(exc))}",
                ) from None
            engine = _Engine(proc, tree, port, instance)
            self._engine = engine
        _log.info("chat engine started (pid %s, port %s)", proc.pid, port)
        for stream, prefix in ((proc.stdout, ""), (proc.stderr, "[stderr] ")):
            reader = threading.Thread(target=self._drain, args=(stream, prefix, engine), name="nabla-chat-engine-log", daemon=True)
            engine.readers.append(reader)
            reader.start()
        threading.Thread(target=self._watch_exit, args=(proc,), name="nabla-chat-engine-exit", daemon=True).start()
        return engine

    @staticmethod
    def _lines(stream: Any, stop: threading.Event):
        if os.name == "nt":
            yield from iter(lambda: stream.readline(65536), b"")
            return
        import select

        # 그룹 밖으로 나간 자손이 파이프를 물고 있어도 줄바꿈이나 EOF 를 무한정 기다리지 않는다.
        poller = select.poll()
        poller.register(stream, select.POLLIN)
        pending = bytearray()
        while True:
            if not poller.poll(100):
                if stop.is_set():
                    break
                continue
            data = stream.read1(65536)
            if not data:
                break
            pending.extend(data)
            start = 0
            while True:
                newline = pending.find(b"\n", start, start + 65536)
                if newline < 0 and len(pending) - start < 65536:
                    break
                end = newline + 1 if newline >= 0 else start + 65536
                yield pending[start:end]
                start = end
            del pending[:start]
            if stop.is_set():
                break
        if pending:
            yield pending

    def _drain(self, stream: Any, prefix: str, engine: _Engine) -> None:
        """출력 하나를 줄마다 가려 기록에 쓴다 - 기록을 못 써도 끝까지 비운다(엔진이 파이프에 막히지 않게). 뜨는 엔진이 말하면 감독의 다음 찌르기를 앞당긴다 -
        받기 시작한 그때 한 줄을 남기기 때문이다. 준비인지는 여전히 건강 답이 정한다."""
        try:
            # BufferedReader 의 락은 읽는 스레드만 잡는다. 감독 스레드의 close 가 join 기한을 넘기지 않게 한다.
            with stream:
                for raw in self._lines(stream, engine.stop_reading):
                    shown = self._redactor.line(raw.decode("utf-8", "replace").rstrip("\r\n"))
                    if shown is not None:
                        self._log.write(prefix + shown)
                    if engine.ready_at is None:
                        self._poke.set()
        except (OSError, ValueError):
            pass

    def _watch_exit(self, proc: subprocess.Popen) -> None:
        try:
            proc.wait()
        except Exception:  # noqa: BLE001
            pass
        self._poke.set()

    def _await_ready(self, engine: _Engine, layer: Layer) -> Any:
        """준비를 기다린다 - `ready`, 끝났으면 그 종료 코드, 시간을 넘기면 `timeout`, 다른 instance · 다른 판이 답하면 그 문장(그 엔진은 끝낸다).
        멈추는 중이면 엔진을 그대로 두고 그친다 - `stop()` 이 수명 신호를 닫아 거둔다."""
        limit = self.t.ready if self._ready_once else self.t.first_ready
        deadline = time.monotonic() + limit
        polls = 0
        while not self._stop.is_set():
            code = engine.proc.poll()
            if code is not None:
                engine.wait(self.t.exit_wait)
                return code
            seen = self._health(engine.origin, connect=READY_CONNECT)
            if seen is not None and seen.instance == engine.instance and seen.version == layer.version:
                return "ready"
            if seen is not None or time.monotonic() >= deadline:
                # 답은 했지만 감독이 준 instance 가 아니다(그 포트를 잡은 남 - 그쪽을 준비로 보면 embed 비밀이 그리 간다) · 이 층이 고정한 판이
                # 아니다(기다려도 바뀌지 않는다) · 시간을 넘겼다 - 끝내고 실패로 센다. 다음 시작은 그 포트가 막혔으면 사다리의 다른 칸을 고른다
                # 호출자의 _drop_engine 이 같은 기한 안에서 그룹과 파이프를 한 번만 거둔다.
                if seen is None:
                    return "timeout"
                if seen.instance != engine.instance:
                    return foreign_answer(engine.port, seen.instance)
                return f"The chat engine reported version {seen.version or 'unknown'}, but this app pins {layer.version}"
            self._poke.wait(ready_delay(polls, self.t.ready_poll))
            self._poke.clear()
            polls += 1
        raise _failed("stopping", "Nabla is closing")

    def _ready(self, engine: _Engine, layer: Layer) -> None:
        from backend import procinfo

        self._ready_once = True
        engine.ready_at = time.monotonic()
        _write_json(self.cfg.home / MARKER, {"appVersion": self.app_version, "engineVersion": layer.version, "port": engine.port})
        _write_json(self.state_path, {"pid": engine.proc.pid, "port": engine.port, "origin": engine.origin, "version": layer.version,
                                      "home": str(self.cfg.home), "started": procinfo.started_at(engine.proc.pid)})
        self._log.note(f"engine ready pid={engine.proc.pid} port={engine.port}")
        _log.info("chat engine ready (pid %s, port %s)", engine.proc.pid, engine.port)
        self._set(RUNNING)
        _notify_ready_callbacks()

    def _watch(self, engine: _Engine, layer: Layer) -> tuple[float, Any]:
        """준비된 엔진을 끝날 때까지 지킨다 - 15초마다 건강을 찌르고 세 번 잇달아 실패하면 트리째 끝낸다. 그 포트에서 다른 instance 가 답하면 기다리지 않고
        곧바로 끝낸다. 건강했던 초와 끝난 까닭을 돌려준다 - 종료 코드(모르면 None), 화면에 실을 영어 한 마디, 멈춤이면 None."""
        misses = 0
        ended: Any = None
        while True:
            stopping = self._wait(self.t.health_every)
            if stopping:
                break
            with self._lock:
                reloading = self._reload
                if reloading:
                    self._reload = False
            if reloading:
                self._log.note("restarting chat engine for Nabla Connect settings change")
                _log.info("chat engine restarting for Nabla Connect settings change")
                engine.release()
                engine.wait(self.t.graceful)
                ended = 0
                break
            if not engine.alive():
                code = engine.wait(self.t.exit_wait)
                ended = code if isinstance(code, int) else None
                self._log.note(f"engine exited code={code}")
                _log.warning("chat engine exited (code %s); restarting", code)
                break
            seen = self._health(engine.origin)
            if seen is not None and seen.instance != engine.instance:
                # 감독이 띄운 엔진이 아닌 것이 그 포트에서 답한다 - 실패를 세지 않고 곧바로 끝내고 다시 띄운다(포트가 막혔으면 다른 칸으로)
                self._log.note(f"port {engine.port} answered as another instance; restarting")
                _log.warning("chat engine port %s answered as another instance; restarting", engine.port)
                ended = "another program answered on its port"
                break
            if seen is not None and seen.version == layer.version:
                misses = 0
                continue
            misses += 1
            if misses >= self.t.health_misses:
                self._log.note(f"engine did not answer {misses} health checks; restarting")
                _log.warning("chat engine stopped answering; restarting")
                ended = "it stopped answering"
                break
        ran = time.monotonic() - (engine.ready_at or time.monotonic())
        if not self._stop.is_set():
            self._drop_engine()
        return ran, ended

    def _drop_engine(self) -> None:
        """끝난 엔진을 거둔다 - 트리를 끝내고 읽기 스레드 · 잡을 닫고 상태 파일을 지운다. 멈추는 중이면 아무것도 하지 않는다 - 수명 신호를 닫고 기다리는
        `stop()` 이 엔진을 거둔다(여기서 먼저 끝내면 엔진이 스스로 정리할 틈이 없다)."""
        with self._lock:
            if self._stop.is_set():
                return
            engine, self._engine = self._engine, None
        if engine is None:
            return
        deadline = time.monotonic() + self.t.exit_wait
        engine.terminate()
        engine.wait(deadline - time.monotonic())
        engine.close(max(0.0, deadline - time.monotonic()))
        self._poke.clear()                                   # 끝난 엔진의 마지막 말이 다시 띄우기 전의 쉼을 건너뛰지 않게 한다. 멈춤은 부른 쪽이 `_stop` 으로 본다
        _remove(self.state_path)

    def _end_own_orphan(self) -> bool:
        """종료 코드 78 - 홈을 쥔 서버가 이 층의 node 로 뜬 자기 옛 엔진이면 끝내고 True. 남의 것 · 모르는 것은 끝내지 않는다."""
        from backend import procinfo

        try:
            doc = json.loads((self.cfg.home / "userdata" / "server-runtime.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return False
        pid = doc.get("pid") if isinstance(doc, dict) else None
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or pid == os.getpid():
            return False
        started, recorded = procinfo.started_at(pid), _parse_iso(doc.get("startedAt"))
        image = _image_of(pid) if started is not None else None
        # 기록보다 늦게 뜬 프로세스는 번호를 다시 받은 남이다 - 기동 시각을 모르면 끝내지 않는다
        if image is None or self._node is None or not _same_file(image, self._node) or recorded is None or started > recorded + 1.0:
            return False
        self._log.note(f"ending an earlier chat engine of this app (pid {pid})")
        _log.warning("chat engine: ending an earlier engine of this app (pid %s)", pid)
        _end_pid_tree(pid)
        return _gone(pid, self.t.exit_wait)


# ── 내장 런타임(D685 M2.5) ─────────────────────────────────────────────────────
def builtin_blocked(environ: Mapping[str, str]) -> Optional[str]:
    """이 판이 내장 런타임을 띄우지 않는 까닭 낱말 - 띄워도 되면 None. 차례는 데스크톱(셸이 띄운 백엔드 - 엔진은 셸의 몫이고, 층이 빠진 설치본도 여기서 멈춘다) ·
    끔 · 모의/시험 · 바깥 엔진이다."""
    from backend import chat_engine, runtime_proxy

    def given(name: str) -> str:
        return (environ.get(name) or "").strip()

    if given(MANAGED_ENV) == "1" or given(SHELL_ENV) == "1":
        return "desktop"
    if given(DISABLE_ENV) == "1" or given(AUTOSTART_ENV).lower() in AUTOSTART_OFF:
        return "off"
    if any(given(name) for name in QUIET_ENVS):
        return "quiet"
    if any(given(name) for name in (chat_engine.SERVER_ORIGIN_ENV, chat_engine.WEB_ORIGIN_ENV, runtime_proxy.PROXY_TARGET_ENV)):
        return "external"
    return None


def builtin_home(root: Path, home_dir: Path) -> Path:
    """내장 엔진의 홈 - `<사용자 홈>/.nabla-runtime/<데이터 뿌리 이름>-<뿌리 경로의 해시>`. 스레드 · 설정이 데이터 뿌리를 따르고(뿌리마다 하나), 뿌리 안
    (백업 · 내보내기가 휩쓴다 - `check_home` 이 거절한다)도 아니며, worktree 가 라이브 설치본 아래(`~/.t3/worktrees`)에 있어도 홈은 그 밖이다."""
    digest = hashlib.sha256(os.path.normcase(os.path.abspath(str(root))).encode("utf-8")).hexdigest()[:12]
    name = re.sub(r"[^A-Za-z0-9._-]", "-", root.name)[:40].strip(".-") or "nabla"
    return home_dir / BUILTIN_HOMES / f"{name}-{digest}"


def builtin_frame_ancestors(api_base: str, ui_origins: Iterable[str]) -> str:
    """내장 엔진을 틀에 넣어도 되는 출처 - 이 백엔드의 출처 둘과, 이 백엔드가 이미 화면으로 믿는 출처(`ui_origins` - 앱 공장이 넘기는 브라우저 허용 목록,
    개발 · 상주 화면의 vite 5173 등) 가운데 루프백인 것. 그 출처들은 이 백엔드에 세션으로 쓰기까지 하므로 새로 믿는 것이 없다. 데스크톱은 화면을 백엔드가 내므로
    앞의 둘뿐이다(`frame_ancestors`)."""
    from backend import chat_engine

    found = frame_ancestors(api_base).split()
    for origin in ui_origins:
        loop = chat_engine._loopback_origin(origin)
        if loop is not None and loop not in found:
            found.append(loop)
    return " ".join(found)


def builtin_nodes(pinned: str, *, staged_node: Optional[Path], environ: Mapping[str, str], home_dir: Path) -> tuple[Path, ...]:
    """모노레포 빌드를 돌릴 node 의 후보 - 있는 파일만 이 차례로 싣는다: 상주 띄우개의 툴체인 자리(`~/.nabla-toolchain/node-v<판>-<플랫폼>` - Windows 는 그
    폴더의 `node.exe`, 그 밖은 `bin/node`), 스테이징 층의 node(`staged_node` - 부르는 쪽이 `plain_path` 로 잰 자리, 없으면 None), PATH 의 절대 경로 폴더마다의
    `node`. Windows 의 PATH 는 `node.exe` 만 본다 - `.cmd` shim 은 감독이 바로 띄우지 않는다(D117). 판은 여기서 재지 않는다 - lifespan 기동이 node 를 기다리지
    않게 감독 스레드가 잰다(`Supervisor._pick_node`)."""
    found = [folder / NODE_NAME if os.name == "nt" else folder / "bin" / "node"
             for folder in sorted((home_dir / TOOLCHAIN_DIR).glob(f"node-v{pinned}-*"))]
    if staged_node is not None:
        found.append(staged_node)
    for folder in (environ.get("PATH") or "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if folder and os.path.isabs(folder):
            found.append(Path(folder) / NODE_NAME)
    out: list[Path] = []
    for node in found:
        if node not in out and node.is_file():
            out.append(node)
    return tuple(out)


def builtin_config(root: Path, *, environ: Optional[Mapping[str, str]] = None, repo: Path = REPO,
                   home_dir: Optional[Path] = None, ui_origins: Iterable[str] = ()) -> Optional[Config]:
    """셸이 켜지 않은 판의 내장 런타임 설정(D685 M2.5) - 띄울 조건이 하나라도 아니면 None 이다(오늘의 판 그대로 - 바깥 엔진 · `nabla engine setup`).
    출처는 이 체크아웃의 스테이징 층(`desktop/staging/engine` - 굽기가 고정한 node 를 싣는다)이 먼저, 그다음 모노레포 `runtime/` 의 빌드다. 두 출처 모두 읽기
    전에 칸마다 링크가 없는지 잰다(`plain_path` - 링크가 있으면 띄우지 않는다). 자기 주소는 `NABLA_API_BASE` 로만 안다(D645 - 짐작하면 엔진이 같은 PC 의 다른
    백엔드를 제어면으로 부른다). lifespan 기동이 부르므로 node 를 돌리지 않는다 - 모노레포 빌드의 node 는 후보만 싣고 감독 스레드가 판을 잰다."""
    from backend import chat_engine

    environ = os.environ if environ is None else environ
    home_dir = Path.home() if home_dir is None else home_dir
    why = builtin_blocked(environ)
    if why is None:
        api_base = chat_engine._loopback_origin(environ.get(API_BASE_ENV))
        if api_base is None or not api_base.startswith("http://") or _origin_port(api_base) is None:
            why = "no NABLA_API_BASE"
    if why is not None:
        if why != "quiet":
            _log.info("chat engine: the built-in runtime does not start (%s)", why)
        return None
    try:
        staged = plain_path(repo, *STAGED_PARTS, directory=True)
        # 스테이징 층의 node 는 층이 덜 구워져도(매니페스트 없음) 모노레포 빌드의 후보가 된다 - 그래서 층과 따로, 체크아웃 뿌리부터 칸마다 잰다
        staged_node = plain_path(repo, *STAGED_PARTS, "node", NODE_NAME)
        if staged is not None and all(plain_path(staged, *parts) for parts in ((MANIFEST,), BIN_PARTS, ("node", NODE_NAME))):
            return Config(node=staged_node, layer=staged, home=builtin_home(root, home_dir), port=BUILTIN_PORT, api_base=api_base, digest="",
                          source=STAGED, ancestors=builtin_frame_ancestors(api_base, ui_origins))
        runtime = plain_path(repo, "runtime", directory=True)
        package = plain_path(runtime, "package.json") if runtime is not None else None
        built = package is not None and all(plain_path(runtime, *parts) for parts in (RUNTIME_BIN_PARTS, RUNTIME_PACKAGE_PARTS, RUNTIME_WORKER_PARTS))
    except EngineProblem as problem:
        _log.warning("chat engine: the built-in runtime does not start (%s)", problem.message)
        return None
    if not built:
        _log.info("chat engine: the built-in runtime does not start (not built)")
        return None
    try:
        pinned = runtime_node_pin(json.loads(package.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError):
        pinned = None
    nodes = builtin_nodes(pinned, staged_node=staged_node, environ=environ, home_dir=home_dir) if pinned else ()
    if not nodes:
        _log.info("chat engine: the built-in runtime does not start (no Node %s found for runtime/)", pinned or "pin")
        return None
    return Config(node=None, nodes=nodes, layer=runtime, home=builtin_home(root, home_dir), port=BUILTIN_PORT, api_base=api_base, digest="",
                  source=RUNTIME, ancestors=builtin_frame_ancestors(api_base, ui_origins), repo=repo)


# ── 모듈의 감독 하나 ──────────────────────────────────────────────────────────
_CURRENT: Optional[Supervisor] = None
_CURRENT_LOCK = threading.Lock()
_READY_CALLBACKS_LOCK = threading.Lock()
_READY_CALLBACKS: list[Any] = []


def register_ready_callback(callback: Any) -> None:
    """엔진이 준비(`RUNNING`) 상태에 도달할 때마다 호출될 콜백을 등록한다."""
    with _READY_CALLBACKS_LOCK:
        if callback not in _READY_CALLBACKS:
            _READY_CALLBACKS.append(callback)


def unregister_ready_callback(callback: Any) -> None:
    """등록된 엔진 준비 콜백을 해제한다."""
    with _READY_CALLBACKS_LOCK:
        try:
            _READY_CALLBACKS.remove(callback)
        except ValueError:
            pass


def _notify_ready_callbacks() -> None:
    with _READY_CALLBACKS_LOCK:
        callbacks = list(_READY_CALLBACKS)
    for cb in callbacks:
        try:
            cb()
        except Exception:  # noqa: BLE001
            pass


def preload() -> None:
    """감독 스레드가 그때그때 부르는 모듈을 부른 스레드에서 미리 올린다 - 앱의 import 와 겹쳐 돌 때(`serve`) 두 스레드가 서로를 부르는 모듈을 나눠
    import 하지 않게 한다. 빠뜨린 것이 있으면 `tests/surface/test_serve_engine_first.py` 가 이름을 댄다."""
    import encodings.idna  # noqa: F401 - 이름으로 주소를 찾을 때 `socket` 이 부른다
    import getpass  # noqa: F401 - 감사 줄의 가림이 사용자 이름을 찾을 때 부른다

    import httpcore  # noqa: F401 - httpx 가 첫 클라이언트를 지을 때 부른다

    from backend import (_winexec, api_errors, atomic_io, bootstrap, chat_engine, connection_capabilities, connection_keys, hostpath,  # noqa: F401
                         loopback_peer, loopback_ports, private_paths, procinfo, serve, storage, tasks)
    from backend.executor.adapters import cli_common  # noqa: F401
    from backend.memory import contexts  # noqa: F401 - 연결 열쇠의 묶음을 고를 때


def start(root: Optional[Path] = None, *, timings: Timings = Timings(), ui_origins: Iterable[str] = (),
          ground: Optional[threading.Event] = None) -> Optional[Supervisor]:
    """lifespan 기동이 부른다 - 관리 모드(셸이 켠 데스크톱 층)나 내장 런타임(D685 M2.5)이면 감독을 띄우고 돌려준다(엔진은 배경에서 뜬다 - `/health` 와 창
    열기는 기다리지 않는다). 둘 다 아니면 None. `ui_origins` 는 앱 공장의 브라우저 허용 목록이다 - 내장 엔진의 틀 출처가 그 루프백 출처를 더한다.
    데스크톱의 `serve` 는 앱보다 먼저 부른다(D782). `ground` 를 주면 감독은 엔진의 파일(150 MB)을 맞대는 일까지 먼저 하고, 그 문이 열린 뒤에 띄운다."""
    global _CURRENT
    from backend.version import app_version

    with _CURRENT_LOCK:
        if _CURRENT is not None:
            return _CURRENT
    if root is None:
        from backend import storage

        root = storage.root()
    root = Path(root)
    desktop = managed_requested()
    builtin = None if desktop else builtin_config(root, ui_origins=tuple(ui_origins))
    if not desktop and builtin is None:
        return None
    with _CURRENT_LOCK:
        if _CURRENT is not None:
            return _CURRENT
        if builtin is not None:
            supervisor: Optional[Supervisor] = Supervisor(builtin, root=root, app_version=app_version(), timings=timings)
        else:
            try:
                cfg = config()
            except EngineProblem as problem:
                supervisor = _Broken(problem, root=root)
            else:
                supervisor = Supervisor(cfg, root=root, app_version=app_version(), timings=timings, ground=ground) if cfg is not None else None
        _CURRENT = supervisor
    if supervisor is not None:
        supervisor.start()
    return supervisor


def stop(timeout: Optional[float] = None) -> None:
    """lifespan 종료가 부른다 - 엔진을 트리째 끝내고 8초 안에 돌아온다."""
    global _CURRENT
    with _CURRENT_LOCK:
        supervisor, _CURRENT = _CURRENT, None
    if supervisor is not None:
        supervisor.stop(timeout)


def current() -> Optional[Supervisor]:
    with _CURRENT_LOCK:
        return _CURRENT


def view() -> Optional[dict[str, Any]]:
    """관리 모드의 상태 - 관리 모드가 아니면 None. 셸이 켰는데 감독이 아직 없으면(lifespan 기동 전) `starting` 이다."""
    supervisor = current()
    if supervisor is not None:
        return supervisor.view()
    if managed_requested():
        return {"state": STARTING, "code": None, "message": None, "hint": None, "origin": None, "port": None, "instance": None,
                "version": None, "log": None}
    return None


def engine_alive() -> bool:
    supervisor = current()
    return supervisor is not None and supervisor.engine_alive()


def engine_process_alive() -> bool:
    """감독의 엔진 프로세스가 살아 있는가(준비 여부와 무관) - 감독이 없으면 False."""
    supervisor = current()
    return supervisor is not None and supervisor.process_alive()


def engine_process_instance() -> Optional[str]:
    """감독의 살아 있는 엔진 프로세스의 instance(준비 여부와 무관) - 감독이 없거나 프로세스가 없으면 None."""
    supervisor = current()
    return supervisor.process_instance() if supervisor is not None else None


def engine_running_snapshot() -> Optional[dict[str, Any]]:
    """감독의 실행 중(`RUNNING`) 엔진의 원자적 스냅샷(`origin`, `port`, `pid`, `instance`) - 없으면 None."""
    supervisor = current()
    return supervisor.running_engine_snapshot() if supervisor is not None else None


def restart_for_connect_settings() -> bool:
    """Nabla Connect `direct_mode` 전환 시 실행 중인 관리 엔진을 깔끔하게 재기동한다."""
    supervisor = current()
    return supervisor.request_reload() if supervisor is not None else False


class _Broken(Supervisor):
    """셸이 넘긴 설정이 틀린 관리 모드 - 엔진을 띄우지 않고 그 까닭을 `failed` 로 보인다."""

    def __init__(self, problem: EngineProblem, *, root: Path):
        cfg = Config(node=Path(), layer=Path(), home=Path(), port=0, api_base="", digest="")
        super().__init__(cfg, root=root, app_version="")
        self._set(problem.state, problem)

    def start(self) -> None:
        return None

    def request_restart(self) -> bool:
        return False

    def stop(self, timeout: Optional[float] = None) -> None:
        self._log.close()
