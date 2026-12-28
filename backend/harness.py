# 상류 고지 — deepseek-harness (https://github.com/deepseek-ai/deepseek-harness, dsh CLI 인 npm 패키지 `@deepseek-ai/dsh` 는 apps/cli),
# MIT License, Copyright (c) 2026 DeepSeek. 라이선스 원문: https://github.com/deepseek-ai/deepseek-harness/blob/master/LICENSE
# dsh 기본 persona 문장(`_PERSONA_FALLBACK`)은 글자 그대로이고, 권한 프리셋 이름(`PERMISSIONS`) · 플러그인 행 id · 패키지 이름도 dsh 의 것이다.
# 옮긴 것 · 판 · 라이선스 전문은 THIRD_PARTY_LICENSES.md 의 deepseek-harness 절에 있고, 이 파일은 NOTICE 에도 적혀 있다.
"""dsh 프리셋 — dsh 패치 오버레이로 에이전트를 만든다 (D96, Agents › Add agent › Advanced · dsh preset).

**하네스를 직접 만들지 않는다.** 런타임은 `deepseek-harness`(`dsh`)이고 여기는 그 위에
얹는 관리층이다 — `docs/roadmap.md` 「무엇이 우리 것인가」가 "오케스트레이션 계층은 방어 대상이 아니다"라고
적어 둔 그 이유다(D96).

## dsh 를 어떻게 쓰나 (2026-08-25 실측, `dsh 0.1.1-rc.2`)

프로파일은 **Cordis 플러그인 패치 레이어의 순서 있는 스택**이고 `--patch <path>` 가 그 위에
오버레이를 하나 더 얹는다. 오버레이는 `id` 로 병합된다 — 실측으로 확인했다:

    dsh --profile headless --patch <a.yml> --dump-config

한 번 묻고 끝내는 실행은 이것이다:

    dsh --profile headless --patch <a.yml> "<질문>"

⇒ **에이전트 하나 = 패치 YAML 한 장.** 모델은 `agent-default-model`, 권한은
`sandbox-policy`, 도구는 `tool-*` 플러그인의 `disabled` 로 정해진다.

## 저장하면 네 곳이 생긴다

| 무엇 | 어디 | 왜 |
|---|---|---|
| 하네스(패치) | `registry/harness/<id>.yml` | dsh 가 읽는 것 |
| 폼의 값 | `registry/harness/<id>.studio.json` | Studio 가 다시 열어 고칠 때 읽는 것 (D769) |
| 실행 선언 | `registry/models.json` 한 행 | `ExternalCLIAdapter` 가 읽는 argv (D62) |
| 정체성 | `registry/roster/<id>.json` | Nabla 의 노드가 `agent_ref` 로 가리키는 것 (D94) |

나뉜 이유는 **읽는 주체가 다르기 때문**이다. 한 파일에 몰면 dsh 가 모르는 키를 보게
되거나, Nabla 어댑터가 YAML 을 파싱해야 한다. argv 는 한 곳(models.json), 정체성은 한
곳(roster), 하네스는 한 곳(yml) — 사이는 참조다.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, hostpath, roster, storage

HARNESS_DIRNAME = "harness"
DSH_COMMAND = "dsh"
DSH_PROFILE = "headless"

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

# 권한 프리셋 — dsh 의 `permission-presets` 플러그인이 정의한 셋 그대로다(실측).
PERMISSIONS = ("read-only", "workspace-write", "danger-full-access")

# ⚠️ **도구 토글 표를 여기 두지 않는다.** 한때 여섯 개를 손으로 적어 뒀는데, dsh 가
# 프로파일에 싣는 것은 81개(2026-08-25 실측)이고 판올림마다 바뀐다. 목록을 베끼면 갈라지고,
# 그 갈라짐은 "빌더에 있는데 실제로는 없는 플러그인"으로 나타난다. `plugin_stack()` 이
# dsh 에게 직접 물어본다.

# ── Knowledge → dsh (2026-08-25 실측, D103) ──────────────────────────
# 지식(soul·skills·rubric)은 **dsh 플러그인을 지나서** 들어간다. Nabla 처럼 노드 필드로
# 얹는 것이 아니다 — Del 의 에이전트는 dsh 가 돌리므로 Nabla 의 `prompt_composer` 를
# 안 지난다. 그래서 얹을 자리를 dsh 안에서 찾아야 했고, 실측한 자리는 하나다.
#
#     - id: system-prompt
#       config:
#         persona: >-
#           You are a coding agent powered by the {{model}} model. Your working
#           directory is {{cwd}}.
#
# ⚠️ **기본 persona 를 지우지 않고 뒤에 덧붙인다.** `{{model}}`·`{{cwd}}` 는 dsh 가
#    채우는 자리표시자다 — 통째로 갈아끼우면 에이전트가 자기 작업 폴더를 모르게 된다.
SYSTEM_PROMPT_PLUGIN = "system-prompt"

# dsh 기본 프로파일의 persona (2026-08-25 `--dump-config` 실측). 여기 베껴 두는 이유는
# 덧붙이려면 원문이 있어야 하기 때문이고, dsh 가 이걸 바꾸면 갈라진다 — 그래서
# `base_persona()` 가 **실행 중인 dsh 에게 먼저 물어보고** 못 읽을 때만 이 값으로 떨어진다.
_PERSONA_FALLBACK = ("You are a coding agent powered by the {{model}} model. "
                     "Your working directory is {{cwd}}.")

# 지식 파일 한 편의 상한. `prompt_composer.REGISTRY_FILE_CAP` 과 같은 값을 쓴다 —
# 같은 파일이 Nabla 노드에도 붙을 수 있어 두 경로에서 잘리는 길이가 다르면 안 된다.
KNOWLEDGE_FILE_CAP = 8000
INSTRUCTIONS_MAX = 8000  # 사람이 폼에 직접 적는 지시(D769) - 다른 하네스의 폼과 같은 상한
MAX_SKILLS = 3          # Nabla 노드의 상한과 같게 — 두 면이 다르면 옮겨 붙일 때 놀란다

# ── MCP → dsh (2026-08-26 실측, D103 정정) ──────────────────────────
# ⚠️ **처음에 "dsh 에는 MCP 가 없다"고 적었고 그것은 틀렸다.** 근거였던 실측
# ("headless·web·tui 컴포즈 결과에 `mcp` 0건")은 맞지만, 그것은 *컴포즈된 트리에 행이 없다*는
# 뜻이지 *패키지가 없다*가 아니었다. `@deepseek-ai/dsh-mcp-client` 는 dsh 의 **직접 의존성**
# 이고 이미 깔려 있다(`~/.dsh/profiles/node_modules/`). 없는 것은 그 패키지가 아니라 그것을
# 싣는 **행**이었고, 행은 패치의 `insert:` 로 넣는다. 2026-08-26 실측:
#
#     - insert:
#         - id: mcp-<서버id>
#           name: '@deepseek-ai/dsh-mcp-client'
#           config: {transport: stdio, serverName: …, command: …, args: […]}
#     → headless 81행 → 82행, config 그대로 실림
#
# 교훈은 방법론 쪽이다: **"컴포즈 결과에 없다"에서 "쓸 수 없다"로 건너뛰지 마라.**
MCP_PLUGIN_PACKAGE = "@deepseek-ai/dsh-mcp-client"

# Nabla 의 transport 이름 → dsh 의 이름. 두 어휘가 다르다 — Nabla 는 `http`,
# dsh 는 `streamable-http` 다. 여기서 번역하지 않으면 dsh 가 조용히 안 붙는다.
_MCP_TRANSPORT = {"stdio": "stdio", "http": "streamable-http"}

# 모델 후보 — 화면의 편의용이고 자유 입력이 정본이다. **목록은 모델 카탈로그가 정한다**(`registry/model-catalog.json`): dsh 가 아는
# 공급자 이름(`harness_providers.dsh`)을 가진 API 끝점의 현행 모델이다. 끝난 모델 · 더 새 빌드가 있는 옛 이름 · 별칭은 후보에서 빠진다.
# ⚠️ provider 문자열은 `deepseek-official` 만 실측으로 확인했다(dsh 기본 프로파일 값). 나머지는 dsh 문서 기준 후보이고
#    **실제 해석 여부는 프로브로 확인해야 한다.** 키 변수 이름(`api_key_env`)은 그 끝점이 선언한 이름이다.
def model_presets() -> list[dict[str, Any]]:
    """dsh 빌더의 모델 후보 `[{provider, model, label, api_key_env}]` — 카탈로그 순서."""
    from backend import model_catalog

    cat = model_catalog.load()
    out: list[dict[str, Any]] = []
    for eid, endpoint in cat.endpoints.items():
        provider = (endpoint.get("harness_providers") or {}).get("dsh")
        if not provider:
            continue
        for combo in cat.combos:
            if combo.get("endpoint") == eid and combo.get("status", "active") == "active" and not combo.get("superseded_by"):
                out.append({"provider": provider, "model": combo["model"], "label": combo.get("label") or combo["model"],
                            "api_key_env": endpoint.get("api_key_env")})
    return out


def provider_keys() -> dict[str, str]:
    """dsh 빌더가 provider 문자열에서 키 변수 이름을 **제안**하는 표 - 카탈로그의 내장 끝점이 선언한 변수이고(벤더 이름과 dsh 공급자 별칭이 열쇠), 자유 입력이 정본이다."""
    from backend import model_catalog

    out: dict[str, str] = {}
    for endpoint in model_catalog.load(use_user=False).endpoints.values():
        env = endpoint.get("api_key_env")
        if not env:
            continue
        for key in (endpoint.get("vendor"), (endpoint.get("harness_providers") or {}).get("dsh")):
            if isinstance(key, str) and key:
                out.setdefault(key, env)
    return out


# ── dsh 실제 스택 읽기 ────────────────────────────────────────────────
# 프로파일이 싣는 플러그인을 dsh 에게 직접 물어본다. 목록을 여기 베껴 두면 dsh 가 판올림할
# 때마다 갈라진다 — 그리고 그 갈라짐은 "빌더에 있는데 실제로는 없는 플러그인"으로 나타난다.

_STACK_CACHE: dict[str, Any] = {}
_STACK_TTL = 300.0          # 초. dsh 호출이 2~4초라 매 요청마다 부를 수 없다.

# 플러그인을 사람이 읽는 묶음으로. 판정은 **패키지 이름 접두**이고, 못 맞추면 'other' 다 —
# 여기서 못 맞추는 것이 생겨도 목록에서 사라지지 않는다(사라지면 그게 더 나쁘다).
_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("model", ("dsh-llm", "dsh-agent-default-model")),
    ("tools", ("dsh-tool-", "dsh-tools", "dsh-web")),
    ("sandbox", ("dsh-sandbox", "dsh-fs-sandbox", "dsh-permission", "dsh-user-approval",
                 "dsh-bash-sandbox", "dsh-pwsh-sandbox", "dsh-shell-env", "dsh-subprocess",
                 "dsh-fs-observation-policy")),
    ("skills", ("dsh-skill", "dsh-command")),
    ("agent", ("dsh-agent", "dsh-goal", "dsh-plan-mode", "dsh-user-questions", "dsh-jobs",
               "dsh-subagent", "dsh-system-prompt")),
    ("session", ("dsh-session",)),
    ("context", ("dsh-compaction", "dsh-token-meter", "dsh-spill", "dsh-repeat-tool-reminder")),
    ("storage", ("dsh-attachment", "dsh-credentials", "dsh-settings", "dsh-typert",
                 "dsh-api-gateway")),
    ("telemetry", ("dsh-session-telemetry", "dsh-telemetry")),
    ("runtime", ("cordis-plugin-", "dsh-headless", "dsh-workflow-", "dsh-code-runtime")),
)

# 화면에 보이는 순서와 한 줄 설명 — 묶음 이름만 있으면 무엇을 끄는 건지 안 보인다.
GROUP_ORDER: tuple[tuple[str, str], ...] = (
    ("model", "which model answers"),
    ("agent", "the loop itself — planning, subagents, system prompt"),
    ("tools", "what the model can call"),
    ("sandbox", "what those tools may touch"),
    ("skills", "skill folders and slash commands"),
    ("session", "transcript, titles, persistence"),
    ("context", "compaction, token accounting, spill"),
    ("storage", "credentials, settings, attachments"),
    ("telemetry", "usage reporting"),
    ("runtime", "the kernel itself — changing these breaks the harness"),
    ("other", "unclassified"),
)


def _group_of(pkg: str) -> str:
    # `@scope/` 만 벗긴다. 마지막 조각만 쓰면 `@x/dsh-tool-subagent-control/list-agents` 가
    # `list-agents` 가 되어 tool 로 안 잡힌다(2026-08-25 실측: 그런 게 둘 있다).
    bare = pkg.split("/", 1)[1] if pkg.startswith("@") and "/" in pkg else pkg
    best, best_len = "other", 0
    for name, prefixes in _GROUPS:
        for pre in prefixes:
            if bare.startswith(pre) and len(pre) > best_len:
                best, best_len = name, len(pre)
    return best


def dsh_path() -> Optional[str]:
    """PATH 에서 찾은 dsh. 없으면 None — 빌더가 '설치하라'고 말할 수 있어야 한다."""
    return shutil.which(hostpath.resolve_exe(DSH_COMMAND)) or shutil.which(DSH_COMMAND)


def _parse_stack(text: str) -> list[dict[str, Any]]:
    """`--dump-*-config` 출력 → 플러그인 목록.

    YAML 파서를 안 쓴다. 출력에 `!!js <자바스크립트 식>` 태그가 섞여 있어 일반 파서가
    걸리고(2026-08-25 실측: `disabled: !!js process.platform === 'win32'` 여섯 곳),
    여기서 필요한 것은 id·패키지·config 유무·기본 disabled 넷뿐이다.
    """
    out: list[dict[str, Any]] = []
    cur: Optional[dict[str, Any]] = None
    persona: Optional[list[str]] = None      # 접힌 블록을 모으는 중이면 그 줄들
    for line in text.splitlines():
        # 블록 스칼라 수집 중 — 더 깊게 들여쓴 줄은 전부 본문이다.
        if persona is not None:
            if line.startswith("      ") or not line.strip():
                persona.append(line.strip())
                continue
            # 접힌 스칼라(`>-`)는 줄을 공백으로 잇는다 — dsh 가 그렇게 낸다.
            cur["persona"] = " ".join(x for x in persona if x)  # type: ignore[index]
            persona = None
        if line.startswith("- id: "):
            cur = {"id": line[6:].strip(), "name": "", "has_config": False,
                   "disabled": False, "conditional": False}
            out.append(cur)
        elif cur is None or not line.startswith("  "):
            continue
        elif line.startswith("  name:"):
            cur["name"] = line.split(":", 1)[1].strip().strip("'\"")
        elif line.startswith("  config:"):
            cur["has_config"] = True
        elif line.strip().startswith("persona:"):
            # dsh 기본 persona — `base_persona()` 가 덧붙일 원문으로 쓴다(D103).
            v = line.split(":", 1)[1].strip()
            if v in (">-", "|-", ">", "|"):
                persona = []
            elif v:
                cur["persona"] = v.strip("'\"")
        elif line.startswith("  disabled:"):
            v = line.split(":", 1)[1].strip()
            if v.startswith("!!js"):
                # 호스트에 따라 갈리는 값 — 참/거짓을 여기서 흉내 내지 않는다.
                cur["conditional"] = True
            else:
                cur["disabled"] = v == "true"
    if persona is not None and cur is not None:
        cur["persona"] = " ".join(x for x in persona if x)
    for pl in out:
        pl["group"] = _group_of(pl["name"] or pl["id"])
    return out


def plugin_stack(profile: str = DSH_PROFILE, *, refresh: bool = False) -> dict[str, Any]:
    """이 프로파일이 싣는 플러그인 전량.

    dsh 가 없으면 `{"available": False, "plugins": []}` — 예외를 내지 않는다. 빌더가
    "dsh 를 깔아라"라고 말할 수 있어야 하고, 그 화면이 500 으로 죽으면 안 된다.
    """
    import subprocess
    import time

    key = profile
    hit = _STACK_CACHE.get(key)
    if hit and not refresh and (time.time() - hit["at"]) < _STACK_TTL:
        return hit["val"]

    exe = dsh_path()
    if exe is None:
        val = {"available": False, "profile": profile, "plugins": [],
               "reason": "dsh is not on PATH — npm i -g @deepseek-ai/dsh"}   # 표기는 카탈로그 dsh 행 `install` 과 같게(정본은 그쪽, S12)
        _STACK_CACHE[key] = {"at": time.time(), "val": val}
        return val
    from backend.executor.adapters.cli_common import clean_env, run_sync

    try:
        # 환경은 어댑터와 같은 clean_env — Nabla 의 `.env` 키·DB URL 을 dsh 에 넘기지 않는다(D117).
        # 실행은 run_sync 한 벌(UTF-8·shim 펴기·타임아웃이면 트리째 종료).
        r = run_sync([exe, "--profile", profile, "--dump-default-config"], timeout=90, env=clean_env())
        plugins = _parse_stack(r.stdout) if r.returncode == 0 else []
        val = {"available": bool(plugins), "profile": profile, "plugins": plugins,
               "reason": "" if plugins else (r.stderr or "dsh returned no plugins").strip()[:400]}
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        from backend import dsh_presets

        val = {"available": False, "profile": profile, "plugins": [],
               "reason": dsh_presets.launch_problem(exc)}
    _STACK_CACHE[key] = {"at": time.time(), "val": val}
    return val


def harness_dir() -> Path:
    return storage.registry_dir() / HARNESS_DIRNAME


def patch_path(agent_id: str) -> Path:
    """`registry/harness/<id>.yml` — id 가 규칙(`_ID_RE`)에 맞고 해석된 경로가 하네스 폴더 안일 때만(D117).

    검증이 없던 때는 `GET·DELETE /api/registry/harness/{id}` 가 역슬래시와 `..` 로 레지스트리 밖 `.yml` 을 읽어 내고
    **출처 확인 없이** 지웠다(감사 S-2). 규칙 밖 id 는 ValueError — 호출부가 "없음" 으로 답한다.
    """
    from backend import safepath

    p = safepath.child(harness_dir(), agent_id, ".yml") if (
        isinstance(agent_id, str) and _ID_RE.fullmatch(agent_id)) else None
    if p is None:
        raise ValueError(f"invalid agent id: {agent_id!r}")
    return p


def settings_path(agent_id: str) -> Path:
    """`registry/harness/<id>.studio.json` — 규칙은 `patch_path` 와 같다."""
    return patch_path(agent_id).with_suffix(".studio.json")


def read_settings(agent_id: str) -> Optional[dict[str, Any]]:
    """마지막으로 저장한 폼의 값 `{instructions, settings, knowledge}`. 이 파일이 생기기 전에 만든 에이전트에는 없다(None)."""
    try:
        path = settings_path(agent_id)
        doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() and not path.is_symlink() else None
    except (OSError, ValueError):
        return None
    if not (isinstance(doc, dict) and isinstance(doc.get("settings"), dict)):
        return None
    return {"instructions": doc.get("instructions") or "", "settings": doc["settings"], "knowledge": doc.get("knowledge") or {}}


def _settings_doc(spec: dict[str, Any], key_name: str) -> dict[str, Any]:
    """폼의 값 — 키는 **이름만**(값은 `_save` 가 이미 뺐다)."""
    knowledge = spec.get("knowledge") or {}
    return {
        "schema": 1,
        "harness": "dsh",
        "id": spec["id"].strip(),
        "instructions": (spec.get("instructions") or "").strip(),
        "settings": {
            "preset": (spec.get("preset") or "").strip(),
            "provider": spec["provider"].strip(),
            "model": spec["model"].strip(),
            "permission": spec.get("permission") or "workspace-write",
            "plugins": {k: bool(v) for k, v in (spec.get("plugins") or {}).items()},
            "mcp": list(spec.get("mcp") or []),
            "api_key_env": key_name,
        },
        "knowledge": {"soul": knowledge.get("soul"), "skills": list(knowledge.get("skills") or []), "rubric": knowledge.get("rubric")},
    }


def catalog(*, refresh: bool = False) -> dict[str, Any]:
    """빌더 화면이 그릴 것 전부 — 플러그인 스택은 dsh 에게 직접 물어본다."""
    stack = plugin_stack(refresh=refresh)
    return {
        "permissions": list(PERMISSIONS),
        "model_presets": model_presets(),
        "provider_keys": provider_keys(),
        "profile": DSH_PROFILE,
        "command": DSH_COMMAND,
        "groups": [{"key": k, "hint": h} for k, h in GROUP_ORDER],
        "available": stack["available"],
        "reason": stack.get("reason", ""),
        "plugins": stack["plugins"],
        # 지식 — Knowledge 탭이 편집하는 그 폴더다(D102·D103). 빌더가 고르면
        # `system-prompt.persona` 에 구워져 dsh 로 들어간다.
        "knowledge": knowledge_catalog(),
        "max_skills": MAX_SKILLS,
        # MCP — 프로파일에는 행이 없지만 패키지는 깔려 있고 `insert:` 로 꽂힌다(D103 정정).
        # 목록은 Tools 탭이 관리하는 `registry/mcp.json` 그대로다 — 여기서는 고르기만 한다.
        # MCP 처리 코드가 없는 설치(공개판, D663)에는 고를 서버가 없다 - 빌더는 그 칸을 내지 않는다(저장 검증도 고른 서버를 거절한다)
        "mcp": {"supported": _mcp_present(), "servers": mcp_catalog(),
                "plugin": MCP_PLUGIN_PACKAGE},
        # 시작점 — dsh 가 출하하는 **에이전트 프리셋**이다. 빌더의 "무엇에서 시작할까".
        # ⚠️ 이 `presets` 는 위 `model_presets` 와도, `profile`(=headless)과도 다른 물건이다.
        #    dsh 어휘에서 profile 은 플러그인 번들 스택이고 preset 은 에이전트 합성이다.
        "presets": _preset_choices(),
    }


def _preset_choices() -> list[dict[str, Any]]:
    """빌더가 고를 수 있는 dsh 프리셋. dsh 가 없으면 빈 목록 — 예외를 내지 않는다.

    ⚠️ **부팅이 깨지는 것으로 실측된 것도 목록에는 남긴다.** 숨기면 화면에서 그 자리가 왜
    없는지 설명할 수 없다(dsh 자신도 깨진 프리셋을 사유와 함께 싣는다). 대신 `headless`
    상태를 같이 실어 화면이 잠글 수 있게 한다.
    """
    try:
        from backend import dsh_presets

        return [{k: p[k] for k in ("id", "name", "description", "trust",
                                   "skills", "headless") if k in p}
                | ({"broken": p["broken"]} if p.get("broken") else {})
                for p in dsh_presets.list_presets()]
    except (OSError, ImportError):
        return []


def validate_spec(spec: dict[str, Any]) -> list[str]:
    """빌더 폼 입력 검증 — 오류 문자열 목록(빈 리스트 = 통과)."""
    errs: list[str] = []
    aid = (spec.get("id") or "").strip()
    if not aid:
        errs.append("id is empty")
    elif not _ID_RE.fullmatch(aid):
        errs.append(f"id '{aid}': lowercase letters, digits, - _ only; must start with a letter")
    if not (spec.get("name") or "").strip():
        errs.append("name is empty")
    if not (spec.get("provider") or "").strip():
        errs.append("provider is empty")
    if not (spec.get("model") or "").strip():
        errs.append("model is empty")
    perm = spec.get("permission") or "workspace-write"
    if perm not in PERMISSIONS:
        errs.append("permission must be one of " + "|".join(PERMISSIONS))

    # 프리셋 — dsh 가 출하하는 것이거나 사용자가 dsh 에서 만든 것이어야 한다.
    # ⚠️ **부팅이 깨지는 것으로 실측된 프리셋은 여기서 막는다.** 저장은 되고 실행만 안 되면
    #    사용자는 무엇이 잘못됐는지 알 길이 없다 — 고를 때 말해 주는 것이 유일한 기회다.
    pre = (spec.get("preset") or "").strip()
    if pre:
        from backend import dsh_presets

        found = {p["id"]: p for p in dsh_presets.list_presets()}
        row = found.get(pre)
        if row is None:
            errs.append(f"preset '{pre}' is not one dsh supplies "
                        f"({', '.join(sorted(found)) or 'none found'})")
        elif row.get("broken"):
            errs.append(f"preset '{pre}' is broken: {row['broken']}")
        elif row["headless"].get("status") == "fails":
            errs.append(f"preset '{pre}' does not boot on the {DSH_PROFILE} profile: "
                        f"{row['headless'].get('reason', 'measured to fail')}")

    # 직접 적은 지시 — 패치도 git 추적 대상이라 비밀로 보이는 글은 다른 하네스의 폼처럼 받지 않는다.
    direct = spec.get("instructions") or ""
    if not isinstance(direct, str):
        errs.append("instructions must be text")
    else:
        from backend.studio_harness_builders import _check_safe_text

        problem = _check_safe_text("Instructions", direct, max_len=INSTRUCTIONS_MAX)
        if problem:
            errs.append(problem)

    # 지식 — 모양만 본다. 파일 실재는 굽는 시점에 `_read_knowledge` 가 없으면 건너뛴다
    # (D108: Knowledge 편집 화면이 없어져 이름 검증을 등록 게이트에서 뺐다).
    k = spec.get("knowledge") or {}
    if not isinstance(k, dict):
        errs.append("knowledge must be an object")
    else:
        skills = k.get("skills") or []
        if not isinstance(skills, list):
            errs.append("knowledge.skills must be a list")
        elif len(skills) > MAX_SKILLS:
            errs.append(f"at most {MAX_SKILLS} skills")

    # MCP — 고른 서버가 카탈로그에 있어야 하고, 붙일 수 있는 모양이어야 한다.
    # 조용히 버리면 "골랐는데 도구가 없는" 에이전트가 된다(지식과 같은 규칙).
    mcp = spec.get("mcp") or []
    from backend import optional_modules

    if not isinstance(mcp, list):
        errs.append("mcp must be a list of server ids")
    elif mcp and not optional_modules.present("backend.mcp.registry"):
        errs.append("MCP servers are not available in this build of Nabla, so mcp must be empty")       # 공개판(D663)
    elif mcp:
        from backend.mcp import registry as mcp_registry

        for sid in mcp:
            try:
                s = mcp_registry.get_server(sid) if isinstance(sid, str) else None
            except KeyError:
                s = None            # 없는 id — 아래에서 오류 문장이 된다
            if s is None:
                errs.append(f"mcp server '{sid}' is not in registry/mcp.json")
                continue
            if s.get("enabled") is False:
                errs.append(f"mcp server '{sid}' is turned off in the Tools tab — "
                            f"turn it on there, or pick another server")
                continue
            kind = (s.get("transport") or "stdio").lower()
            if kind not in _MCP_TRANSPORT:
                errs.append(f"mcp server '{sid}': transport '{kind}' has no dsh equivalent")
            elif kind == "stdio" and not s.get("command"):
                errs.append(f"mcp server '{sid}': stdio server has no command")
            elif kind == "http" and not s.get("url"):
                errs.append(f"mcp server '{sid}': http server has no url")

    # API 키 — 폼이 **값까지** 실어 보낼 수 있다(D105). 여기서 보는 것은 모양뿐이고,
    # 어디에 쓸지는 `credentials.store_for(runtime)` 이 정한다. 값은 저장 경로에서
    # 곧바로 빠져나가 manifest 에 닿지 않는다 — `save()` 참조.
    key = spec.get("api_key")
    if key is not None:
        from backend import credentials

        if not isinstance(key, dict):
            errs.append("api_key must be an object like {name, value}")
        else:
            name = (key.get("name") or "").strip()
            if not name:
                errs.append("api_key.name is empty")
            elif not credentials.is_env_name(name):
                errs.append(f"api_key.name: {credentials.env_name_problem(name)}")
            val = key.get("value")
            if val is not None and credentials.has_line_break(str(val)):
                errs.append("api_key.value contains a line break")
    return errs


# ── 지식 읽기·합성 ────────────────────────────────────────────────────
def _knowledge_dir(kind: str) -> Path:
    return storage.registry_dir() / kind


def knowledge_catalog() -> dict[str, list[str]]:
    """빌더가 고를 수 있는 지식 파일 — Knowledge 탭이 편집하는 그 폴더 그대로다.

    Del 이 Knowledge 탭을 갖게 된 이유가 이것이다(D102): 여기 파일이 에이전트의 시스템
    프롬프트가 된다. 목록만 낸다 — 본문은 저장 시점에 읽는다.
    """
    out: dict[str, list[str]] = {}
    for kind in ("souls", "skills", "rubrics"):
        d = _knowledge_dir(kind)
        out[kind] = sorted(f.name for f in d.glob("*.md")) if d.is_dir() else []
    return out


def _read_knowledge(kind: str, name: str) -> Optional[str]:
    """`registry/<kind>/<name>` 본문. 경로 탈출은 여기서 막는다.

    ⚠️ 이름이 폼에서 오므로 `..` 이나 절대경로가 섞이면 레지스트리 밖을 읽는다.
    `Path(name).name` 으로 마지막 조각만 남기고, 그래도 폴더 안에 있는지 다시 본다.
    """
    if not name or not name.endswith(".md"):
        return None
    base = _knowledge_dir(kind).resolve()
    p = (base / Path(name).name).resolve()
    if base not in p.parents or not p.is_file():
        return None
    try:
        return p.read_text(encoding="utf-8")[:KNOWLEDGE_FILE_CAP].strip() or None
    except OSError:
        return None


def base_persona() -> str:
    """dsh 기본 프로파일의 persona — **실행 중인 dsh 에게 먼저 묻는다.**

    상수로 베껴 두면 dsh 판올림에 갈라지고, 그 갈라짐은 "에이전트가 작업 폴더를 모른다"로
    나타난다(자리표시자가 사라지므로). 못 읽을 때만 `_PERSONA_FALLBACK` 으로 떨어진다.
    """
    for pl in plugin_stack()["plugins"]:
        if pl["id"] != SYSTEM_PROMPT_PLUGIN:
            continue
        got = pl.get("persona")
        if isinstance(got, str) and got.strip():
            return got.strip()
        break
    return _PERSONA_FALLBACK


def preset_persona(spec: dict[str, Any]) -> Optional[str]:
    """고른 dsh 프리셋의 인격. 안 골랐거나 읽을 수 없으면 None.

    프리셋을 골랐다는 것은 **그 에이전트가 되겠다**는 뜻이므로 인격도 그쪽이 바탕이다.
    예컨대 `cordis`(创造模式)의 1,449자짜리 인격은 "너는 네가 도는 하네스를 읽고 고칠 수
    있다"를 담고 있어서, 그것 없이 `tool-cordis` 만 꽂으면 도구는 있는데 쓸 줄 모르는
    에이전트가 된다.
    """
    pid = (spec.get("preset") or "").strip()
    if not pid:
        return None
    from backend import dsh_presets

    try:
        return dsh_presets.translate(pid, set())["persona"]
    except (KeyError, OSError):
        return None


def compose_persona(spec: dict[str, Any]) -> Optional[str]:
    """직접 적은 지시와 지식 선택 → dsh `system-prompt.config.persona` 에 넣을 문자열.

    바탕은 **고른 프리셋의 인격**이고, 안 골랐으면 프로파일 기본값이다. 지시(D769)는 그 바로 뒤, 지식 앞에 선다.

    아무것도 없으면 None — 그러면 패치에 `system-prompt` 항목 자체를 안 적고
    프로파일 기본값이 그대로 산다(`build_patch` 의 "없는 id 는 손대지 않는다" 규약).

    채널 이름은 **Nabla 의 `prompt_composer` 와 같은 헤더를 쓴다.** 같은 md 파일이 두 경로로
    들어갈 수 있으므로, 모델이 보는 구획 이름이 다르면 같은 파일이 다른 물건처럼 읽힌다.
    """
    k = spec.get("knowledge") or {}
    direct = (spec.get("instructions") or "").strip()
    parts: list[str] = [direct] if direct else []

    soul = _read_knowledge("souls", k.get("soul") or "")
    if soul:
        parts.append(f"## 인격 (Soul)\n{soul}")
    for name in (k.get("skills") or [])[:MAX_SKILLS]:
        body = _read_knowledge("skills", name)
        if body:
            parts.append(f"## 스킬 — {name.removesuffix('.md')}\n{body}")
    rubric = _read_knowledge("rubrics", k.get("rubric") or "")
    if rubric:
        parts.append(f"## 판정 기준 (Rubric)\n{rubric}")

    base = preset_persona(spec)
    if not parts:
        # 프리셋을 골랐으면 지식이 없어도 적어야 한다 — 그 인격이 프로파일 기본값과 다르다.
        return base or None
    return (base or base_persona()) + "\n\n" + "\n\n".join(parts)


# ── MCP 서버 → insert 행 ──────────────────────────────────────────────
def _mcp_present() -> bool:
    """MCP 서버 등록부가 이 설치에 있는가 - 공개판(D663)에는 없다. import 하지 않고 찾기만 한다."""
    from backend import optional_modules

    return optional_modules.present("backend.mcp.registry")


def mcp_catalog() -> list[dict[str, Any]]:
    """빌더가 고를 수 있는 MCP 서버 — `registry/mcp.json` 그대로다.

    Tools 탭이 관리하는 그 목록이고, 여기서는 **고르기만** 한다. 등록·수정은 그쪽 몫이다. MCP 처리 코드가 없는 설치(공개판, D663)에서는 빈 목록이다.
    """
    if not _mcp_present():
        return []
    from backend.mcp import registry as mcp_registry

    out = []
    for s in mcp_registry.list_servers(include_state=False):
        out.append({"id": s.get("id"), "name": s.get("name") or s.get("id"),
                    "transport": s.get("transport") or "stdio",
                    "enabled": s.get("enabled") is not False,
                    "secret_env": list(s.get("secret_env") or [])})
    return out


def _mcp_rows(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """고른 서버 id → dsh `insert:` 에 들어갈 플러그인 행.

    ⚠️ **비밀값을 옮기지 않는다.** `secret_env` 는 **이름만** 있는 목록이고 값은 `.env` 에
    있다(`mcp/registry.py` 의 핵심 제약). 패치 파일은 `registry/harness/` 아래 git 추적
    대상이므로 값이 여기 들어가면 그날로 이력에 박힌다. 이름조차 안 싣는 이유는 dsh 가
    자기 환경에서 읽게 두는 편이 낫기 때문이다 — 우리가 중계하면 값이 지나갈 자리가 생긴다.
    """
    from backend import optional_modules

    if not optional_modules.present("backend.mcp.registry"):
        return []                           # MCP 처리 코드가 없는 설치(공개판, D663) - 꽂을 서버가 없다(저장 검증이 고른 서버를 이미 거절한다)
    from backend.mcp import registry as mcp_registry

    rows: list[dict[str, Any]] = []
    for sid in (spec.get("mcp") or []):
        # ⚠️ `get_server` 는 없는 id 에 **KeyError 를 낸다**(None 이 아니다). 안 잡으면
        #    패치 생성이 통째로 터진다 — 저장이 400 이 아니라 500 이 된다.
        try:
            s = mcp_registry.get_server(sid)
        except KeyError:
            continue
        if s is None:
            continue
        # ⚠️ **꺼 둔 서버는 안 꽂는다.** Tools 탭의 on/off 가 이 축을 안 지나면 토글이
        #    뜻을 잃고, 무엇보다 **닿지 않는 서버를 하네스에 굽는 것**이 된다.
        #    (2026-08-26: 등록된 `fusion` 이 정확히 그 상태였다 — enabled=False 이고 url 은 무응답.)
        if s.get("enabled") is False:
            continue
        kind = _MCP_TRANSPORT.get((s.get("transport") or "stdio").lower())
        if kind is None:
            continue
        cfg: dict[str, Any] = {"transport": kind, "serverName": sid}
        if kind == "stdio":
            if not s.get("command"):
                continue                  # 실행할 것이 없으면 행을 안 만든다
            cfg["command"] = s["command"]
            if s.get("args"):
                cfg["args"] = list(s["args"])
            if s.get("env"):
                cfg["env"] = dict(s["env"])   # 비밀 아닌 것만 — secret_env 는 위 주석 참조
        else:
            if not s.get("url"):
                continue
            cfg["url"] = s["url"]
            if s.get("headers"):
                cfg["headers"] = dict(s["headers"])
        rows.append({"id": f"mcp-{sid}", "name": MCP_PLUGIN_PACKAGE, "config": cfg})
    return rows


def _yaml_value(v: Any, indent: str) -> list[str]:
    """스칼라·리스트·맵을 YAML 로. MCP config 가 중첩이라 스칼라 한 줄로는 부족하다."""
    if isinstance(v, dict):
        out = []
        for k, x in v.items():
            if isinstance(x, (dict, list)):
                out.append(f"{indent}{k}:")
                out += _yaml_value(x, indent + "  ")
            else:
                out.append(f"{indent}{k}: {_yaml_scalar(x)}")
        return out
    if isinstance(v, list):
        return [f"{indent}- {_yaml_scalar(x)}" for x in v]
    return [f"{indent}{_yaml_scalar(v)}"]


def _yaml_block(key: str, body: str, indent: str) -> list[str]:
    """여러 줄 문자열을 YAML 리터럴 블록(`|-`)으로 — md 본문이 들어가는 자리.

    `_yaml_scalar` 로는 안 된다. md 는 `#`·`:`·`-` 로 시작하는 줄이 흔하고 줄바꿈이 뜻을
    갖는다. 리터럴 블록은 **들여쓰기만 지키면 안쪽을 전혀 해석하지 않으므로** 인용 규칙을
    되살릴 여지가 없다. 빈 줄은 들여쓰기를 안 붙인다(붙이면 trailing space 가 생긴다).
    """
    out = [f"{indent}{key}: |-"]
    for line in body.replace("\r\n", "\n").split("\n"):
        out.append(f"{indent}  {line}".rstrip() if not line.strip() else f"{indent}  {line}")
    return out


def _yaml_scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    s = str(v)
    # 따옴표가 필요한 경우만 감싼다 — 전부 감싸면 dsh 쪽 dump 와 눈으로 대조하기 나쁘다.
    if s == "" or re.search(r"[:#\[\]{}&*!|>'\"%@`,]", s) or s.strip() != s:
        return "'" + s.replace("'", "''") + "'"
    return s


def build_patch(spec: dict[str, Any]) -> str:
    """스펙 → dsh 패치 오버레이 YAML.

    PyYAML 을 쓰지 않는다 — 모양이 고정이라 의존성을 늘릴 이유가 없고, dsh 의 `!!js` 태그를
    실수로 흉내 내는 것도 막는다(여기서 만드는 것은 평범한 스칼라뿐이다).

    `spec["plugins"]` 는 **명시적 오버라이드만** 담는다(`{플러그인id: bool}`). 없는 id 는
    프로파일 기본값 그대로 둔다 — 전량을 적으면 dsh 판올림으로 기본값이 바뀌어도 옛 값이 굳는다.

    ⚠️ **켜는 쪽은 기본값이 확실히 `disabled: true` 일 때만 적는다.** dsh 가
    `tool-bash`/`tool-pwsh` 를 `!!js process.platform` 으로 갈라 두는데, 거기에
    `disabled: false` 를 얹으면 Windows 에서 bash 가 켜져 **도구가 조용히 안 돈다.**
    그런 항목은 파서가 `conditional` 로 표시하고 여기서는 손대지 않는다.
    """
    overrides = spec.get("plugins") or {}
    known = {pl["id"]: pl for pl in plugin_stack()["plugins"]}

    lines: list[str] = [
        f"# dsh preset agent: {spec.get('name') or spec.get('id')}",
        "# 자동 생성 — 손으로 고치지 마라. 빌더가 다시 저장하면 덮어쓴다.",
        f"# dsh --profile {DSH_PROFILE} --patch <이 파일> \"<질문>\"",
        "",
        "- id: agent-default-model",
        "  config:",
        f"    provider: {_yaml_scalar(spec['provider'].strip())}",
        f"    model: {_yaml_scalar(spec['model'].strip())}",
        "- id: sandbox-policy",
        "  config:",
        f"    mode: {_yaml_scalar(spec.get('permission') or 'workspace-write')}",
    ]

    # 지식 — 고른 것이 있을 때만 `system-prompt` 를 덮는다. 없으면 항목을 안 적어
    # 프로파일 기본 persona 가 그대로 산다(다른 오버라이드와 같은 규약).
    persona = compose_persona(spec)
    if persona:
        lines += ["- id: system-prompt", "  config:"]
        lines += _yaml_block("persona", persona, "    ")

    # MCP — 프로파일에 **없는 행을 새로 넣는다**(`insert:`). 오버라이드가 아니라 삽입인
    # 이유는 headless 가 mcp-client 를 아예 안 싣기 때문이다(패키지는 깔려 있다, 위 주석).
    rows = _mcp_rows(spec)
    if rows:
        lines.append("- insert:")
        for r in rows:
            lines.append(f"    - id: {_yaml_scalar(r['id'])}")
            lines.append(f"      name: {_yaml_scalar(r['name'])}")
            lines.append("      config:")
            lines += _yaml_value(r["config"], "        ")

    # 프리셋 — dsh 가 출하하는 에이전트 합성을 이 프로파일로 옮긴 것(backend/dsh_presets.py).
    #
    # ⚠️ **사용자 오버라이드보다 먼저 적는다.** dsh 는 패치를 순서대로 적용하고 뒤가 이기므로
    #    (`applyEntryPatches`), 프리셋이 뒤에 오면 사용자가 끈 플러그인이 되살아난다.
    #    "프리셋에서 시작해 내가 고친다"가 이 순서로만 성립한다.
    if (spec.get("preset") or "").strip():
        from backend import dsh_presets

        try:
            tr = dsh_presets.translate(spec["preset"].strip(), set(known))
        except (KeyError, OSError):
            tr = None                     # 없는 프리셋 — validate_spec 이 먼저 잡는다
        if tr:
            lines += dsh_presets.patch_lines(tr)

    for pid in sorted(overrides):
        want = bool(overrides[pid])
        pl = known.get(pid)
        if pl is None:
            continue                      # 이 프로파일에 없는 id — 조용히 버린다
        if want:
            # 기본이 조건부면 손대지 않는다(위 경고). 기본이 켜져 있으면 적을 것도 없다.
            if pl.get("conditional") or not pl.get("disabled"):
                continue
            lines += [f"- id: {pid}", "  disabled: false"]
        else:
            if pl.get("disabled") and not pl.get("conditional"):
                continue                  # 이미 꺼져 있다
            lines += [f"- id: {pid}", "  disabled: true"]
    return "\n".join(lines) + "\n"


def model_entry(spec: dict[str, Any]) -> dict[str, Any]:
    """`models.json` 한 행 — `ExternalCLIAdapter` 가 읽는 실행 선언 (D62).

    argv 는 **배열만** 쓴다. 문자열로 만들어 쪼개면 셸 인용 규칙이 되살아나 주입면이 된다.

    ⚠️ **이 경로에는 진행 표시가 없다**(2026-08-26 실측). `dsh --profile headless --help` 가
    *"Answer one task, print the final assistant message, and exit"* 라고 적고 스트리밍
    플래그가 없다 — 실제로 세 줄짜리 답이 전부 같은 순간(+3.01s)에 왔다. 어댑터가 줄 단위로
    흘려보내게 고쳐도 dsh 만은 여전히 마지막에 한꺼번에 온다.
    ⇒ **dsh 를 도는 중에 보려면 `--profile tui` 를 유사 터미널에 띄우는 길뿐이다.**
    그것이 PTY 층이 필요한 이유의 절반이고, 여기 headless argv 는 그대로 둔다 —
    노드 사이 데이터 흐름에는 정확한 최종 텍스트가 맞다.
    """
    aid = spec["id"].strip()
    return {
        "id": aid,
        "provider": "deepseek-harness",
        "interface": "cli",
        "adapter": "external",
        "command": DSH_COMMAND,
        "cli_model": spec["model"].strip(),
        "submodels": [spec["model"].strip()],
        "tier": "custom",
        "agentic": True,
        "supports_session": False,
        "pricing": None,
        "cli": {
            "args": ["--profile", DSH_PROFILE, "--patch",
                     hostpath.to_native(str(patch_path(aid))), "{prompt}"],
            "output": "text",
        },
        "source": storage.USER_SOURCE,
        "notes": (f"dsh 프리셋으로 만든 하네스. 패치: registry/{HARNESS_DIRNAME}/{aid}.yml · "
                  f"권한은 패치에 고정돼 있어 Nabla 의 permission 다이얼이 닿지 않는다."),
    }


def knowledge_note(spec: dict[str, Any]) -> str:
    """구운 지식을 사람이 읽는 한 줄로 — 로스터 카드가 이걸 보여준다.

    manifest 의 `harness.soul` 을 못 쓰기 때문에(그 필드는 Nabla 경로용이다) **무엇이
    들어갔는지가 어디에도 안 남을 뻔했다.** 조용히 무시하는 것과 무시한다고 적는 것은
    다르다는 D94 의 규칙이 여기에도 걸린다 — 다만 방향이 반대다: 여기서는 '적용됐는데
    안 보이는' 것을 막는다.
    """
    k = spec.get("knowledge") or {}
    bits = []
    if k.get("soul"):
        bits.append(f"soul {k['soul']}")
    sk = (k.get("skills") or [])[:MAX_SKILLS]
    if sk:
        bits.append("skills " + ", ".join(sk))
    if k.get("rubric"):
        bits.append(f"rubric {k['rubric']}")
    mcp = spec.get("mcp") or []
    if mcp:
        bits.append("mcp " + ", ".join(mcp))
    if not bits:
        return ""
    return "Baked into the dsh patch: " + " · ".join(bits)


def manifest(spec: dict[str, Any]) -> dict[str, Any]:
    """`registry/roster/<id>.json` — Nabla 의 노드가 `agent_ref` 로 가리키는 정체성 (D94)."""
    aid = spec["id"].strip()
    overrides = {k: bool(v) for k, v in (spec.get("plugins") or {}).items()}
    return {
        "id": aid,
        "name": spec["name"].strip(),
        "description": (spec.get("description") or "").strip()
                       or f"Built with the dsh preset ({spec['provider']}/{spec['model']}).",
        "runtime": "dsh",
        "engine": {
            "model_id": aid,          # models.json 의 같은 id 행이 argv 를 갖는다
            # ⚠️ 어휘가 겹친다. dsh 에서 **profile** 은 플러그인 번들 스택이고
            #    **preset** 은 에이전트 합성이다. 이 필드는 앞의 것이라 이름을 못 바꾼다
            #    (기존 manifest 가 이 키를 들고 있다) — 뒤의 것은 `agent_preset` 으로 적는다.
            "preset": DSH_PROFILE,
            "agent_preset": (spec.get("preset") or "").strip() or None,
            "plugins": overrides,     # 명시적 오버라이드만 — 나머지는 프로파일 기본값
        },
        # ⚠️ **`harness.soul` 을 채우지 않는다.** 그 필드는 Nabla 의 평탄화가 노드로
        #    옮겨 `prompt_composer` 가 읽는 자리인데(D95), dsh 에이전트는 그 경로를 안 지난다
        #    — 지식은 이미 패치의 `system-prompt.persona` 안에 **구워져** 있다. 여기 또 적으면
        #    Nabla 쪽에서 같은 soul 이 한 번 더 붙어 두 벌이 된다.
        #    대신 무엇을 구웠는지는 `notes` 가 사람에게 알린다 — 로스터 카드가 그걸 보여준다.
        "harness": {},
        "capabilities": {
            "agentic": True,
            "supports_session": False,
            "workspace": "none" if overrides.get("tool-fs") is False else "optional",
            # ⚠️ dsh 는 권한을 **패치에 고정**해서 돈다. Nabla 의 full|edits|plan 다이얼은
            #    `external` 어댑터를 못 지나므로 여기서는 unenforced 다 — 화면이 그렇게 적는다.
            "permission": "unenforced",
        },
        "auth": {},
        "provenance": {
            "source": "form",
            "imported_at": None,       # 저장하는 쪽이 채운다
            "origin": f"dsh {DSH_PROFILE} · {spec.get('permission') or 'workspace-write'}",
            "checksum": None,
            "made_as": roster.BASE,          # dsh 빌더는 등록 길 — 기반(D172 §5.5 · D195)
        },
        "notes": knowledge_note(spec),
        "source": roster.USER_SOURCE,
    }


def save(spec: dict[str, Any]) -> dict[str, Any]:
    from backend import repository_edit

    with repository_edit.transaction():
        return _save(spec)


def _save(spec: dict[str, Any]) -> dict[str, Any]:
    """패치 · 폼의 값 · 실행 선언 · 정체성을 함께 쓴다.

    ⚠️ 순서가 있다 — **패치 먼저**다. models.json 행이 가리키는 파일이 없으면 그 사이에
    실행이 걸렸을 때 dsh 가 못 읽는 경로로 돈다.

    ⚠️⚠️ **키 값은 여기가 마지막으로 보는 자리다**(D105). `spec["api_key"]` 로 들어온
    값을 `credentials` 에 넘긴 뒤 **spec 사본에서 통째로 뺀다** — 아래 `manifest()` 와
    `build_patch()` 는 그 사본만 본다. 이유는 둘 다 파일을 만드는데 **둘 다 git 추적
    대상**이기 때문이다(`registry/roster/*.json` · `registry/harness/*.yml`).
    한 번 커밋되면 파일을 지워도 이력에 박힌다. manifest 에는 **이름만** 남는다.
    """
    from datetime import datetime

    from backend import credentials

    errs = validate_spec(spec)
    if errs:
        raise ValueError("; ".join(errs))
    aid = spec["id"].strip()
    from backend import repository_edit

    # 다른 화면이 붙인 참조를 지우는 옛 빌더의 전체 쓰기도 기준 판 없이 통과시키지 않는다. 부수 쓰기보다 먼저 검사한다.
    previous = roster.get_agent(aid)
    repository_edit.check_version(manifest({k: v for k, v in spec.items() if k != "api_key"}),
                                  previous, spec.get("base_version"))

    # ── 키를 **가장 먼저** 떼어낸다 ───────────────────────────────────
    # 아래 전부가 이 사본만 본다. 원본 dict 를 계속 들고 다니면 언젠가 누군가
    # `manifest(spec)` 에 그대로 넘기고, 그날로 값이 git 추적 파일에 들어간다.
    key = spec.get("api_key") if isinstance(spec.get("api_key"), dict) else None
    spec = {k: v for k, v in spec.items() if k != "api_key"}

    key_name = (key.get("name") or "").strip() if key else ""
    key_value = str(key.get("value") or "").strip() if key else ""
    store = credentials.store_for("dsh")            # 이 빌더가 내는 것은 언제나 dsh 다
    if key_name and key_value:
        credentials.put(store, key_name, key_value)
    del key, key_value                              # 이름만 남기고 값은 여기서 끝난다

    atomic_io.write_text(patch_path(aid), build_patch(spec))   # 추적 파일 — LF 고정·원자 쓰기(감사 S-10)
    atomic_io.write_text(settings_path(aid), json.dumps(_settings_doc(spec, key_name), indent=2, ensure_ascii=False) + "\n")

    entry = model_entry(spec)
    errs = storage.validate_model_entry(entry)
    if errs:
        raise ValueError("model entry: " + "; ".join(errs))
    storage.save_model(entry)

    doc = manifest(spec)
    if previous:
        doc["harness"] = {**(previous.get("harness") or {}), **doc["harness"]}
        if "enabled" in previous:
            doc["enabled"] = previous["enabled"]
    doc["provenance"]["imported_at"] = datetime.now().isoformat(timespec="seconds")
    if key_name:
        # **이름만.** 로스터는 git 추적 대상이라 값이 들어가면 이력에 박힌다.
        doc.setdefault("auth", {})["api_key_env"] = key_name
    saved = roster.save_agent(doc, base_version=spec.get("base_version"))
    return {**saved, "base_version": repository_edit.version_of(saved)}


def delete(agent_id: str) -> dict[str, Any]:
    """저장한 것을 모두 같이 지운다 — 하나만 남으면 '있는데 안 도는' 항목이 된다. 로스터 편을 지울 수 없으면(`roster.AgentNotDeleted`) 아무것도 지우지 않고 그것을 낸다."""
    out: dict[str, Any] = {"id": agent_id, "removed": []}
    try:
        p, form = patch_path(agent_id), settings_path(agent_id)
    except ValueError:
        return out                      # 규칙 밖 id — 지울 것이 없다(모델·로스터도 같은 id 규칙이다)
    # 편을 지울 수 없는 때(읽을 수 없는 채팅 엔진 설정 파일)는 패치 · 모델도 지우지 않는다 - `roster.AgentNotDeleted` 가 그대로 올라간다(A/P3 재검)
    roster.check_deletable(agent_id)
    if p.is_file():
        atomic_io.unlink(p)         # 쓰기와 같은 재시도 — 끝내 쥐여 있으면 FileBusy(409), 500 이 아니다
        out["removed"].append("harness")
    if form.is_file():
        atomic_io.unlink(form)
    try:
        storage.delete_model(agent_id)
        out["removed"].append("model")
    except (KeyError, ValueError):
        pass
    try:
        roster.delete_agent(agent_id)
        out["removed"].append("roster")
    except roster.AgentNotDeleted:
        raise                           # 잰 뒤 그 사이의 실패 - 지운 것이 있어도 성공이라 답하지 않는다
    except (KeyError, ValueError):
        pass
    return out


def read_patch(agent_id: str) -> str | None:
    try:
        p = patch_path(agent_id)
    except ValueError:
        return None
    return p.read_text(encoding="utf-8") if p.is_file() else None
