"""설치 위치 탐지와 등록 동작. WSL에는 고정된 command -v만 보내며 모델을 호출하지 않는다."""
from __future__ import annotations

import copy
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from backend import _winexec, grok_build, harness_acp, harness_catalog, hostpath, read_scope, roster, storage
from backend.agent_installers import CATALOG

IS_WINDOWS = os.name == "nt"
_LOCK = Lock()
_SCAN_LOCK = Lock()
_SCAN_CACHE = None
# 시작한 훑기의 수와 `_SCAN_CACHE` 를 만든 훑기의 차례. 시각이 아니라 차례로 견준다 - Windows 의 단조 시계는 한 눈금이 15ms 라 방금 전과 방금 뒤를 못 가린다
_SCANS = 0
_SCAN_CACHE_SEQ = 0


def _run(argv):
    # 표준 입력은 NUL 이다 - WSL 이 깔리지 않은 PC 의 `wsl.exe` 는 콘솔을 물려받으면 "아무 키나 누르면 설치" 를 묻고 제한 시간 8초를 다 기다린다
    # (2026-12-22 실측: 물려받은 콘솔 7,997ms, NUL 20ms). 상주 백엔드는 숨은 콘솔에서 돌아 그 물음이 보이지도 않는다
    return subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=8, creationflags=_winexec.NO_WINDOW)


def _decode(raw):
    if isinstance(raw, str):
        return raw.replace("\x00", "")
    return raw.decode("utf-16-le" if b"\x00" in raw else "utf-8", errors="replace").lstrip("\ufeff")


def wsl_distros():
    if not IS_WINDOWS or hostpath.no_wsl_distro() or not shutil.which("wsl.exe"):
        return []
    try:
        result = _run(["wsl.exe", "-l", "-q"])
        return [s for line in _decode(result.stdout).splitlines()
                if (s := line.strip()) and len(s) <= 128 and not any(ord(c) < 32 for c in s)
                and not any(c in s for c in "/\\")
                and not s.startswith("docker-desktop")] if result.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        return []


def _wsl_paths(distro, binaries):
    # 명령 이름은 정적 표에서만 온다. 배포판 이름은 argv 한 칸이라 셸 코드에 끼우지 않는다.
    bins = [b for b in binaries if re.fullmatch(r"[A-Za-z0-9_.-]+", b)]
    if not bins:
        return {}, None
    script = ('for b in ' + ' '.join(bins) + '; do p=$(command -v "$b" 2>/dev/null); '
              'case "$p" in /*) printf "%s\\t%s\\n" "$b" "$p";; esac; done')
    try:
        result = _run(["wsl.exe", "-d", distro, "--exec", "/bin/sh", "-lc", script])
        if result.returncode:
            return {}, "Could not inspect WSL " + distro
        paths = {}
        for line in _decode(result.stdout).splitlines():
            b, sep, p = line.partition("\t")
            if sep and b in bins and _linux_binary_path(p):
                paths[b] = p
        return paths, None
    except (OSError, subprocess.SubprocessError):
        return {}, "Could not inspect WSL " + distro


def _wsl_real(distro, path):
    """배포판 안에서 링크를 푼 경로(모르면 None) - Windows 에서는 그 링크를 풀 수 없다."""
    try:
        result = _run(["wsl.exe", "-d", distro, "--exec", "readlink", "-f", path])
    except (OSError, subprocess.SubprocessError):
        return None
    return _decode(result.stdout).strip() or None if result.returncode == 0 else None


def _inspect_distros(distros, bins):
    """배포판마다의 `_wsl_paths` 를 함께 돌려 같은 차례로 돌려준다 - 멈춰 있던 배포판이 깨어나는 몇 초가 배포판 수만큼 쌓이지 않는다."""
    if len(distros) < 2:
        return [_wsl_paths(distro, bins) for distro in distros]
    with ThreadPoolExecutor(max_workers=min(len(distros), 4), thread_name_prefix="nabla-wsl-scan") as pool:
        return list(pool.map(lambda distro: _wsl_paths(distro, bins), distros))


