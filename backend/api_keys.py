"""API 키 설정 — .env 읽기/쓰기(설정 화면 백엔드).

키를 `.env` 에 둔다는 관례는 그대로다(backend/env.py). 여기서 하는 일은 그 파일을
**UI 에서 안전하게 편집**하게 해 주는 것뿐이다. 터미널로 .env 를 직접 고치는 경로도 계속 유효하다.

원칙 셋:

1. **열쇠 구멍 목록의 출처는 registry/models.json 하나뿐이다.**
   `api.api_key_env` 가 선언된 엔트리만 슬롯이 된다(+ 벤치마크 미러용 AA_API_KEY).
   임의의 환경변수 이름을 받아 .env 에 심는 경로가 되면 안 되므로 **알려진 이름만 허용**한다.
   모델을 추가하면 슬롯도 자동으로 생긴다 — 여기 하드코딩할 것이 없다.
   카탈로그는 **원본 행**으로 읽는다(`_catalog_rows`) — 가용성 계산(CLI 판정 · 인증 프로브)을 지나지 않는다.

2. **값은 절대 밖으로 나가지 않는다.** 설정 여부(bool)와 마스킹된 꼬리 4자만 준다.
   로컬 단독 사용이라도, 화면에 뜬 키는 스크린샷·화면 공유로 새어 나간다.

3. **저장 즉시 반영된다.** .env 만 고치면 백엔드를 재시작해야 한다 —
   env.load_env 는 1회 로드 가드가 있고 이미 os.environ 에 있는 값을 덮어쓰지 않기 때문이다.
   그래서 os.environ 을 직접 갱신하고 가용성 판정 캐시를 비운다(로그인 프로브 캐시는 둔다 — `set_keys`).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from backend import model_catalog, storage
from backend.decision_providers import PROVIDERS
from backend.env import is_owned_name, mask_secret as _mask, parse_dotenv as _parse, read_dotenv

# registry 밖에서 쓰는 키 — 모델이 아니라 벤치마크 미러(aa_bench)용이라 카탈로그에 안 잡힌다.
# `aliases` 는 같은 키를 셸 · `.env` 에 적는 다른 이름이다(`aa_bench.KEY_NAMES`) — 칸의 이름이 아니라 설정 여부를 읽을 때만 본다(쓰기 · 지우기는
# 칸의 이름 하나다). `hide_tail` 은 마스킹 꼬리도 내지 않는 칸이다 — 이 키는 설정 여부만 보인다.
EXTRA_SLOTS = [
    {
        "env": "AA_API_KEY",
        "label": "Artificial Analysis",
        "purpose": "Model metrics for the Benchmarks tab, Del's model comparison and reference prices",
        "docs_url": "https://artificialanalysis.ai/",
        "aliases": ["ARTIFICIAL_ANALYSIS_API_KEY"],
        "hide_tail": True,
    },
]

# 발급 페이지 — 슬롯 카드의 'Get key ↗' 링크(SettingsModal.jsx). 없으면 링크를 안 띄운다.
DOCS_URL = {
    "ANTHROPIC_API_KEY": "https://console.anthropic.com/settings/keys",
    "OPENAI_API_KEY": "https://platform.openai.com/api-keys",
    "GEMINI_API_KEY": "https://aistudio.google.com/apikey",
    "XAI_API_KEY": "https://console.x.ai/",
    "DEEPSEEK_API_KEY": "https://platform.deepseek.com/api_keys",
    "SAKANA_API_KEY": "https://console.sakana.ai/",
    "OPENROUTER_API_KEY": "https://openrouter.ai/settings/keys",
}


def env_path() -> Path:
    return storage.root() / ".env"


def _read() -> dict[str, str]:
    return read_dotenv(env_path())



# provider → 표시명. 없으면 provider 값을 그대로 쓴다(새 벤더가 와도 슬롯은 뜬다)
PROVIDER_LABEL = {
    "anthropic": "Anthropic", "openai": "OpenAI", "google": "Google",
    "xai": "xAI", "deepseek": "DeepSeek", "moonshot": "Moonshot",
    "sakana": "Sakana AI", "ollama": "Ollama", "openrouter": "OpenRouter",
}


def _catalog_rows() -> list[dict[str, Any]]:
    """`registry/models.json` 의 원본 행 — `storage.list_models()`(가용성 계산)를 지나지 않는다(S19).

    슬롯이 읽는 세 칸(`id` · `provider` · `api.api_key_env`)은 그 계산이 바꾸지 않는다 — 발견 병합(`model_discovery.apply_discovery`)과
    강도 쪼개기(`single.split_submodel_efforts` · `apply_dynamic_workflow`)는 submodel · 강도 칸만 고치고, 행을 더하거나 빼지 않는다.
    그 계산은 CLI 판정과 인증 프로브(한 편에 최대 10초)를 띄워 새 설치의 키 저장이 10~30초 걸렸다(S17 QA 관측 — 저장 한 번에 두 번
    돌았고 둘째는 비워진 프로브 캐시로 돌았다).
    없는 파일은 빈 목록, 못 읽는 파일은 예외다(`list_models` 와 같다 — 슬롯은 `.env` 쓰기의 허용 목록이라 조용히 줄이지 않는다).
    모양이 어긋난 행(객체가 아니거나 id 가 없다)은 건너뛴다.
    """
    p = storage.registry_dir() / "models.json"
    if not p.exists():
        return []
    rows = storage._read_json(p)
    if not isinstance(rows, list):
        raise ValueError("registry/models.json format error (not a list)")
    # 등록된 끝점의 합성 행도 든다 — 그 키 변수 이름이 Settings 의 키 칸이 된다(값은 여기서 읽지 않는다)
    return [m for m in model_catalog.project_rows(rows) if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]]


def slots() -> list[dict[str, Any]]:
    """설정 화면이 그릴 열쇠 구멍 목록 — 카탈로그에서 파생(하드코딩 없음).

    한 키가 여러 엔트리를 여는 경우가 있어(같은 api_key_env) env 이름으로 묶는다.
    카탈로그는 원본 행으로 읽는다(`_catalog_rows`) — 저장 경로(`set_keys` → 라우트의 `list_keys`)가 CLI 를 판정하지 않게.
    """
    from backend import availability

    by_env: dict[str, dict[str, Any]] = {}
    for m in _catalog_rows():
        # 모델이 모두 은퇴한 행은 이 키로 쓸 수 있는 것에 세지 않는다. 키 칸은 남긴다 - 칸은 `.env` 쓰기의 허용 목록이다
        opens = [] if availability.row_ended(m) else [m["id"]]
        env = ((m.get("api") or {}).get("api_key_env") or "").strip()
        if not env or is_owned_name(env):   # 알림 채널의 이름(D182)은 키 슬롯이 아니다 — 그 화면만 쓴다
            continue  # CLI 구독 엔트리, 또는 키가 필요 없는 로컬 서버(Ollama)
        slot = by_env.get(env)
        if slot is None:
            prov = m.get("provider") or m["id"]
            by_env[env] = {
                "env": env,
                "label": PROVIDER_LABEL.get(prov, prov),
                "purpose": None,
                "docs_url": DOCS_URL.get(env),
                "models": opens,
                # 화면이 로고 · 한 줄 설명을 고르는 열쇠(Settings › Connections) — 모르는 제공자도 그대로 싣는다
                "provider": m.get("provider") if isinstance(m.get("provider"), str) else None,
            }
        else:
            slot["models"].extend(opens)
    # 로스터 에이전트가 자기 키를 선언하는 경우(D94) — 가져온 openai_compat 에이전트는
    # models.json 을 안 거치므로 여기서 안 걷으면 입력칸이 안 생긴다. 내장 시드는
    # engine.model_id 로 models.json 을 재사용하므로 대개 위에서 이미 잡힌다.
    from backend import roster

    for a in roster.list_agents():
        env = ((a.get("auth") or {}).get("api_key_env")
               or (a.get("engine") or {}).get("api_key_env") or "").strip()
        if not env or is_owned_name(env):
            continue
        slot = by_env.get(env)
        if slot is None:
            by_env[env] = {
                "env": env,
                "label": PROVIDER_LABEL.get(env, a.get("name") or a.get("id")),
                "purpose": None,
                "docs_url": DOCS_URL.get(env),
                "models": [a["id"]],
                "provider": None,
            }
        elif a["id"] not in slot["models"]:
            slot["models"].append(a["id"])

    out = list(by_env.values())
    out.extend({**e, "models": []} for e in EXTRA_SLOTS if e["env"] not in by_env)
    from backend import optional_modules

    if not optional_modules.present("backend.mcp.registry"):
        # MCP 처리 코드가 없는 설치(공개판, D663) - MCP 서버도 Bundle 의 MCP 도 없으니 모델 키 칸만이고, 어느 칸도 MCP 가 받지 않는다
        for slot in out:
            slot["mcp"] = slot["mcp_only"] = False
        return out
    # MCP 서버가 요구하는 토큰(D63)도 같은 원리로 파생 — 서버를 등록하면 입력칸이 저절로 생긴다.
    # registry/mcp.json 에는 이름만 있고 값은 여기(.env)에만 산다.
    from backend.mcp import registry as mcp_registry

    seen = {s["env"] for s in out}
    out.extend({**e, "models": []} for e in mcp_registry.secret_env_slots()
               if e["env"] not in seen)
    from backend import repository_bundle_store

    # 정규형(`mcp_registry.canonical_secret_name`)인 것만 — 실행이 넘기지 않는 이름(소문자 별칭 등)은 칸도 표시도 만들지 않는다(#219 리뷰 d P1)
    bundle_names = {name for name in repository_bundle_store.secret_names() if mcp_registry.canonical_secret_name(name)}
    seen = {slot["env"] for slot in out}
    out.extend({"env": name, "label": name, "purpose": "Repository Bundle MCP", "docs_url": None, "models": []}
               for name in sorted(bundle_names) if name not in seen)
    # `mcp` — MCP 서버(등록표 · Bundle, 꺼진 것 포함)가 이 이름의 값을 받는가(모델 키와 이름이 겹쳐도 참). `mcp_only` — MCP 서버**만** 받는다: Nabla
    # 프로세스 안에서 쓰는 곳(모델 · 로스터 에이전트 · 벤치마크)이 없다. Settings › Connections 는 이 키를 키링의 `mcp` 칸에 두어 프로세스 환경에
    # 올리지 않고, MCP 서버를 띄울 때 그 자식 환경에만 싣는다(`provider_keys` · `mcp.registry.SecretHandoff`)
    handed = mcp_registry.secret_names() | set(bundle_names)
    in_process = {e["env"] for e in EXTRA_SLOTS}
    for slot in out:
        slot["mcp"] = slot["env"] in handed
        slot["mcp_only"] = slot["mcp"] and not slot.get("models") and slot["env"] not in in_process
    return out


def secure_slots() -> list[dict[str, Any]]:
    """옛 파일 쓰기의 허용 목록(`slots`)은 늘리지 않는다. 키링 화면과 저장만 Decision 칸을 더 본다."""
    by_name = {s["env"]: dict(s) for s in slots()}
    for provider, p in PROVIDERS.items():
        slot = by_name.setdefault(p.slot, {"env": p.slot, "label": p.name, "purpose": "Decision API", "docs_url": p.docs,
                                           "models": [], "hide_tail": True, "mcp": False})
        slot["mcp_only"] = False
        slot["decision"] = {"provider": provider, "model": p.model, "destination": p.name,
                            "max_usd_milli": p.cost(p.window)}
    return list(by_name.values())


def list_keys() -> list[dict[str, Any]]:
    """슬롯 + 설정 상태. **값은 절대 포함하지 않는다.**

    출처(source)를 함께 주는 이유: 셸에서 export 한 키는 여기서 지워도 안 없어진다
    (env.load_env 가 os.environ 을 우선하므로). 그걸 모르면 "지웠는데 왜 그대로냐"가 된다.

    출처는 넷이다 — `file`(`.env`) · `keyring`(Settings › Connections 가 OS 키링에 둔 것, `provider_keys` 의 두 앱 칸 어느 쪽이든) · `env`(셸) · None.
    키링의 키는 마스킹 꼬리도 내지 않는다(그 화면은 값의 어떤 조각도 보이지 않는다). `shadowed` 는 키링에 있는데 셸이 정한 값이 그것을 가린다는
    표시다 — `load_env` 는 먼저 있는 이름을 덮지 않고(셸 > `.env` > 키링) MCP 토큰도 같은 순서로 고른다(`mcp.registry`). `mcp_only` 는 `slots()` 의
    그 칸(MCP 서버만 받는 키 — 키링의 `mcp` 칸에 두고 프로세스 환경에 올리지 않는다)이다.
    """
    from backend import provider_keys

    file_keys = _read()
    api_stored = provider_keys.stored()
    secure = api_stored | provider_keys.stored(app=provider_keys.MCP_APP)
    out = []
    for s in secure_slots():
        name = s["env"]
        in_file = bool(file_keys.get(name))
        # 값과 출처는 한 짝으로 읽는다(`provider_keys.process_copy`, #293 리뷰) — 따로 읽으면 그 사이의 넣기 · 끊기가 키링 값을 셸 값으로 보이게 해 꼬리가 샌다
        live, supplied = provider_keys.process_copy(name)
        stored = name in secure
        # 키링이 올린 값이 이 프로세스에 남아 있으면 키링의 칸이 이미 없어도 출처는 키링이다 — 셸(`env`)로 그리면 화면이 끊기를 내주지 않는다
        source = "file" if in_file else ("keyring" if stored or (live and supplied) else ("env" if live else None))
        # 이 프로세스의 값이 키링에서 왔으면(올리기 · 넣기) 그 값은 꼬리도 내지 않는다 — 키링의 칸이 이미 지워졌어도 같다(끊기가 `.env` 를 다 못
        # 지운 사이). `.env` 의 줄이 남았으면 그 줄의 꼬리만
        tail = file_keys.get(name, "") if supplied else (live or file_keys.get(name, ""))
        configured = bool(live) or in_file or stored
        # 칸의 이름이 비었는데 같은 키의 다른 이름(`aliases`)이 셸 · `.env` 에 있으면 그 값이 쓰인다 — 설정됨으로 보이되 화면이 지울 수 있는 칸이 아니다
        # (`via_alias` — 화면은 끊기 대신 "Settings 밖에서 정했다" 고 말한다). 꼬리는 내지 않는다
        alias = None if configured else next((a for a in s.get("aliases") or ()
                                              if (file_keys.get(a) or "").strip() or (os.environ.get(a) or "").strip()), None)
        if alias is not None:
            configured, source = True, ("file" if file_keys.get(alias) else "env")
        out.append({
            **s,
            **({"decisionConfigured": name in api_stored} if s.get("decision") else {}),
            "configured": configured,
            "masked": _mask(tail) if tail and source != "keyring" and alias is None and not s.get("hide_tail") else None,
            "source": source,
            "shadowed": stored and bool(live) and not in_file and not supplied,
            "via_alias": alias is not None,
        })
    return out


def set_keys(updates: dict[str, Any]) -> list[str]:
    """{ENV: 값} 저장. 값이 빈 문자열/None 이면 그 키를 삭제한다. 변경된 ENV 이름 목록을 반환.

    .env 를 통째로 다시 쓰지 않고 **줄 단위로 수술**한다 — 주석과 우리가 모르는 다른 설정
    (NABLA_ALLOWED_ORIGINS 등)이 살아남아야 한다.
    """
    table = slots()
    allowed = {s["env"] for s in table}
    unknown = sorted(set(updates) - allowed)
    if unknown:
        raise ValueError(f"Unknown key name: {', '.join(unknown)}")
    # MCP 서버가 받는 이름의 값은 출력에서 가릴 수 있는 길이여야 한다 — Settings › Connections 와 넘길 때(`mcp.registry.ShortSecret`)와 같은 하한(#219 리뷰 e P2)
    handed = {s["env"] for s in table if s.get("mcp")}
    if handed:                              # MCP 가 받는 칸이 없으면(공개판에는 늘 없다, D663) 물을 것이 없다
        from backend.mcp import registry as mcp_registry

        if any(env in handed and raw not in (None, "") and len(str(raw).strip()) < mcp_registry.REDACT_MIN for env, raw in updates.items()):
            raise ValueError(mcp_registry.SHORT_TOKEN)

    # ⚠️ **줄 단위 수술을 여기서 하지 않는다.** dotenv 를 고치는 자리가 둘이 되면
    #    (여기 · `credentials.put`) 반드시 갈라지고, 실제로 갈라져 있었다: 이쪽은
    #    `newline` 을 안 줘서 Windows 에서 `.env` 를 통째로 CRLF 로 만들고 있었다.
    #    한 벌로 묶는다 — 이름 검증·개행 거부·권한 좁히기도 그쪽 한 곳에 있다.
    from backend import credentials

    p = env_path()
    changed = credentials.edit_dotenv(p, updates)

    # ⚠️ 파일이 안 바뀌어도 `os.environ` 은 정리해야 할 때가 있다 — 셸에서 export 된 키를
    #    지우는 경우다. 파일에 그 줄이 없으니 edit_dotenv 는 "변경 없음"이라 하지만,
    #    사용자가 본 화면에는 `source: "env"` 로 떠 있었다(list_keys 가 그렇게 낸다).
    from backend.env import mark_nabla

    env_changed: list[str] = []
    for env, raw in updates.items():
        val = "" if raw is None else str(raw).strip()
        if val:
            # 설정 화면이 올린 값은 Nabla 의 것 — CLI 자식 프로세스 환경에서 벗긴다(clean_env, D117).
            # MCP 토큰(`GITHUB_TOKEN` 류)은 `*_API_KEY` 규칙에 안 걸리므로 이 기록이 유일한 막이다.
            mark_nabla(env)
            if os.environ.get(env) != val:
                os.environ[env] = val
                env_changed.append(env)
        elif credentials.is_reserved(env):
            continue                  # 예약 이름은 파일에서만 지운다 — 서버 환경의 `PATH` 등을 빼지 않는다(D146)
        elif os.environ.pop(env, None) is not None:
            env_changed.append(env)

    touched = sorted(set(changed) | set(env_changed))
    if touched:
        # 키가 바뀌면 가용성 판정이 즉시 달라져야 한다(안 비우면 TTL 15초 동안 옛 결과). 판정 캐시만 잊는다(S19) — 인증 프로브
        # 캐시는 둔다: 프로브는 `clean_env` 로 돌아 여기서 올린 이름(`mark_nabla`)·`*_API_KEY` 를 못 보므로 키가 로그인 판정을
        # 바꾸지 않는다. 그것까지 비우면 Setup 띠의 로그인 수가 0 으로 떨어지고 카드들이 프로브(최대 10초)를 다시 띄운다.
        from backend import availability
        availability.forget_checks()
    return touched
