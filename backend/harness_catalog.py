"""하네스 카탈로그 — 이 기계에서 무엇을 에이전트로 쓸 수 있나 (D106).

`registry/harnesses.json` 을 읽고, PATH 를 대조하고, 이미 있는 실행 선언·로스터와 이어
**한 행마다 "지금 무엇을 할 수 있나"** 를 낸다. 화면(Agents 탭)이 그 상태로 버튼을 정한다.

## 표는 데이터이고, 여기는 그것을 재는 곳이다

행 자체는 `scripts/import_orca_harnesses.py` 가 Orca 번들에서 한 번 떠 온 것이다.
**런타임에 Orca 를 파싱하지 않는다** — 남의 minify 된 번들에 실행을 묶으면 그쪽 판올림이
곧 이쪽 장애가 된다. Orca 가 안 깔린 기계에서도 이 모듈은 그대로 돈다.

## 조인은 `detect` ↔ `models.json` 의 `command` 다

손으로 관리하는 id 표를 두지 않는다. 옛 `agent_presets.json` 은 `model_id` 를 적어 뒀는데,
그건 두 파일이 같은 사실을 두 벌로 들고 있다는 뜻이고 언젠가 갈라진다. 명령 이름은 이미
양쪽에 있다 — `harnesses.json` 의 `detect` 와 `models.json` 의 `command`.

    claude → claude-code · grok → grok-cli · agy → antigravity   (전부 command 로 맞는다)

## 상태 다섯

| 상태 | 뜻 | 화면이 주는 것 |
|---|---|---|
| `in_roster` | 이미 로스터에 있다 | 없음 — 계정만 남았으면(`default_missing`) **Add** 가 기본 등록을 다시 들인다 |
| `installed_measured` | 실행 선언이 있다(내장 어댑터거나 실측된 external). 옛 이름 `ready` | **Add** 한 번 |
| `installed` | PATH 에 있는데 실행 선언이 없다 | **Add** — `launch` 로 터미널(pty) 편을 들인다(D518, 모델 호출 0). 한 번 묻기 argv 는 에이전트 화면의 Test 가 잰다 |
| `orca_hosted` | Orca 자신이 있어야 뜬다(`orca claude-teams`) | 설명만 |
| `not_found` | 안 깔렸다 | 설치 안내만 |

⚠️ **`installed` 을 `installed_measured` 로 올리는 것은 프로브뿐이다.** 확인 못 한 argv 를 카탈로그에
적으면 "가져왔는데 안 도는" 항목이 생기고, 그건 안 찾은 것보다 나쁘다 —
`registry/agent_presets.json` 이 그 이유로 argv 를 비워 뒀었다.
"""
from __future__ import annotations

import copy
import json
import os
import shutil                    # noqa: F401 - 시험이 PATH 찾기를 갈아끼우는 이음매다(`harness_catalog.shutil.which`). 찾기는 `hostpath.which` 가 한다
import sys
import threading
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Optional

from backend import api_errors, atomic_io, grok_build, harness_acp, hostpath, read_scope, repository_edit, roster, safepath, storage

CATALOG_FILE = "harnesses.json"
_LOAD_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}

# 상태 어휘 — 화면이 이 문자열로 분기한다.
IN_ROSTER = "in_roster"
READY = "installed_measured"      # 옛 이름 `ready`(D106) — M1 계약 어휘로 바꿨다. 상수는 그대로 READY
INSTALLED = "installed"
ORCA_HOSTED = "orca_hosted"
NOT_FOUND = "not_found"


def catalog_path() -> Path:
    return storage.registry_dir() / CATALOG_FILE


def _load_cached() -> dict[str, Any]:
    """읽기 전용 캐시 문서(호출자는 반환 객체를 수정하지 않는다)."""
    p = catalog_path()
    key = str(p)
    try:
        st = p.stat()
    except OSError:
        _LOAD_CACHE.pop(key, None)
        return {"harnesses": []}
    if not p.is_file():
        _LOAD_CACHE.pop(key, None)
        return {"harnesses": []}
    cached = _LOAD_CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _LOAD_CACHE.pop(key, None)
        return {"harnesses": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("harnesses"), list):
        _LOAD_CACHE.pop(key, None)
        return {"harnesses": []}
    if len(_LOAD_CACHE) > 16:
        _LOAD_CACHE.clear()
    _LOAD_CACHE[key] = (st.st_mtime_ns, st.st_size, doc)
    return doc


def load() -> dict[str, Any]:
    """카탈로그 문서 전체(독립 사본). 없거나 깨져 있으면 **빈 표** — 목록이 죽지는 않는다."""
    doc = copy.deepcopy(_load_cached())
    doc["harnesses"] = _with_measurements(doc["harnesses"])
    return doc


def _dir_key() -> tuple[str, str]:
    """요청 범위 안에서 카탈로그 · 실측 폴더 문자열 열쇠를 한 번만 짓는다(D927)."""
    return read_scope.once("harness_catalog.dir_key", lambda: (str(catalog_path()), str(_measurement_dir())))


def rows() -> list[dict[str, Any]]:
    return read_scope.once(
        ("harness_catalog.rows", *_dir_key()),
        lambda: _with_measurements([r for r in _load_cached()["harnesses"] if isinstance(r, dict) and r.get("id")]),
    )


def _measurement_dir() -> Path:
    return roster.state_root() / "config" / "agent-state" / "headless"


def _measurement_path(harness_id: str) -> Optional[Path]:
    if safepath.reserved_device_name(harness_id):
        return None
    return roster.state_file(_measurement_dir(), harness_id)


def _with_measurements(rows: list) -> list:
    measured = {p.stem for p in _measurement_dir().glob("*.json")}
    return [_with_measurement(row) if isinstance(row, dict) and isinstance(row.get("id"), str)
            and row["id"] in measured else row for row in rows]


def _with_measurement(row: dict[str, Any]) -> dict[str, Any]:
    path = _measurement_path(row["id"])
    if path is None:
        return row
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return row
    if (not isinstance(state, dict) or not isinstance(state.get("headless"), list)
            or not state["headless"] or not all(isinstance(arg, str) for arg in state["headless"])
            or not isinstance(state.get("measured_on"), str)):
        return row
    return {**row, "headless": state["headless"], "measured": True, "measured_on": state["measured_on"]}