def cached_detections():
    """마지막 검사 결과를 나이와 무관하게(없으면 None) - WSL 을 깨우지 않는다. 화면의 상태 읽기(D642, `roster_api.screen_status`)가 쓰고, 새로 고침은 뒤에서 `detections()` 가 한다."""
    # 잠금 없이 읽는다 - 훑기는 WSL 명령을 기다리는 동안 `_SCAN_LOCK` 을 쥐고, 끝나면 결과 튜플을 한 번에 바꿔 끼운다(이름 하나의 대입은 원자적이다).
    # 그래서 여기서 읽는 것은 언제나 끝난 훑기 하나의 사본이고, 도는 훑기 뒤에 서지 않는다(PR #558 교차 검토 1차)
    snap = _SCAN_CACHE
    return copy.deepcopy(snap[1]) if snap else None


def detections(refresh=False):
    """한 배포판당 한 프로세스로 검사한다. GET마다 WSL을 깨우지 않도록 짧게 캐시한다.

    `refresh` 는 **부른 뒤에 시작한** 훑기의 답을 받는다. 잠금을 기다리는 동안 그런 훑기가 하나 끝났으면 그 답을 나눠 쓴다 - 화면 하나가 열리며
    여러 자리에서 함께 다시 찾아도 도는 것 하나와 그 뒤의 하나, 둘이 끝이다(부르기 전에 시작한 훑기는 방금 깐 CLI 를 놓쳤을 수 있어 쓰지 않는다)."""
    global _SCANS, _SCAN_CACHE, _SCAN_CACHE_SEQ
    asked = _SCANS
    with _SCAN_LOCK:
        if _SCAN_CACHE and (_SCAN_CACHE_SEQ > asked if refresh else time.monotonic() - _SCAN_CACHE[0] < 30):
            return copy.deepcopy(_SCAN_CACHE[1])
        _SCANS = seq = _SCANS + 1
        hostpath.refresh_path()
        bins = sorted({b for r in CATALOG for b in r["bins"]})
        with read_scope.scope():                          # PATH 폴더의 확인을 명령마다가 아니라 훑기마다 한 번 한다
            local = {b: p for b in bins if (p := harness_catalog.installed_path(b))}
        distros = wsl_distros()
        rows, errors = [], []
        locations = [("Windows" if IS_WINDOWS else "Local", None, local)]
        for distro, (paths, error) in zip(distros, _inspect_distros(distros, bins)):
            locations.append(("WSL " + distro, distro, paths))
            if error:
                errors.append(error)
        for item in CATALOG:
            for location, distro, paths in locations:
                binary = next((b for b in item["bins"] if b in paths), None)
                # Nabla 가 띄우는 하네스(`harness_acp`, D880)는 이 PC 의 것만이다 - 리눅스의 `dsh` 는 다른 프로그램일 수 있고 WSL 안에서는 띄우지 않는다
                if not binary or (distro and harness_acp.get(item["id"]) is not None):
                    continue
                row = {"id": item["id"], "name": item["name"], "location": location,
                       "distro": distro, "binary": binary, "path": paths[binary]}
                # 새 Grok Build 가 옛 이름(`cursor-agent`)으로도 불리게 이어 둔 것인가(D862)
                if grok_build.successor(item["id"]) and grok_build.is_new_program(row["path"], distro and _wsl_real(distro, row["path"])):
                    row["renamed"] = True
                rows.append(row)
        value = {"installed": rows, "distros": distros, "errors": errors}
        _SCAN_CACHE, _SCAN_CACHE_SEQ = (time.monotonic(), value), seq
        return copy.deepcopy(value)


def _built(agent):
    """사람이 역할을 주어 지은 에이전트인가. 만든 길을 적지 않은 옛 등록은 분류(`agent_class`)가 커스텀이어도 그 CLI 의 등록으로 둔다 - 켜고 끌 자리가 그 CLI 의 줄뿐이다."""
    made = agent.get("provenance") if isinstance(agent.get("provenance"), dict) else {}
    return roster.is_specialized(agent) and (made.get("made_as") == roster.CUSTOM or made.get("source") == "form")


