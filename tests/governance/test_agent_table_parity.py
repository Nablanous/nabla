"""에이전트 표 일치 잠금(D711 U1) - 같은 CLI 에이전트를 가리키는 표들이 서로 갈라지지 않게 맞댄다. 동작은 바꾸지 않는다.

정본 이름은 하네스 카탈로그(`registry/harnesses.json`)의 `id` 다. 실행 파일 이름(`detect` · `detect_aliases`)은 그 id 의 별명으로 본다
(설정 요약 · 인벤토리 · 프로브의 표는 실행 파일 이름을 열쇠로 쓴다). 실행 파일도 카탈로그 id 도 아닌 철자는 `SPELLINGS` 에 출처와 함께 적는다.

시험마다 실제로 어긋난 집합을 계산해 `KNOWN_GAPS[<검사>]` 와 **같은지** 잰다. 새 어긋남이 생기면 빨갛고, 어긋남을 고쳤는데 예외 목록에
남겨 두어도 빨갛다(예외가 낡지 않는다). 정비 단위(D711 U2 ~ U12)가 고칠 때마다 이 목록에서 줄을 지운다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend import agent_installers, agent_login, availability, chat_engine, chat_engines, harness_capabilities, harness_instructions
from backend import harness_acp, harness_inventory, harness_probe, harness_settings, usage
from backend.accounts import identity as account_identity
from backend.accounts import store as account_store
from backend.executor import adapters as cli_adapters

from _paths import REPO_ROOT

HARNESS_ROWS = json.loads((REPO_ROOT / "registry" / "harnesses.json").read_text(encoding="utf-8"))["harnesses"]
MODEL_CATALOG = json.loads((REPO_ROOT / "registry" / "model-catalog.json").read_text(encoding="utf-8"))
CONNECT_MODEL = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "connect" / "connectModel.js"
ACCOUNT_DRAFT = REPO_ROOT / "frontend" / "src" / "features" / "accounts" / "accountDraft.js"
RUNTIME = REPO_ROOT / "runtime"
BUILT_IN_DRIVERS = RUNTIME / "apps" / "server" / "src" / "provider" / "builtInDrivers.ts"

CATALOG_IDS = frozenset(row["id"] for row in HARNESS_ROWS)

#: 실행 파일 이름도 카탈로그 id 도 아닌 철자 → 정본 id. 줄마다 쓰는 자리를 적는다. 쓰는 자리가 없어지면 `test_every_spelling_is_still_used` 가 빨갛다
SPELLINGS = {
    "claude-code": "claude",      # 모델 카탈로그의 하네스 id(`registry/model-catalog.json` 의 `harnesses`)
    "kimi-cli": "kimi",           # 모델 카탈로그의 하네스 id, 옛 python Kimi CLI 의 실행 파일(어댑터 표가 하위호환으로 받는다)
    "claudeAgent": "claude",      # 채팅 엔진의 Claude Code 드라이버 이름(엔진 계약 4.8, 바깥 계약이라 바꾸지 않는다)
}

#: 지금 있는 어긋남과 그 까닭. 열쇠 = 검사 이름, 값 = {어긋난 항목: 까닭}. 줄을 더하는 것은 새 어긋남을 받아들이는 일이라 까닭을 꼭 적는다
KNOWN_GAPS: dict[str, dict[str, str]] = {
    # 설정 요약 수집기(`harness_inventory._FAMILIES`)가 있는 계열인데 읽기 전용 설정 요약(`harness_settings.HARNESSES`, D695)이 없다
    "settings_summary": {
        "devin": "Devin 의 설정 파일 요약을 아직 만들지 않았다 - 화면은 `Nabla doesn't have a settings summary for this CLI.` 를 보인다",
        "dsh": "내장 프로필을 쓰는 에이전트라 설정 파일이 없다 - `harness_settings._unsupported` 가 따로 안내한다",
    },
    # 수집기가 있는 계열인데 헤드리스 프로브 계열(`harness_probe.FAMILIES`)이 없다
    "probe_families": {
        "gemini": "Gemini CLI 의 헤드리스 argv 를 이 PC 에서 아직 재지 않았다 - Probe 는 카탈로그 기본 argv 만 쓴다",
        "pi": "Pi 의 헤드리스 argv 를 이 PC 에서 아직 재지 않았다 - Probe 는 카탈로그 기본 argv 만 쓴다",
    },
    # 앱 안 로그인 명령(`agent_installers.LOGIN_COMMANDS`)이 있는데 설정 · 도구 인벤토리 계열이 없다
    "login_without_inventory": {
        "copilot": "GitHub Copilot CLI 는 로그인 표에만 있다 - 인벤토리 · 설정 요약 · 지시문 · 프로브 어느 표에도 계열이 없다(D711 U12 이후)",
    },
    # 서버 로그인 흐름(`LOGIN_FLOWS`)과 화면 구독 줄(`connectModel.SUBSCRIPTIONS` 의 `method`)이 다른 방식을 말한다
    "subscription_method": {
        "grok": "서버는 승인 페이지(auth.x.ai)를 카드에 싣는 브라우저 흐름인데 화면 줄은 `cli`(CLI 안내를 따른다)다 - App PM 조율(D711 U8)",
    },
    # 모델 카탈로그의 하네스 id 가 하네스 카탈로그 id 가 아니다(같은 벤더를 다른 이름으로 부른다)
    "model_catalog_harness_ids": {
        "claude-code": "모델 행 id(`claude-code` · `claude-code-…`)와 등록 manifest 가 이 이름을 쓴다 - 이름 바꾸기는 데이터 이전이라 따로 정한다",
        "kimi-cli": "모델 행 id 와 등록 manifest 가 이 이름을 쓴다 - 이름 바꾸기는 데이터 이전이라 따로 정한다",
        "agy": "실행 파일 이름을 하네스 id 로 썼다(로스터 id 도 `agy`, 분야 05 「결정 없이 굳은 것」) - 이름 바꾸기는 데이터 이전이라 따로 정한다",
    },
    # 모델 카탈로그 하네스의 `command` 가 하네스 카탈로그가 찾는 실행 파일이 아니다
    "model_catalog_commands": {
        "cursor": "모델 카탈로그는 `agent` 를, 설치 · 감지 표는 `cursor-agent` 를 쓴다 - `agent` 는 PATH 의 다른 프로그램과 겹치는 이름이다(agent_installers 주석)",
    },
}


def _canonical(name: str) -> str | None:
    """철자 하나의 정본 카탈로그 id. 모르면 None."""
    if name in CATALOG_IDS:
        return name
    for row in HARNESS_ROWS:
        if name == row.get("detect") or name in (row.get("detect_aliases") or []):
            return row["id"]
    return SPELLINGS.get(name)


def _canonical_set(names) -> set[str]:
    out = set()
    for name in names:
        canon = _canonical(name)
        assert canon is not None, f"`{name}` 이 어느 카탈로그 행에도 풀리지 않는다 - 카탈로그 행 · 실행 파일 이름을 고치거나 SPELLINGS 에 출처와 함께 적는다"
        out.add(canon)
    return out


def _assert_gaps(check: str, actual: set[str]) -> None:
    known = set(KNOWN_GAPS.get(check, {}))
    assert actual == known, (
        f"[{check}] 표 어긋남이 예외 목록과 다르다.\n"
        f"  새 어긋남(고치거나, 까닭과 함께 KNOWN_GAPS 에 적는다): {sorted(actual - known)}\n"
        f"  고쳐진 예외(KNOWN_GAPS 에서 지운다): {sorted(known - actual)}")


def _subscriptions() -> list[dict[str, str | None]]:
    """`connectModel.js` 의 `SUBSCRIPTIONS` 줄을 글자 그대로 읽는다 - 줄마다 {id, name, harness, method}."""
    text = CONNECT_MODEL.read_text(encoding="utf-8")
    block = re.search(r"export const SUBSCRIPTIONS = Object\.freeze\(\[(.*?)\n\]\)", text, re.S)
    assert block, "connectModel.js 에서 SUBSCRIPTIONS 표를 찾지 못했다"
    body = block.group(1)
    rows = [{"id": m.group(1), "name": m.group(2), "harness": m.group(3), "method": m.group(4)}
            for m in re.finditer(r"\{\s*id:\s*'([^']+)',\s*name:\s*'([^']+)'[^{}]*?harness:\s*(?:'([^']+)'|null)[^{}]*?method:\s*'([^']+)'", body, re.S)]
    assert len(rows) == len(re.findall(r"\{\s*id:\s*'", body)) and rows, "SUBSCRIPTIONS 의 줄 모양(id · name · harness · method)이 바뀌었다 - 이 읽개를 맞춘다"
    return rows


def _account_harnesses() -> set[str]:
    text = CONNECT_MODEL.read_text(encoding="utf-8")
    m = re.search(r"export const ACCOUNT_HARNESSES = Object\.freeze\(\[([^\]]*)\]\)", text)
    assert m, "connectModel.js 에서 ACCOUNT_HARNESSES 를 찾지 못했다"
    return set(re.findall(r"'([^']+)'", m.group(1)))


def _account_env_names() -> dict[str, str]:
    text = ACCOUNT_DRAFT.read_text(encoding="utf-8")
    m = re.search(r"export const ACCOUNT_ENV_NAMES = Object\.freeze\(\{([^}]*)\}\)", text, re.S)
    assert m, "accountDraft.js 에서 ACCOUNT_ENV_NAMES 를 찾지 못했다"
    pairs = re.findall(r"([a-z0-9_-]+)\s*:\s*'([^']+)'", m.group(1))
    assert pairs, "ACCOUNT_ENV_NAMES 가 비었다"
    return dict(pairs)


def _runtime_driver_kinds() -> dict[str, bool]:
    """엔진 `BUILT_IN_DRIVERS` 배열의 드라이버마다 그 정의 파일의 `ProviderDriverKind.make("<kind>")` 를 읽는다 - kind → 기본 instance 가 있는가
    (정의에 `hasDefaultInstance: false` 가 없다. 엔진의 `NablaEngineRegistry` 는 기본 instance 가 있는 드라이버만 기본 줄로 받는다)."""
    text = BUILT_IN_DRIVERS.read_text(encoding="utf-8")
    listed = re.search(r"export const BUILT_IN_DRIVERS\b[^=]*=\s*\[(.*?)\];", text, re.S)
    assert listed, "builtInDrivers.ts 에서 BUILT_IN_DRIVERS 배열을 찾지 못했다"
    names = re.findall(r"\b([A-Z][A-Za-z]+Driver)\b", listed.group(1))
    sources: dict[str, str] = {}
    for imported, spec in re.findall(r"import\s*\{([^}]*)\}\s*from\s*\"([^\"]+)\"", text):
        for name in re.findall(r"(?<!type )\b([A-Z][A-Za-z]+Driver)\b", imported):
            sources[name] = spec
    kinds: dict[str, bool] = {}
    for name in names:
        spec = sources.get(name)
        assert spec, f"{name} 의 import 를 찾지 못했다"
        if spec.startswith("."):
            files = [(BUILT_IN_DRIVERS.parent / spec).resolve()]
        else:
            package = re.fullmatch(r"@nabla-engine/([a-z0-9-]+)/server", spec)
            assert package, f"{name} 의 출처 `{spec}` 를 풀 수 없다 - 이 읽개를 맞춘다"
            files = [p for p in (RUNTIME / "packages" / package.group(1) / "src" / "server").glob("*.ts")
                     if re.search(rf"export const {name}\b", p.read_text(encoding="utf-8"))]
        assert len(files) == 1 and files[0].is_file(), f"{name} 의 정의 파일을 하나로 풀지 못했다: {files}"
        source = files[0].read_text(encoding="utf-8")
        found = re.findall(r"const DRIVER(?:_KIND)?\s*=\s*ProviderDriverKind\.make\(\"([A-Za-z]+)\"\)", source)
        assert len(found) == 1, f"{files[0]} 에서 드라이버 kind 를 하나로 읽지 못했다: {found}"
        kinds[found[0]] = re.search(r"\bhasDefaultInstance:\s*false\b", source) is None
    assert len(kinds) == len(names)
    return kinds


# ── 하네스 카탈로그 ↔ 설치 · 로그인 표 ─────────────────────────────────────


def test_installer_rows_match_the_harness_catalog():
    installers = {row["id"]: row for row in agent_installers.CATALOG}
    assert set(installers) <= CATALOG_IDS, f"설치 표에만 있는 id: {sorted(set(installers) - CATALOG_IDS)}"
    _assert_gaps("installer_rows", CATALOG_IDS - set(installers))
    for row in HARNESS_ROWS:
        if row["id"] in installers:
            expected = [row["detect"]] if row.get("detect") else []
            assert installers[row["id"]]["bins"][:1] == expected, (
                f"{row['id']}: 설치 표의 첫 실행 파일 {installers[row['id']]['bins']} 와 카탈로그 detect `{row.get('detect')}` 가 다르다")


def test_every_name_a_person_reads_leads_to_one_provider():
    """대화에서 "ChatGPT 연결해줘" 라고 하면 에이전트는 Providers 화면에서 읽은 이름으로 카드를 청한다(D880). 엔진과 화면은 설치 표의 `id` · `name` · `also` 를
    영문 소문자와 숫자만 남겨 견준다 - 한 이름이 두 CLI 를 가리키면 엉뚱한 것을 깐다."""
    names: dict[str, str] = {}
    for row in agent_installers.CATALOG:
        for name in (row["id"], row["name"], *row["also"]):
            key = re.sub(r"[^a-z0-9]", "", name.lower())
            assert key and names.setdefault(key, row["id"]) == row["id"], f"`{name}` 은 {names[key]} 와 {row['id']} 둘을 가리킨다"
        assert row["name"] not in row["also"] and len(set(row["also"])) == len(row["also"])
    for line in _subscriptions():
        if line["harness"]:
            assert names.get(re.sub(r"[^a-z0-9]", "", line["name"].lower())) == line["harness"], f"Providers 의 `{line['name']}` 을 설치 표가 모른다"


def test_command_tables_name_catalog_ids_and_their_binaries():
    bins = {row["id"]: set(row["bins"]) for row in agent_installers.CATALOG}
    tables = {
        "LOGIN_COMMANDS": {k: v[0][0] for k, v in agent_installers.LOGIN_COMMANDS.items()},
        "LOGOUT_COMMANDS": {k: v[0][0] for k, v in agent_installers.LOGOUT_COMMANDS.items()},
        "UPDATE_COMMANDS": {k: v[0].split()[0] for k, v in agent_installers.UPDATE_COMMANDS.items()},
        "DEVICE_LOGINS": {k: v[0].split()[0] for k, v in agent_installers.DEVICE_LOGINS.items()},
    }
    for name, table in tables.items():
        for vendor, program in table.items():
            assert vendor in bins, f"{name}[{vendor}] 는 설치 표의 id 가 아니다"
            assert program in bins[vendor], f"{name}[{vendor}] 가 부르는 `{program}` 은 그 행의 실행 파일 {sorted(bins[vendor])} 가 아니다"
    login = set(agent_installers.LOGIN_COMMANDS)
    assert set(agent_installers.LOGIN_FLOWS) == login, "로그인 카드의 흐름 표와 로그인 명령 표의 벤더가 다르다"
    assert set(agent_installers.LOGOUT_COMMANDS) <= login and set(agent_installers.DEVICE_LOGINS) <= login


def test_subscription_rows_match_the_login_tables():
    everything = _subscriptions()
    assert len({r["harness"] for r in everything if r["harness"]}) == len([r for r in everything if r["harness"]])
    # 로그인 대신 API 키로 도는 줄(D880)은 로그인 명령이 없다 - 그 줄은 키로 도는 ACP 하네스의 고정 표와 같아야 한다
    keyed = {r["harness"] for r in everything if r["method"] == "key"}
    assert keyed == {row.id for row in harness_acp.HARNESSES.values() if row.key}
    assert not keyed & set(agent_installers.LOGIN_COMMANDS)
    rows = [r for r in everything if r["method"] != "key"]
    harnesses = [r["harness"] for r in rows if r["harness"]]
    assert set(harnesses) == set(agent_installers.LOGIN_COMMANDS), (
        f"구독 줄과 로그인 명령 표가 다르다: 화면만 {sorted(set(harnesses) - set(agent_installers.LOGIN_COMMANDS))}, "
        f"서버만 {sorted(set(agent_installers.LOGIN_COMMANDS) - set(harnesses))}")
    # 서버의 흐름이 터미널 메뉴면 화면은 `cli`, 아니면 브라우저가 열리는 `browser` 다
    mismatched = set()
    for row in rows:
        if row["harness"]:
            flow = agent_installers.LOGIN_FLOWS[row["harness"]]
            if row["method"] != ("cli" if flow.get("menu") else "browser"):
                mismatched.add(row["harness"])
        else:
            assert row["method"] == "unsupported", f"하네스 없는 구독 줄 {row['id']} 는 `unsupported` 여야 한다"
    _assert_gaps("subscription_method", mismatched)


# ── 실행 파일 이름 열쇠의 계열 표 ─────────────────────────────────────────


def test_family_tables_resolve_to_catalog_rows():
    inventory = set(harness_inventory._FAMILIES)
    assert set(harness_instructions.HARNESSES) == inventory, "지시문 표와 인벤토리 수집기 표의 계열이 다르다"
    assert set(harness_settings.HARNESSES) <= inventory, "인벤토리 수집기 없는 설정 요약 계열이 있다"
    assert set(harness_probe.FAMILIES) <= inventory, "인벤토리 수집기 없는 프로브 계열이 있다"
    covered = _canonical_set(inventory)
    _assert_gaps("settings_summary", covered - _canonical_set(harness_settings.HARNESSES))
    _assert_gaps("probe_families", covered - _canonical_set(harness_probe.FAMILIES))
    _assert_gaps("login_without_inventory", set(agent_installers.LOGIN_COMMANDS) - covered)
    assert set(harness_capabilities.HARNESSES) <= CATALOG_IDS, "검증 행렬의 하네스는 카탈로그 id 로 적는다"


def test_cli_adapters_and_usage_providers_resolve_to_catalog_rows():
    vendor_keys = set(cli_adapters._CLI_ADAPTERS) - {"external", "acp"}
    _canonical_set(vendor_keys)
    spellings = {*CATALOG_IDS, *(r["detect"] for r in HARNESS_ROWS if r.get("detect")), *SPELLINGS}
    for name in sorted(spellings):
        provider = availability.cli_provider_id({"command": name, "interface": "cli"}, {"runtime": "cli"})
        if provider is not None:
            assert provider == _canonical(name), f"`{name}` 명령의 사용량 프로바이더 `{provider}` 가 정본 id `{_canonical(name)}` 가 아니다"
            assert provider in usage._VENDOR_ORDER


# ── 계정 폴더 벤더 ───────────────────────────────────────────────────────


def test_account_vendor_tables_agree():
    vendors = set(account_store.ENV_NAMES)
    shown = set(account_store.ADVERTISED)
    assert _account_harnesses() == shown, "화면의 ACCOUNT_HARNESSES 와 서버가 계정 화면을 내거는 벤더(accounts.ADVERTISED)가 다르다"
    assert _account_env_names() == account_store.ENV_NAMES, "화면의 ACCOUNT_ENV_NAMES 와 서버의 accounts.store.ENV_NAMES 가 다르다"
    assert shown <= vendors
    _assert_gaps("account_screen", vendors - shown)
    assert account_identity._ENV == account_store.ENV_NAMES
    for vendor, env in account_store.ENV_NAMES.items():
        assert agent_login._PROFILE_ENV[vendor][0] == env, f"{vendor}: 로그인 터미널의 프로필 환경변수와 계정 저장의 것이 다르다"
    assert set(agent_login._PROFILE_ENV) == set(agent_login._DEFAULT_PROFILES)
    assert set(agent_login._PROFILE_ENV) <= set(agent_installers.LOGIN_COMMANDS)
    _assert_gaps("account_vendors", set(usage.ACCOUNT_VENDORS) ^ vendors)


# ── 채팅 엔진 드라이버 ───────────────────────────────────────────────────


def test_engine_driver_tables_partition_and_match_the_runtime():
    defaults = set(chat_engines.DEFAULT_DRIVERS)
    harness_drivers = set(chat_engines.HARNESS_DRIVERS.values())
    # 기본 드라이버마다 그 줄을 가르는 표가 정확히 하나다 - 계정이 있는 둘 · 하네스 카탈로그 행 · 엔진 전용
    groups = [set(chat_engines.SECOND_DRIVERS), harness_drivers, set(chat_engines.ENGINE_ONLY)]
    assert sum(len(g) for g in groups) == len(defaults) and set().union(*groups) == defaults, (
        "기본 드라이버를 SECOND_DRIVERS · HARNESS_DRIVERS · ENGINE_ONLY 가운데 정확히 한 표에 둔다")
    assert set(chat_engines.HARNESS_DRIVERS) <= CATALOG_IDS
    assert set(chat_engines.MANAGED_INSTALL_DRIVERS) <= defaults
    for driver in chat_engines.SECOND_DRIVERS:
        assert _canonical(driver) in account_store.ENV_NAMES, f"{driver}: 둘째 계정 드라이버가 계정 폴더 벤더로 풀리지 않는다"
    runtime = _runtime_driver_kinds()
    with_default = {kind for kind, has_default in runtime.items() if has_default}
    assert set(chat_engine.BASIC_NAMES) >= defaults | set(runtime), "엔진 드라이버의 화면 이름이 빠졌다"
    # 기본 표는 엔진에서 기본 instance 가 있는 드라이버와 같다(D711 U2) - 기본 instance 가 없는 드라이버(`acpRegistry`)는 엔진 목록의 `added` 로 들어온다
    _assert_gaps("engine_drivers_python_only", defaults - set(runtime))
    _assert_gaps("engine_drivers_runtime_only", with_default - defaults)
    assert not defaults & (set(runtime) - with_default), "기본 instance 가 없는 엔진 드라이버를 기본 표에 두었다"
    assert set(chat_engines.HARNESS_DRIVERS.values()) | set(chat_engines.ENGINE_ONLY) <= set(runtime), "엔진에 없는 드라이버로 잇는다"


# ── 모델 카탈로그 ───────────────────────────────────────────────────────


def test_model_catalog_harnesses_name_catalog_rows():
    cli = {hid: h for hid, h in MODEL_CATALOG["harnesses"].items() if h.get("command")}
    _assert_gaps("model_catalog_harness_ids", set(cli) - CATALOG_IDS)
    unresolved = {hid for hid, h in cli.items() if _canonical(h["command"]) is None}
    _assert_gaps("model_catalog_commands", unresolved)
    for hid, h in cli.items():
        if hid not in unresolved:
            assert _canonical(hid) == _canonical(h["command"]), f"모델 카탈로그 하네스 `{hid}` 와 그 명령 `{h['command']}` 이 다른 벤더로 풀린다"


# ── 예외 목록 자체 ───────────────────────────────────────────────────────


def test_every_spelling_is_still_used():
    used = (set(MODEL_CATALOG["harnesses"]) | set(cli_adapters._CLI_ADAPTERS) | set(chat_engines.DEFAULT_DRIVERS)
            | set(chat_engines.SECOND_DRIVERS))
    for spelling, canon in SPELLINGS.items():
        assert canon in CATALOG_IDS and spelling not in CATALOG_IDS
        assert spelling in used, f"`{spelling}` 을 쓰는 표가 없다 - SPELLINGS 에서 지운다"


def test_every_known_gap_has_a_reason():
    checks = set(re.findall(r"_assert_gaps\(\"([a-z_]+)\"", Path(__file__).read_text(encoding="utf-8")))
    assert set(KNOWN_GAPS) <= checks, f"어느 시험도 재지 않는 예외 묶음: {sorted(set(KNOWN_GAPS) - checks)}"
    for check, gaps in KNOWN_GAPS.items():
        for item, reason in gaps.items():
            assert isinstance(reason, str) and len(reason.strip()) >= 10, f"[{check}] {item}: 까닭이 비었다"