def get(harness_id: str) -> Optional[dict[str, Any]]:
    by_id = read_scope.once(
        ("harness_catalog.by_id", str(catalog_path()), str(_measurement_dir())),
        lambda: {r["id"]: r for r in rows()},
    )
    return by_id.get(harness_id)


def _install_for(row: dict[str, Any], platform: str = sys.platform) -> Optional[str]:
    """이 플랫폼의 설치 명령(S12) — 표의 `install` 은 `{win32, linux, darwin}` 이고 D106 대로 **확인된 행만** 갖는다. 없으면 None."""
    inst = row.get("install")
    if isinstance(inst, dict):
        val = inst.get(platform)
        return str(val) if val else None
    return None


def install_for(row: dict[str, Any], platform: str = sys.platform) -> Optional[str]:
    """공개 이름 — Setup 띠(`roster_api.setup_status`)가 dsh 행의 설치 문구를 읽는 자리. 내부는 `_install_for`."""
    return _install_for(row, platform)


def _set_key_for(row: dict[str, Any], platform: str = sys.platform) -> Optional[str]:
    """키 파일을 여는 명령(S12) — 표에 적지 않고 **계산**한다: dsh 의 `.env` 경로 정본은 `dsh_presets.dsh_home()` 하나다(두 벌이면 갈라진다,
    `auth_file` 과 같은 결). 그 밖 행은 None — 키 이름을 아는 행이 생기면 그때 칸을 더한다."""
    if str(row.get("id") or "") != "dsh":
        return None
    from backend import dsh_presets

    env_file = dsh_presets.dsh_home() / ".env"
    if platform == "win32":
        return f'notepad "{env_file}"'
    return f'${{EDITOR:-nano}} "{env_file}"'


def installed_path(command: str) -> Optional[str]:
    """PATH 에서 찾은 실제 실행 파일. 없으면 None.

    실행이 쓰는 탐색(`hostpath.resolve_exe` - Windows 에서 `shutil.which`)과 같은 것 하나다. npm 으로 깐 CLI 는 확장자 없는 셸 스크립트와 `.cmd` 가
    나란히 있고 `subprocess` 는 후자만 띄우는데, `shutil.which` 가 PATHEXT 를 봐서 `.cmd` 를 고른다 - 두 벌이면 화면과 실행이 갈린다.

    예전 식은 `shutil.which(hostpath.resolve_exe(command)) or shutil.which(command)` 였다. 답은 같다 - `resolve_exe` 가 푼 경로는 `shutil.which` 가 낸
    것이고 `shutil.which` 는 제가 낸 경로를 그대로 다시 낸다. 다만 같은 이름을 두 번(깔린 명령) · 세 번(없는 명령) 찾았다. 스캔 한 번이 표의 명령마다
    이 함수를 부르므로 PATH x PATHEXT 존재 확인이 수만 번이었다(2026-12-13 실측). 같은 답인지는 `test_connection_read_cost.py` 가 잠근다.
    없는 명령은 `hostpath.which` 가 폴더의 이름들로 바로 답한다.
    Nabla 가 스스로 띄우는 하네스(`harness_acp`)는 그 npm 패키지의 것일 때만 깔렸다 - 리눅스에는 `dsh` 라는 다른 프로그램이 있다(D880).
    """
    if not command:
        return None

    def find() -> Optional[str]:
        found, harness = hostpath.which(command), harness_acp.by_command(command)
        return found if found is None or harness is None or harness_acp.script_of(harness, found) is not None else None

    key = ("harness.installed_path", command, os.environ.get("PATH"), os.environ.get("PATHEXT"))      # 요청 안에서 PATH 를 새로 읽으면 다시 찾는다
    return read_scope.once(key, find)


def _commands(row: dict[str, Any]) -> list[str]:
    """이 하네스를 찾을 때 시도할 명령 이름들. 사용자 오버라이드가 맨 앞이다."""
    aliases = row.get("detect_aliases")
    out = [row.get("command_override"), row.get("detect"), *(aliases if isinstance(aliases, list) else ())]
    seen: list[str] = []
    for c in out:
        if not isinstance(c, str):
            continue
        c = c.strip()
        if c and c not in seen:
            seen.append(c)
    return seen


# 사용자가 부르는 이름(S10). 표의 `name` 위에 얹는다 — 새 기계의 기본이다. 화면은 로스터 `name` 을 본다.
DISPLAY_NAMES: dict[str, str] = {"claude": "Claude Code", **{h.id: h.name for h in harness_acp.HARNESSES.values()}}


def display_name(row: dict[str, Any]) -> str:
    """카탈로그 행의 표시명 — `DISPLAY_NAMES` 가 먼저, 없으면 행의 `name`, 그것도 없으면 id."""
    rid = str(row.get("id") or "")
    return DISPLAY_NAMES.get(rid) or str(row.get("name") or rid)