def _harness_of(agent):
    """이 등록이 띄우는 CLI 의 하네스 id(모르면 None). 지은 에이전트는 그 하네스의 등록이 아니다 - 켜기 · 끄기 · 계정 복사 대상에서 빼고, 그 CLI 의 줄을 대표하지도
    않는다(`bug_finder.json` 은 파일 이름 차례로 `deepseek.json` 앞에 온다)."""
    if roster.is_custom_spec(agent) or _built(agent):
        return None
    command = (agent.get("engine") or {}).get("command") or (roster.declared_entry(agent) or {}).get("command")      # 가용성은 묻지 않는다 - CLI 마다 몇 초다
    row = harness_catalog.row_for(agent.get("id"), command)
    return row["id"] if row else None


def _agents_for(found):
    return [agent for agent in roster.list_agents()
            if (agent.get("engine") or {}).get("wsl_distro") == found["distro"] and _harness_of(agent) == found["id"]]


def base_registrations():
    """역할을 주어 지은 것이 아닌 등록 모두 - `(그 CLI 의 하네스 id 또는 None, 등록, 계정 하나에 따로 붙인 등록인가)`. 본인의 다른 컴퓨터에 보이는 제공자 목록이다(D883)."""
    rows = [(_harness_of(agent), agent) for agent in roster.list_agents() if roster.agent_class(agent) == roster.BASE and not roster.is_specialized(agent)]
    return [(hid, agent, hid is not None and _own_account(agent, hid)) for hid, agent in rows]


def connectable(chat_rows):
    """대화의 에이전트가 이어 달라고 카드를 낼 수 있는 제공자(D880) - 설치 표의 차례로 `{id, name, also, worksIn, personOnly, agentId, connected}`. `chat_rows` 는
    `chat_engines.chat_installed()` 다. 띄울 길이 없는 행과, 등록이 없는데 다른 CLI 로 이어진 행(Cursor)은 없다. 이름과 이어졌는지만 말한다 - 경로 · 계정 · 키는 싣지 않는다.
    `personOnly` 는 Chat 에서 그 위의 에이전트에게 사람만 일을 시킬 수 있다는 말이다: 다른 에이전트와 Chat 의 팀장이 맡기지 못한다(`chat_harness_agents.only_person`).

    이어졌다는 것은 약속한 곳에서 돈다는 말이다: Chat 에서 도는 하네스는 Chat 의 거절이 없어야 한다. 팀이나 터미널에서만 도는 하네스는 Chat 이 제 자리가 아니라는 말(`unsupported_base`)만
    하므로 켜져 있는지와 깔리고 로그인됐는지를 여기서 본다."""
    from backend import chat_engines, chat_harness_agents, harness_acp

    refusals = {row["agentId"]: (row["refusal"] or {}).get("code") for row in chat_rows}
    registered = {}
    for agent in roster.list_agents():
        if agent["id"] in refusals and (hid := _harness_of(agent)):
            registered.setdefault(hid, []).append(agent)

    def works(agent, in_chat):
        code = refusals[agent["id"]]
        return code is None or (not in_chat and code == "unsupported_base" and agent.get("enabled") is not False
                                and chat_engines.setup_refusal(agent) is None)

    reach = harness_catalog.works_in_table()
    out = []
    for row in CATALOG:
        works_in, mine = reach.get(row["id"]), registered.get(row["id"], [])
        if works_in is None or (not mine and grok_build.successor(row["id"])):
            continue
        in_chat = works_in in (harness_catalog.CHAT, harness_catalog.CHAT_ONLY)
        ready = next((agent for agent in mine if works(agent, in_chat)), None)
        out.append({"id": row["id"], "name": row["name"], "also": row["also"], "worksIn": works_in,
                    "personOnly": chat_harness_agents.on_your_key(harness_acp.get(row["id"])),
                    "agentId": (ready or next(iter(mine), {})).get("id"), "connected": ready is not None})
    return out


def _entry(mid):
    return next((m for m in storage.list_models() if m.get("id") == mid), {}) if mid else {}


def _own_account(agent, hid):
    """계정 하나에 따로 붙인 등록인가 - `account` 메타나 그 벤더의 설정 폴더 환경 변수가 있다."""
    from backend.accounts import store as accounts
    env = (agent.get("engine") or {}).get("env") or {}
    return bool(agent.get("account") or env.get(accounts.ENV_NAMES.get(hid, "")))


def _stand_in(agents, hid, default):
    """한 하네스의 줄이 대표하는 등록(없으면 None) - 줄의 상태 · Sign in · 스위치 · 상세가 이 등록에 닿는다. 로스터는 파일 이름 차례라 그냥 첫 편을 고르면
    `claude-work.json` 이 `claude.json` 앞에 온다. 차례: 끝점이 없는 편(끝점의 에이전트는 키로 돌아 로그인이 소용없다) → 켜진 편 → Chat 의 기본 → 그 CLI 자신의 등록."""
    return min(agents, default=None, key=lambda a: (
        roster.agent_on_custom_endpoint(a), a.get("enabled") is False, a["id"] != default, _own_account(a, hid)))


@read_scope.scoped
def snapshot(refresh=False):
    from backend.accounts import names, store as accounts
    data = detections(refresh)
    default = (storage.app_settings().get("chat_defaults") or {}).get("agent")
    reach = harness_catalog.works_in_table()
    rows, data["installed"] = data["installed"], []
    for found in rows:
        agents = _agents_for(found)
        if found.pop("renamed", False) and not agents:
            continue                                      # 이름뿐이다 - 쓰던 등록이 있으면 그 줄을 남긴다(그 프로그램으로도 돈다)
        data["installed"].append(found)
        selected = _stand_in(agents, found["id"], default)
        # 계정 화면은 화면이 아는 벤더에만 내건다(`accounts.ADVERTISED`, D721)
        shown = found["id"] in accounts.ADVERTISED and found["distro"] is None
        about = next(r for r in CATALOG if r["id"] == found["id"])
        found.update(agent_id=selected["id"] if selected else None, also=about["also"], website=about["website"],
                     enabled=any(a.get("enabled") is not False for a in agents),
                     default=bool(selected and selected.get("enabled") is not False and selected["id"] == default),
                     works_in=reach.get(found["id"]),
                     accounts_supported=shown,
                     account_setup=accounts.setup_hint(found["id"]) if shown else None,
                     agents=[{"id": a["id"], "name": a.get("name") or a["id"], "title": names.title(a),
                              "enabled": a.get("enabled") is not False, "default": a["id"] == default,
                              "removable": a.get("source") == roster.USER_SOURCE and a.get("schema") != roster.SPEC_VERSION,
                              "account_explicit": shown and _own_account(a, found["id"]),
                              "account": accounts.describe(a) if shown else None,
                              "relinkable": shown and accounts.relinkable(a)}
                             for a in agents])
    grok_build.annotate(data)
    installed_ids = {r["id"] for r in data["installed"]}
    # 다른 CLI 로 이어진 것(Cursor → Grok Build)은 새로 깔라고 내놓지 않는다(D862)
    data["available"] = [{"id": r["id"], "name": r["name"], "also": r["also"], "website": r["website"],
                          "source": r["source"], "note": r["note"], "works_in": reach.get(r["id"]),
                          "install": r["windows"] if IS_WINDOWS else r["unix"],
                          "wsl_install": r["unix"] if IS_WINDOWS and not r["windows"] else None}
                         for r in CATALOG if r["id"] not in installed_ids and not grok_build.successor(r["id"])]
    data["logins"] = logins()
    return data