def auth_entry(doc: dict[str, Any], entry: Optional[dict[str, Any]],
               *, row: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """인증 선언은 하네스 기본값, 모델 행, 로스터 순서로 덮는다."""
    auth = {key: value for key, value in (doc.get("auth") or {}).items() if value}
    if row is None and not any((entry or {}).get(key) or auth.get(key) for key in ("auth_probe", "auth_file", "api_key_env")):
        command = (doc.get("engine") or {}).get("command") or (entry or {}).get("command")
        if command:
            row = row_for(None, command)
    return {"id": doc.get("id"), **((row or {}).get("auth") or {}), **(entry or {}), **auth}


def scan(*, include_missing: bool = False) -> list[dict[str, Any]]:
    """카탈로그 전량에 이 기계의 상태를 얹는다.

    기본은 **깔린 것만** 낸다. 서른일곱 줄 중 서른이 "없음"이면 찾은 것이 안 보인다 —
    `include_missing` 은 "무엇을 깔 수 있나"를 보고 싶을 때만 켠다(S12 의 Agents 탭은 늘 켠다 — 목록이 표 전체라야 "무엇을 깔 수 있나" 가 보인다).
    행마다 `install`(이 플랫폼의 설치 명령) · `login`(로그인 명령) · `set_key`(키 파일 명령, dsh 만) 를 더 싣는다(S12) — 없으면 None.

    맨 앞에서 저장된 PATH 를 다시 읽는다(S19, `hostpath.refresh_path` — 셸이 스위치를 줄 때만 돈다). 앱이 열릴 때의 자동 등록(D498) ·
    `Rescan` · Add agent 의 목록 · 들이기가 다 이 길을 지나므로, 앱을 켠 채 깐 CLI 를 백엔드를 다시 켜지 않고 찾는다.
    """
    from backend import agent_setup     # 카탈로그를 읽는 모듈이라 여기서 들인다(로그인 확인은 `_sign_in_states`)

    hostpath.refresh_path()
    models = storage.read_model_rows()
    by_command = _entries_by_command(models)

    # Builder Studio 가 지은 에이전트(D195)는 기반 등록이 아니다 — 그 모델 id 로 하네스가 "들였다" 고 보이지 않게 뺀다
    agents = [a for a in roster.list_agents() if not roster.is_custom_spec(a)]
    roster_models = {(a.get("engine") or {}).get("model_id") for a in agents}
    roster_ids = {a.get("id") for a in agents}
    # ⚠️ `models.json` 행이 없는 에이전트(pty 로 들인 것, D110)는 `model_id` 가 없다 —
    # 그때는 **명령 이름**이 유일한 끈이다. 이게 없으면 자동 등록이 시작할 때마다
    # `ghostly-2`·`ghostly-3` 을 새로 만든다(실측: 두 번째 adopt_all 이 중복을 냈다).
    roster_commands = {c for c in ((a.get("engine") or {}).get("command") for a in agents) if c}
    # 로컬 계정(D173 — `config/agent-accounts`)은 그 CLI 의 **다른 로그인**이지 기본 등록이 아니다. 상태(`in_roster`)는 계정도 센다 —
    # 앱이 열릴 때의 자동 등록이 계정만 남은 CLI 의 기본 등록을 다시 만들지 않게(D173: 계정을 더해도 기본 등록을 만들지 않는다).
    # 그래도 사람이 Add agent 에서 기본 등록을 다시 들일 길은 있어야 한다 — 그 행이 `default_missing` 이다(D518. 2026-10-28 실측:
    # 기본 Claude Code 를 지우자 둘째 계정이 같은 `claude-code` 를 가리켜 행이 `Added ✓` 에 머물렀고 Add 가 없었다).
    base = [a for a in agents if not isinstance(a.get("account"), dict)]
    base_models = {(a.get("engine") or {}).get("model_id") for a in base}
    base_commands = {c for c in ((a.get("engine") or {}).get("command") for a in base) if c}

    out: list[dict[str, Any]] = []
    sign_in_asks: list[tuple[int, dict[str, Any], dict[str, Any]]] = []      # (out 의 줄 번호, 물을 등록, 인증 선언)
    for row in rows():
        cmds = _commands(row)
        command, exe = next(((c, p) for c in cmds if (p := installed_path(c))), (None, None))
        entry = next((by_command[c] for c in cmds if c in by_command), None)
        registered = ((entry is not None and entry.get("id") in roster_models)
                      or any(c in roster_commands for c in cmds))
        registered_by_base = ((entry is not None and entry.get("id") in base_models)
                              or any(c in base_commands for c in cmds))
        # 이어받은 CLI 가 옛 이름으로도 불리게 이어 둔 것뿐이면 깔린 것이 아니다 - 쓴 적 없는 에이전트를 만들지 않는다. 이미 들인 것은 그 프로그램으로도 돈다(D862)
        retired = bool(row.get("successor")) and not registered and row["id"] not in roster_ids
        if retired and grok_build.is_new_program(exe):
            command, exe = None, None

        if row.get("orca_hosted"):
            # Orca 자신을 부르는 항목 — Nabla 가 단독으로 못 띄운다. 숨기지 않는 이유는
            # 숨기면 "왜 이건 목록에 없나"를 설명할 자리가 사라지기 때문이다.
            status = ORCA_HOSTED
        elif exe is None:
            status = NOT_FOUND
        elif (row["id"] in roster_ids
              or (entry is not None and entry.get("id") in roster_models)
              or any(c in roster_commands for c in cmds)):
            status = IN_ROSTER
        elif entry is not None:
            status = READY
        elif row.get("headless") and row.get("measured"):
            status = READY
        else:
            status = INSTALLED

        if status == NOT_FOUND and (retired or not include_missing):
            continue
        # 이 CLI 를 가리키는 등록이 계정뿐이다 — 상태는 `in_roster` 그대로 두고(자동 등록은 건너뛴다) Add 만 연다.
        # 그때 `suggested_id` 는 들일 id 를 낸다(아래 줄 그대로 — 그 판정의 "들였다" 는 기본 등록만 센다)
        default_missing = status == IN_ROSTER and registered and not registered_by_base
        registered = registered and not default_missing
        # 이 CLI 를 띄우는 기본 등록의 id — Add agent 창의 Sign in 이 그 등록으로 로그인 창(D474)을 연다. 실행 선언(모델 행 · 명령)으로 잇는다:
        # 같은 id 의 다른 편(위 `roster_ids` 판정)이나 계정은 이 CLI 의 기본 등록이 아니다. 들이지 않았으면 None.
        # 여럿이면 행과 같은 id, 그다음 이 PC 에서 띄우는 것(WSL 등록은 로그인 창이 없다), 그다음 환경을 덧대지 않은 것 — 같으면 로스터 순서다
        runs_it = [a for a in base if (entry is not None and (a.get("engine") or {}).get("model_id") == entry.get("id"))
                   or (a.get("engine") or {}).get("command") in cmds] if status == IN_ROSTER else []
        base_agent = min(runs_it, key=lambda a: (a.get("id") != row["id"], bool((a.get("engine") or {}).get("wsl_distro")),
                                                bool((a.get("engine") or {}).get("env"))), default={})
        agent_id = base_agent.get("id")

        # 모델 행 없이 들인 CLI 도 같은 로스터 인증 선언으로 확인한다(D696).
        local_base = base_agent if not (base_agent.get("engine") or {}).get("wsl_distro") else {}
        if exe:
            engine = dict(local_base.get("engine") or {})
            engine["command"] = engine.get("command") or command
            doc = {**local_base, "id": local_base.get("id", row["id"]), "runtime": local_base.get("runtime", "cli"),
                   "engine": engine}
            sign_in_asks.append((len(out), doc, auth_entry(doc, entry, row=row)))     # 줄을 다 만든 뒤 나란히 묻는다(아래 `_sign_in_states`)

        from backend.accounts import store as accounts
        out.append({
            "id": row["id"],
            "name": display_name(row),
            "command": cmds[0] if cmds else row["id"],
            "path": exe,
            "status": status,
            "inject": row.get("inject"),
            "resume": row.get("resume"),
            "yolo": row.get("yolo"),
            "docs_url": row.get("docs_url"),
            "logged_in": None,          # 깔린 줄은 아래에서 채운다
            # 실행 선언이 어디서 오나 — 화면이 "내장 어댑터" 와 "실측한 argv" 를 구분해 보인다.
            "model_id": entry.get("id") if entry else None,
            "adapter": (entry.get("adapter") or entry.get("command")) if entry else None,
            "headless": row.get("headless"),
            "measured": bool(row.get("measured")),
            "measured_on": row.get("measured_on"),
            "suggested_id": None if registered else _suggest_id(_base_id(row), roster_ids),
            "source": row.get("source") or "official",
            # 설치·로그인·키 — 버튼이 셸에 **타이핑만** 하는 명령(S12). 표에 없으면 None(D106: 확인된 것만)
            "install": _install_for(row),
            "login": (str(row["login"]) if row.get("login") else None),
            "set_key": _set_key_for(row),
            "account_setup": accounts.setup_hint(row["id"]),
            # D518 — 둘째 계정만 남은 행(위)과, 띄울 선언이 하나라도 있는가(실행 선언 `models.json` 행 · 실측 argv · 터미널 launch).
            # 없으면 Add 가 들일 길이 없다(dsh) — 화면이 Add 대신 Create agent 를 가리킨다
            "default_missing": default_missing,
            "agent_id": agent_id,
            "launchable": bool(entry is not None or row.get("headless") or row.get("launch")),
            # D519 — 설치 · 갱신 창이 실행할 공식 문장(`agent_installers` 의 고정 표 — 없으면 None). 화면의 Install 은 이것이 있으면 그 창을,
            # 없으면 예전처럼 위 `install` 을 셸에 타이핑만 한다(S12)
            "setup": agent_setup.offer(row["id"]),
        })
    for index, logged_in in _sign_in_states(sign_in_asks):
        out[index]["logged_in"] = logged_in
    order = {IN_ROSTER: 3, READY: 0, INSTALLED: 1, ORCA_HOSTED: 4, NOT_FOUND: 5}
    out.sort(key=lambda r: (order.get(r["status"], 9), r["id"]))
    return out


#: 로그인 확인을 나란히 돌리는 작업자 수의 상한 - 가용성 예열(`availability._warm_uncached_cli_probes`)과 같다
_SIGN_IN_WORKERS = 6


def _sign_in_states(asks: list[tuple[int, dict[str, Any], dict[str, Any]]]) -> list[tuple[int, Optional[bool]]]:
    """깔린 CLI 마다 한 번씩 하는 로그인 확인(`agent_status.snapshot`)을 나란히 돌려 `(줄 번호, logged_in)` 을 낸다.

    확인은 벤더 CLI 를 띄운다(공식 상태 명령 · 선언 프로브) - 차례로 돌리면 식은 스캔이 그 합만큼 기다린다(2026-12-13 실측: 여섯 명령이 한 줄로 25초,
    가장 느린 하나는 11초). 묻는 것과 횟수는 그대로다: 줄마다 한 번이고, 같은 명령을 묻는 줄은 그 명령의 잠금이 한 번으로 줄인다
    (`availability` 의 명령 잠금 · `accounts.identity` 의 열쇠 잠금). 답의 수명(공식 상태 · 선언 프로브의 캐시)도 건드리지 않는다.
    표시용 읽기 범위(`availability.display_reads`, D642) 안에서는 **벤더 명령을 띄우지 않는다** - 스냅숏을 화면 판(`purpose="screen"`)으로 읽어 캐시만 본다
    (식은 캐시면 모름이다). 범위 안인데 판정 판(`preflight`)으로 읽으면 공식 상태 · 선언 프로브가 그 자리에서 돈다. 이벤트 루프 스레드는 판정 길이 스스로
    캐시만 읽으므로(A-12) 스레드를 만들지 않는다. 읽기 범위는 작업자 스레드로 옮긴다."""
    from backend import agent_status, availability

    shown = availability.display_only()

    def ask(item: tuple[int, dict[str, Any], dict[str, Any]]) -> tuple[int, Optional[bool]]:
        index, doc, entry = item
        return index, agent_status.snapshot(doc, purpose="screen" if shown else "preflight", entry=entry).logged_in

    if len(asks) < 2 or shown or availability._on_event_loop_thread():
        return [ask(item) for item in asks]
    import contextvars
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(_SIGN_IN_WORKERS, len(asks)), thread_name_prefix="nabla-sign-in") as pool:
        futures = [pool.submit(contextvars.copy_context().run, ask, item) for item in asks]
        return [future.result() for future in futures]