def logins():
    """하네스 id → 공식 로그인 명령과 문서(Settings › Connections 의 구독 줄이 글로 보인다). 실행은 앱 안 로그인 창이 같은 고정 표로만 한다(D474).
    `device` 는 같은 CLI 의 장치 코드 길 — 글로만 보이고 Nabla 는 실행하지 않는다(`agent_installers.DEVICE_LOGINS`)."""
    from backend.agent_installers import DEVICE_LOGINS, LOGIN_COMMANDS

    out = {}
    for hid, (argv, docs) in LOGIN_COMMANDS.items():
        device = DEVICE_LOGINS.get(hid)
        out[hid] = {"command": " ".join(argv), "docs": docs,
                    "device": {"command": device[0], "site": device[1]} if device else None}
    return out


def installer(hid, distro=None):
    row = next((r for r in CATALOG if r["id"] == hid), None)
    if row is None:
        raise ValueError("Unknown installer")
    if distro:
        if distro not in wsl_distros():
            raise ValueError("WSL distribution is not available")
        command = row["unix"]
        argv = ["wsl.exe", "-d", distro, "--", "bash", "-l"]
    else:
        from backend.terminal.session import shell_argv
        command = row["windows"] if IS_WINDOWS else row["unix"]
        argv = shell_argv()
    if not command:
        raise ValueError("Use the official installation guide")
    if any(ord(c) < 32 for c in command):
        raise ValueError("Invalid installer command")
    return argv, command


def set_enabled(hid, distro, enabled):
    """명시적 토글 한 번이 등록을 승인한다. 기존 실행 선언의 검토 빗장은 유지한다."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false")
    from backend import repository_edit

    with _LOCK:
        found = next((r for r in detections(True)["installed"] if r["id"] == hid and r["distro"] == distro), None)
        if not found:
            raise ValueError("Agent is no longer installed; rescan")
        if enabled and not _agents_for(found):
            if found.get("renamed"):
                raise ValueError(f"The {found['binary']} command here is {grok_build.successor(hid)['name']}. Add that instead.")
            # `_register` 는 `_ADOPT_LOCK` → `repository_edit.transaction()` 순으로 잠근다(잠금 역전 방지)
            _register(hid, distro, found)
        with repository_edit.transaction():
            agents = _agents_for(found)
            if enabled and distro is None:
                from backend.accounts import store as accounts
                if hid in accounts.ENV_NAMES:
                    account_agents = [doc for doc in agents if accounts.is_account_registration(doc, hid)]
                    account_ids = {d.get("id") for d in account_agents}
                    other_enabled = any(
                        a.get("enabled") is not False and a.get("id") not in account_ids
                        and not (isinstance(a.get("engine"), dict) and a["engine"].get("wsl_distro"))
                        and not roster.is_custom_spec(a)
                        and accounts.vendor_of(a) == hid
                        and accounts.is_account_registration(a, hid)
                        for a in roster.list_agents()
                    )
                    if len(account_agents) > 1 or other_enabled:
                        seen_key_sets: list[frozenset[tuple[str, str]]] = []
                        seen_dirs: set[str] = set()
                        for doc in account_agents:
                            accounts.assert_unique_enabled_agent({**doc, "enabled": True}, prev=doc)
                            folder_fp = accounts.registration_config_dir(doc)
                            if folder_fp and folder_fp in seen_dirs:
                                raise accounts.DuplicateAccountError(
                                    str(doc.get("id") or ""),
                                    str(doc.get("name") or doc.get("id") or ""),
                                )
                            if folder_fp:
                                seen_dirs.add(folder_fp)
                            accounts._invalidate_agent_identity(doc)
                            keys, conclusive = accounts._probe_agent_identity(doc, cached_only=False, fresh=True)
                            if not conclusive:
                                raise accounts.AccountVerificationError(accounts.UNVERIFIED_ACCOUNT_MSG)
                            if not keys:
                                continue
                            for prev_keys in seen_key_sets:
                                if prev_keys & keys:
                                    raise accounts.DuplicateAccountError(
                                        str(doc.get("id") or ""),
                                        str(doc.get("name") or doc.get("id") or ""),
                                    )
                                if not accounts._keys_comparable_and_distinct(prev_keys, keys):
                                    raise accounts.AccountVerificationError(accounts.UNVERIFIED_ACCOUNT_MSG)
                            seen_key_sets.append(keys)
            for doc in agents:
                roster.save_agent({**doc, "enabled": enabled}, base_version=repository_edit.version_of(doc))
            if not enabled:
                default = (storage.app_settings().get("chat_defaults") or {}).get("agent")
                if any(a["id"] == default for a in agents):
                    storage.save_app_settings({"chat_defaults": {"agent": None}})
    return snapshot()


def _register(hid, distro, found):
    """켜기가 처음 닿은 CLI 를 등록한다 - 자동 등록(`harness_catalog.adopt_all`)과 같은 잠금(`_ADOPT_LOCK`) 안에서 다시 보고 쓴다.

    잠금 밖에서 "아직 없다" 를 보고 들이면 앱이 열릴 때의 자동 등록이 그 틈에 같은 CLI 를 먼저 들여 `<id>-2` 가 생긴다(D518 이 Add 경로에서 고친 병과 같다).
    잠금 안의 재확인이 등록을 찾으면 그것을 켠다. 들이기 자체는 `once` 를 쓰지 않는다 - 같은 잠금을 다시 잡게 되고, 재확인이 이미 그 몫을 한다."""
    with harness_catalog._ADOPT_LOCK:
        agents = _agents_for(found)
        if agents:
            return agents
        if distro:
            row = harness_catalog.get(hid)
            if not row or not row.get("launch"):
                raise ValueError("This agent has no verified terminal launch; use the official guide")
            aid = re.sub(r"[^a-z0-9_-]", "-", (hid + "-" + distro).lower())[:32]
            if roster.exists(aid):
                raise ValueError("Agent id already exists")
            doc = harness_catalog._pty_manifest(row, {"command": found["binary"], "path": found["path"]}, aid)
            doc.update(harness_mode="inherit")
            doc["engine"]["wsl_distro"] = distro
            return [roster.save_agent(doc)]
        plan = harness_catalog._plan(hid, allow_pty=True)
        if plan.get("new_model"):
            row = harness_catalog.get(hid)
            return [roster.save_agent(harness_catalog._pty_manifest(row,
                    {"command": found["binary"], "path": found["path"]}, plan["agent"]["id"]))]
        return [harness_catalog.import_harness(hid, allow_pty=True, confirm=False)["agent"]]


def set_default(agent_id):
    from backend import repository_edit

    with _LOCK, repository_edit.transaction():
        doc = roster.get_agent(agent_id)
        if not doc or doc.get("enabled") is False:
            raise ValueError("Enable and register this agent first")
        engine = doc.get("engine") or {}
        found = next((r for r in detections(True)["installed"] if any(a["id"] == agent_id for a in _agents_for(r))), None)
        if not found:
            raise ValueError("Agent is no longer installed")
        entry = _entry(engine.get("model_id"))
        if entry.get("available") is False:
            raise ValueError("Review and enable the execution declaration in Agent Hub first")
        storage.save_app_settings({"chat_defaults": {"mode": "agent", "agent": agent_id}})
        return snapshot()


def wsl_argv(doc, argv):
    """기존 PTY launch에 전송로만 얹는다. 셸 문자열을 만들지 않는다."""
    engine = doc.get("engine") or {}
    distro = engine.get("wsl_distro")
    if not distro:
        return argv
    if not argv:
        raise ValueError("WSL launch command is empty")
    # PTY 등록본의 origin은 감지한 실행 파일 절대 경로다. 로그인 PATH를 다시 추측하지 않는다.
    path = engine.get("command")
    if not _linux_binary_path(path):
        path = (doc.get("provenance") or {}).get("origin")
    if not _linux_binary_path(path):
        paths, _ = _wsl_paths(distro, [argv[0]])
        path = paths.get(argv[0])
    if not _linux_binary_path(path):
        raise ValueError("WSL agent has no native Linux executable; rescan in Agent Hub › Providers")
    return ["wsl.exe", "-d", distro, "--exec", path, *argv[1:]]


def _linux_binary_path(path):
    return (isinstance(path, str) and path.startswith("/") and not path.startswith("/mnt/")
            and not any(ord(c) < 32 for c in path))