def _entries_by_command(models: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """명령 이름 → 그 명령의 `models.json` 엔트리(스캔 · 들이기가 그 하네스 행에 잇는 것). 먼저 온 엔트리가 이긴다."""
    by_command: dict[str, dict[str, Any]] = {}
    own: dict[str, dict[str, Any]] = {}           # ACP 로만 도는 하네스(`harness_acp`) - 한 번 묻는 argv 가 없어 이 엔트리가 그 하네스의 실행 선언이다
    for m in models:
        cmd = (m.get("command") or "").strip() if isinstance(m, dict) else ""
        if cmd and m.get("adapter") == "acp" and harness_acp.by_command(cmd) is not None:
            own.setdefault(cmd, m)
        # ACP 엔트리(D135)는 같은 명령의 **다른 길**이다 — 이 표가 말하는 실행 선언은 한 번 묻는 argv 라서 건너뛴다.
        # 순서에 기대면(먼저 온 엔트리가 이긴다) 카탈로그의 줄을 바꾸는 것만으로 스캔이 다른 엔트리를 가리킨다.
        if cmd and cmd not in by_command and m.get("adapter") != "acp":
            by_command[cmd] = m
    return {**own, **by_command}


def entry_for(row: dict[str, Any], models: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """이 하네스 행을 들이면 잇는 `models.json` 엔트리 — `scan` 과 같은 규칙(명령 이름 · ACP 제외). 없으면 None(터미널 · 실측 argv 로만 들인다).
    Chat 의 모델 · 강도 선언(`chat.models` · `chat.efforts`, D523)이 이 엔트리의 목록과 맞는지 governance 시험이 이것으로 잰다."""
    by_command = _entries_by_command(models)
    return next((by_command[c] for c in _commands(row) if c in by_command), None)


CHAT, CHAT_ONLY, TEAMS, TERMINAL = "chat", "chat_only", "teams", "terminal"


def works_in_table() -> dict[str, str]:
    """하네스 id → 그 에이전트가 도는 곳(D862). 띄울 길이 없는 행은 없다. 화면은 이 값으로만 말한다.

    `chat`      - 채팅 엔진에 그 CLI 의 드라이버가 있거나, Nabla 가 띄워 잇고 팀의 한 걸음도 걸 줄 안다(`harness_acp.AcpHarness.team`). Chat 과 팀에서 돈다
    `chat_only` - Nabla 가 띄워 채팅 엔진에 잇지만 팀의 한 걸음을 걸 줄은 아직 모른다
    `teams`     - 터미널 없이 묻고 답을 받는다(내장 어댑터나 실측한 argv). 팀과 루틴에서 돈다
    `terminal`  - 터미널에 띄우는 선언뿐이다. 팀에서만 돈다 - 루틴은 볼 사람이 없어 받지 않는다(`automations.team_routines`)"""
    from backend import chat_engine, chat_engines

    models = storage.read_model_rows()
    drivers = {*chat_engine.DRIVERS, *chat_engines.HARNESS_DRIVERS}
    out: dict[str, str] = {}
    for row in rows():
        if row.get("orca_hosted"):
            continue
        if (own := harness_acp.get(row["id"])) is not None:
            out[row["id"]] = CHAT if own.team is not None else CHAT_ONLY
        elif row["id"] in drivers:
            out[row["id"]] = CHAT
        elif entry_for(row, models) is not None or (row.get("headless") and row.get("measured")):
            out[row["id"]] = TEAMS
        elif row.get("launch"):
            out[row["id"]] = TERMINAL
    return out


def _base_id(row: dict[str, Any]) -> str:
    """이 하네스를 처음 들일 때의 로스터 id - 명령 이름이 사람의 말이 아닌 하네스(`dsh`)는 표의 이름을 쓴다."""
    harness = harness_acp.get(row["id"])
    return harness.agent_id if harness is not None else row["id"]


def _suggest_id(base: str, taken: set[str]) -> str:
    """로스터에서 안 겹치는 id. `agent_discovery._suggest_id` 와 같은 규칙."""
    cand = base.replace("_", "-").lower()
    if cand not in taken:
        return cand
    for i in range(2, 20):
        if f"{cand}-{i}" not in taken:
            return f"{cand}-{i}"
    return cand


def row_for(agent_id: Optional[str], command: Optional[str]) -> Optional[dict[str, Any]]:
    """로스터 id → 카탈로그 id → `models.json` 의 `command` ↔ `detect`.

    **이 조인은 여기 한 곳에만 있다.** pty 전송로(`sessions.harness_row_for`)·로스터 조인
    (`roster.harness_row` · `roster_api._harness_row`)·manifest 검증(`roster.validate_agent`)이 전부 이걸 부른다 —
    같은 계산을 여러 자리에 두면 화면과 실행이 다른 행을 잡는다(D106).
    """
    dkey = _dir_key()

    def _lookup() -> Optional[dict[str, Any]]:
        cmd = command
        if agent_id:
            row = get(agent_id)
            if row is not None:
                return row
            doc = roster.agent_in_scope(agent_id)
            engine = doc.get("engine") if isinstance(doc, dict) and isinstance(doc.get("engine"), dict) else {}   # 손편집 파일 - 로스터 목록이 지난다
            if engine.get("wsl_distro"):
                cmd = engine.get("command")
        if not isinstance(cmd, str) or not cmd:
            return None
        by_command = read_scope.once(
            ("harness_catalog.by_command", *dkey),
            lambda: {c: row for row in reversed(rows()) for c in _commands(row)},
        )
        return by_command.get(cmd)

    # 요청 범위 안에서 같은 `(agent_id, command)` 조인을 되풀이하지 않는다(D927)
    return read_scope.once(("harness_catalog.row_for", *dkey, agent_id, command), _lookup)


def record_headless(harness_id: str, argv: list[str], *, when: str) -> dict[str, Any]:
    """프로브가 실측한 headless argv 를 이 PC에 저장한다.

    ⚠️ **프로브가 통과한 것만 여기 온다.** 이 함수는 검증을 다시 하지 않는다 — 판정하는
    자리를 둘로 두면 갈라진다. 부르는 쪽(Agents 의 Test, `harness_probe._record_success`)이
    실제로 답을 받아 본 뒤에만 부른다.
    """
    hit = next((r for r in _load_cached()["harnesses"]
                if isinstance(r, dict) and r.get("id") == harness_id), None)
    path = _measurement_path(harness_id)
    if hit is None or path is None:
        raise KeyError(harness_id)
    state = {"headless": list(argv), "measured_on": when}
    atomic_io.write_json(path, state)
    return {**hit, **state, "measured": True}


def model_entry(row: dict[str, Any], *, agent_id: str) -> dict[str, Any]:
    """실측된 하네스 행 → `models.json` 한 행 (`ExternalCLIAdapter` 가 읽는 argv, D62).

    ⚠️ `headless` 가 없는 행에는 부르면 안 된다 — 그러면 argv 를 지어내는 것이 된다.
    """
    argv = list(row.get("headless") or [])
    if not argv:
        raise ValueError(f"'{row.get('id')}' has no measured headless argv — probe it first")
    command, args = argv[0], argv[1:]
    return {
        "id": agent_id,
        "provider": "external",
        "interface": "cli",
        "adapter": "external",
        "command": command,
        "cli_model": "agent-default",     # 모델은 그 에이전트 자기 설정이 정한다
        "submodels": ["agent-default"],
        "tier": "custom",
        "agentic": True,
        "supports_session": bool(row.get("resume")),
        "pricing": None,
        "cli": {"args": args, "output": "text"},
        "source": storage.USER_SOURCE,
        "notes": (f"Imported from the harness catalog ({row.get('id')}). "
                  f"argv measured on this machine on {row.get('measured_on') or '?'}."),
    }


# 확인 없이 들인 카탈로그 argv 의 꺼짐 사유(표시 문자열) — 모델 목록·실행 프리플라이트가 그대로 보여 준다. 화면은 앞부분
# (`frontend/src/lib/models.js` CATALOG_DISABLED_PREFIX)으로 알아보고, 에이전트 화면과 그 에이전트를 쓰는 노드의 인스펙터가
# **Review and enable** 로 켠다(번들의 `bundle.DISABLED_REASON` 과 같은 길).
DISABLED_REASON = ("Added from the harness catalog and not reviewed yet — open the agent in Agent Hub and choose "
                   "Review and enable")


def _catalog_manifest(row: dict[str, Any], live: dict[str, Any], aid: str, entry: dict[str, Any]) -> dict[str, Any]:
    """실행 선언(`models.json` 행 — 있던 것이든 새로 만들 것이든)을 가리키는 로스터 manifest."""
    from datetime import datetime

    hermes_prof = roster.hermes_profile_of_model(entry)
    doc: dict[str, Any] = {
        "id": aid,
        "name": roster.hermes_display_name(hermes_prof, display_name(row), aid) if hermes_prof else display_name(row),
        "description": f"{display_name(row)} on this machine ({live['path']}).",
        "runtime": "cli",
        "engine": {"model_id": entry["id"]},
        "harness": {},
        "capabilities": {
            "agentic": bool(entry.get("agentic", True)),
            "supports_session": bool(entry.get("supports_session")),
            "workspace": "optional",
            # 권한 다이얼을 벤더 플래그로 실제로 넘기는 어댑터만 enforced (D94).
            # `external` 은 다이얼을 통째로 무시하므로 그렇게 적는다 — 조용히 무시하는
            # 것과 무시한다고 적어 두는 것은 다르다.
            "permission": "enforced" if roster.enforces_permission(entry) else "unenforced",
        },
        "auth": {},
        "provenance": {
            "source": "harness-catalog",
            "imported_at": datetime.now().isoformat(timespec="seconds"),
            "origin": live["path"],
            "checksum": None,
            "made_as": roster.BASE,          # 이 PC 의 등록 길 — 기반(D172 §5.5 · D195)
        },
        "notes": (f"Launch declaration from the harness catalog. "
                  f"Terminal injection mode: {row.get('inject') or 'unknown'}."),
        "source": roster.USER_SOURCE,
    }
    if entry.get("tier"):
        doc["capabilities"]["tier"] = entry["tier"]
    if entry.get("auth_file"):
        doc["auth"]["auth_file"] = entry["auth_file"]
    return doc


class NotAdded(ValueError):
    """이 CLI 를 들일 수 없다. 까닭 한 줄(`detail`)은 화면에 그대로 낸다 - 화면은 그 문장으로 예상된 거절을 가린다(`agentsCopy.js` 의 `EXPECTED_ADOPT_ERROR`)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.detail = message


def _pty_manifest(row: dict[str, Any], live: dict[str, Any], aid: str) -> dict[str, Any]:
    """`launch` 만 있는 하네스 → `surface: "pty"` 에이전트 (D110).

    ⚠️ **`engine.args` 를 만들지 않는다.** 여기서 argv 를 지어내면 D106 이 막아 둔 바로
    그 자리를 뒷문으로 여는 것이 된다 — 이 에이전트는 실제 터미널에 뜨고(D107) 답은
    화면 스크랩이라 `confidence` 가 붙는다. headless 로 쓰려면 사용자가 프로브를 누른다.
    """
    from datetime import datetime

    if not row.get("launch"):
        raise NotAdded(
            f"'{row.get('id')}' has neither a measured argv nor a launch command — "
            "Nabla cannot start it")
    return {
        "id": aid,
        "name": display_name(row),
        "description": f"{display_name(row)} on this machine ({live['path']}).",
        "runtime": "cli",
        "surface": "pty",
        "engine": {"command": live["command"]},
        "harness": {},
        "capabilities": {
            "agentic": True,
            # TUI 재개 문법이 표에 있으면 세션을 이어갈 수 있다는 뜻이다 — 표의 말이지
            # 우리 짐작이 아니다.
            "supports_session": bool(row.get("resume")),
            "workspace": "optional",
            # 권한 다이얼은 TUI 에 안 닿는다. 조용히 무시하는 것과 무시한다고 적어 두는
            # 것은 다르다(D94).
            "permission": "unenforced",
        },
        "auth": row.get("auth") or {},
        "provenance": {
            "source": "harness-catalog",
            "imported_at": datetime.now().isoformat(timespec="seconds"),
            "origin": live["path"],
            "checksum": None,
            "made_as": roster.BASE,          # 이 PC 의 등록 길 — 기반(D172 §5.5 · D195)
        },
        "notes": ("Registered from its launch declaration only — the one-shot argv is not "
                  "measured yet, so it runs in a live terminal. Probe it to add a headless "
                  f"path. Terminal injection mode: {row.get('inject') or 'unknown'}."),
        "source": roster.USER_SOURCE,
    }


class AlreadyAdded(NotAdded):
    """이 CLI 를 가리키는 기본 등록이 이미 있다 — 사람의 Add 한 번이 두 번 닿았다(라우트가 409 로 낸다)."""


def _plan(harness_id: str, *, agent_id: Optional[str] = None, allow_pty: bool = False,
          once: bool = False) -> dict[str, Any]:
    """들이기의 계산 — **아무것도 쓰지 않는다**. 미리보기(`import_harness(dry_run=True)`)와 실제 들이기가 이 한 계산을 지나므로
    보여 준 것과 쓰는 것이 갈라지지 않는다(번들의 `storage.models_to_add` 와 같은 결). 반환 `{"agent": 쓸 manifest,
    "new_model": 새로 만들 models.json 행 | None}`. 갈래는 `adopt` 독스트링 그대로다.

    `once` 면 이 CLI 를 가리키는 기본 등록이 이미 있을 때 `AlreadyAdded` 다(D518) — Add agent 의 Add 는 행이 다시 그려지기 전 몇 초
    동안 한 번 더 눌릴 수 있었고, 그때마다 `<id>-2` 가 생겼다(2026-10-28 실측: 들인 뒤 약 5초 동안 행이 `Ready` + Add 그대로였다).
    판정은 상태 `in_roster` 가 아니라 `suggested_id` 가 없다는 것이다 — 같은 id 의 다른 편 때문에 `in_roster` 인 행은 `ghostly-2` 로
    들어가야 하고(`test_a_pty_agent_is_recognised_by_its_command_not_its_id`), 계정만 남은 행(`default_missing`)은 들일 수 있어야 한다."""
    row = get(harness_id)
    if row is None:
        raise KeyError(harness_id)
    if row.get("orca_hosted"):
        raise NotAdded(f"'{harness_id}' only runs inside Orca itself — Nabla cannot launch it")

    live = next((r for r in scan(include_missing=True) if r["id"] == harness_id), None)
    if live is None or live["status"] == NOT_FOUND:
        raise NotAdded(f"'{harness_id}' is not installed on this machine")
    if once and live["status"] == IN_ROSTER and live["suggested_id"] is None:
        raise AlreadyAdded(f"{display_name(row)} is already in your agents")

    aid = (agent_id or live["suggested_id"]
           or _suggest_id(_base_id(row), {a["id"] for a in roster.list_agents()})).strip()
    entry = None
    if live["model_id"]:
        entry = next((m for m in storage.list_models()
                      if isinstance(m, dict) and m.get("id") == live["model_id"]), None)
    if entry is not None:
        return {"agent": _catalog_manifest(row, live, aid, entry), "new_model": None}
    if not row.get("headless"):
        if allow_pty:
            return {"agent": _pty_manifest(row, live, aid), "new_model": None}
        raise NotAdded(
            f"'{harness_id}' has no run declaration yet — probe it first so the "
            "argv is measured rather than guessed")
    new_model = model_entry(row, agent_id=aid)
    errs = storage.validate_model_entry(new_model)
    if errs:
        raise NotAdded("model entry: " + "; ".join(errs))
    return {"agent": _catalog_manifest(row, live, aid, new_model), "new_model": new_model}


def import_harness(harness_id: str, *, agent_id: Optional[str] = None, allow_pty: bool = False,
                   confirm: bool = False, dry_run: bool = False, once: bool = False) -> dict[str, Any]:
    """하네스 한 편을 로스터로 들이는 신뢰 검토 봉투 — `POST /registry/roster/import` 의 몸통(2026-09-27, 번들 V2-S-5 와 같은 규칙).

    이 기계에 **새로 생기는 실행 선언**은 카탈로그의 실측 argv(`headless`)로 만드는 `models.json` 행 하나뿐이다 — 그것이 `risks.models`
    (`storage.model_declaration`, 번들과 같은 모양)이고 있으면 `needs_review`. 이미 있는 행(내장 어댑터·폼 등록)을 가리키거나 `launch`
    만으로 pty 에이전트를 만드는 갈래는 새 선언이 없다(`launch` 는 들이기 전에도 스캔 행의 Terminal 이 띄우는 선언이다).
    `confirm` 없이 들이면 그 새 행은 꺼진 채(`DISABLED_REASON`, `available: false`, 무인 명령 없음) 들어오고, 켜는 길은 폼 저장이다.
    manifest 의 상속 하네스·pty 기본(D111)은 빼지 않는다 — 이 기계의 CLI 를 스캔해 들인 에이전트의 **정의**이고, 번들이 남의 팀
    노드로 올리는 다이얼과 달리 넓히는 값이 아니다.

    반환: dry_run 이면 `{dry_run, harness_id, agent(초안), risks, needs_review, confirmed}`, 아니면 `{harness_id, agent(저장본), risks,
    needs_review, confirmed, disabled_models, warnings}`. 규칙 밖(없는 하네스·설치 안 됨·실측 전)은 KeyError·ValueError,
    `once` 인데 이미 들인 CLI 는 `AlreadyAdded`(ValueError 의 한 갈래).

    `once` 로 쓰는 들이기(사람의 Add)는 자동 등록의 잠금(`_ADOPT_LOCK`) 안에서 계산하고 쓴다 — 앱이 열릴 때의 자동 등록과 같은 순간에
    같은 행을 누르면 둘 다 "아직 없다" 고 계산해 `claude-2` 가 생기던 잔여(분야 05)를 닫는다. 자동 등록 · Settings 의 켜기는 `once` 를 쓰지
    않으므로 같은 잠금을 두 번 잡지 않는다.

    로그인은 묻지 않는다 - 그 물음은 CLI 마다 몇 초가 걸리고 들이기는 답을 쓰지 않는다. 같은 계정이 둘인지는 저장이 따로 확인한다(`accounts.store`).
    """
    from backend import availability

    with _ADOPT_LOCK if once and not dry_run else nullcontext(), availability.display_reads():
        return _import_harness(harness_id, agent_id=agent_id, allow_pty=allow_pty, confirm=confirm,
                               dry_run=dry_run, once=once)


def _import_harness(harness_id: str, *, agent_id: Optional[str], allow_pty: bool, confirm: bool,
                    dry_run: bool, once: bool) -> dict[str, Any]:
    plan = _plan(harness_id, agent_id=agent_id, allow_pty=allow_pty, once=once)
    new = plan["new_model"]
    risks: dict[str, list[dict[str, Any]]] = {"models": [storage.model_declaration(new)] if new else []}
    out: dict[str, Any] = {"harness_id": harness_id, "risks": risks, "needs_review": bool(risks["models"]),
                           "confirmed": confirm}
    if dry_run:
        return {"dry_run": True, **out, "agent": plan["agent"]}
    warnings: list[str] = []
    if new is not None:
        storage.save_model(new, disabled_reason=None if confirm else DISABLED_REASON)
        argv = " ".join([str(new.get("command") or "?"), *[str(a) for a in (new.get("cli") or {}).get("args") or []]])
        warnings.append(f"Model '{new['id']}' runs '{argv}' — "
                        + ("added as-is from the harness catalog" if confirm
                           else "added disabled; open the agent and choose Review and enable"))
    saved = roster.save_agent(plan["agent"])
    return {**out, "agent": saved, "disabled_models": [] if (confirm or new is None) else [new["id"]],
            "warnings": warnings}


def adopt(harness_id: str, *, agent_id: Optional[str] = None,
          allow_pty: bool = False, confirm: bool = False) -> dict[str, Any]:
    """`ready` 인 하네스 한 편을 로스터 에이전트로 들인다 (D106 · D110). 반환은 저장한 manifest.

    두 갈래가 있고 **둘 다 실행 선언이 있어야** 한다.

    1. `models.json` 에 이미 행이 있다(내장 어댑터 다섯 · 폼으로 붙인 것) → 그 행을 가리킨다.
    2. 프로브가 argv 를 실측했다 → 그 argv 로 `models.json` 행을 먼저 만들고 가리킨다. **`confirm` 이 없으면 그 행은 꺼진 채다**
       (`import_harness` — 사람이 argv 를 보고 켠다).

    ⚠️ **argv 없이 들이지 않는다.** 정체성만 있고 실행 선언이 없으면 "있는데 안 도는"
    항목이 된다 — D94 가 `models.json` 반대 방향에서 겪은 그 병이다.

    `allow_pty=True` 는 **세 번째 문**이다(S5, D110). 한 번 묻기 argv 는 여전히 짐작하지
    않되, Orca 표에 실재하는 `launch`(TUI 를 띄우는 선언)만으로 `surface: "pty"` 에이전트를
    만든다. 곧 `installed` 은 "실행 선언이 없다" 가 아니라 "**한 번 묻기** 실행 선언이
    없다" 이고, 터미널에 띄우는 선언은 있다 — 그 사실만큼만 manifest 에 적는다.
    기본값이 `False` 인 것은 규칙을 무르지 않았다는 뜻이다.
    """
    return import_harness(harness_id, agent_id=agent_id, allow_pty=allow_pty, confirm=confirm)["agent"]


# 자동 등록 직렬화(S19) — Agents 띠의 `Rescan` 이 앱이 열릴 때의 자동 등록(D498)과 겹치면 `_plan` 이 다시 스캔해 같은 CLI 를 `claude-2` 로 한 번
# 더 들일 수 있다(`_plan` 에는 IN_ROSTER 거절이 없고 `roster.save_agent` 에는 유일성 검사가 없다). `_plan` 에 거절을 더하지 않는다 —
# 이미 있는 id 를 피해 `ghostly-2` 로 들이는 갈래(`test_a_pty_agent_is_recognised_by_its_command_not_its_id`)가 그 계산을 쓴다.
_ADOPT_LOCK = threading.Lock()


def adopt_all(*, allow_pty: bool = True, confirm: bool = False) -> dict[str, Any]:
    """이 기계에서 찾은 것 중 로스터에 없는 것을 전부 들인다 (D110).

    ⚠️ **모델을 부르지 않는다.** 프로브는 과금이라 여기서 자동으로 돌지 않는다 —
    입구는 에이전트 상세의 `Test`(`harness_probe.probe_agent`) 하나뿐이다. 여기서 하는 일은 이미 아는
    사실(PATH · `models.json` · Orca 표)로 manifest 를 쓰는 것뿐이다.

    화면이 앱이 열릴 때(D498) **사람 없이** 부르는 길이라 기본은 확인 없음이다 — 카탈로그의 실측 argv 로 새로 만든 모델은 꺼진 채
    들어오고 `disabled_models` 가 그 목록이다(`import_harness`). 이미 있는 실행 선언을 가리키는 편·pty 편은 종전 그대로다.

    한 편이 실패해도 나머지는 들인다 — 한 하네스 때문에 등록 전체가 죽으면 사용자는
    무엇이 막혔는지도 모른다.

    한 번에 하나만 돈다(`_ADOPT_LOCK`, S19) — 겹친 두 호출의 뒤엣것은 앞엣것이 들인 편을 `in_roster` 로 보고 건너뛴다.
    """
    from backend import availability
    from backend.accounts import store as accounts

    with _ADOPT_LOCK:
        with availability.display_reads():      # 첫 화면이 기다린다 - 로그인은 줄이 선 뒤에 그 줄에서 묻는다
            found = scan()
        added: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        disabled: list[str] = []
        for live in found:
            status = live["status"]
            if status in (IN_ROSTER, ORCA_HOSTED, NOT_FOUND):
                skipped.append({"id": live["id"], "status": status})
                continue
            try:
                vendor = live["id"]
                # 삭제와 같은 등록 쓰기 잠금에서 제외 표지와 현재 등록을 확인한다.
                # scan 이후 다른 요청이 지우거나 새로 등록해도 옛 목록으로 되살리지 않는다.
                with repository_edit.transaction():
                    if accounts.auto_adopt_excluded(vendor):
                        skipped.append({"id": vendor, "status": "excluded"})
                        continue
                    if vendor in accounts.ENV_NAMES and accounts.has_native_account(vendor):
                        skipped.append({"id": vendor, "status": IN_ROSTER})
                        continue
                    res = import_harness(vendor, allow_pty=allow_pty, confirm=confirm)
            except (KeyError, ValueError) as e:
                reason = api_errors.own_detail(e, fallback="Check the installation and try adding this agent manually.", context="automatic registration")
                errors.append({"id": live["id"], "error": reason})
                continue
            except OSError:
                errors.append({"id": live["id"], "error": "Could not check automatic registration."})
                continue
            added.append(res["agent"])
            disabled += res["disabled_models"]
        return {"added": added, "skipped": skipped, "errors": errors, "disabled_models": disabled}
