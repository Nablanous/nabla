"""자격증명 라우팅 — 등록 자리에서 받은 키를 **그 런타임이 실제로 읽는 파일**로 보낸다.

## 왜 라우팅이 필요한가

키 저장소가 둘로 갈려 있다. Nabla 가 부르는 API 모델은 레포의 `.env` 를 읽고
(`backend/env.py::load_env`), dsh 가 부르는 모델은 dsh 자신의 자격증명 계층을 읽는다.
등록 폼이 값을 받아도 **어느 파일에 넣어야 하는지는 런타임이 정한다** — 사람에게
"당신 에이전트는 어느 dotenv 를 읽나요"를 물을 수는 없다.

| runtime | 어디에 | 왜 |
|---|---|---|
| `dsh` | `$DSH_HOME/.env` (기본 `~/.dsh/.env`) | dsh 자격증명 계층의 맨 아래 층 |
| `openai_compat` · `anthropic` · `gemini_interactions` · `openai_responses` | `<repo>/.env` | `env.load_env` 가 올리고 API 어댑터가 쓴다 |
| `cli` | **아무 데도 안 쓴다** | 구독 CLI 는 자기 OAuth 를 쓴다(`cli_common.clean_env` 가 키를 벗긴다) |

## 세 가지 규칙

1. **값은 나가지 않는다.** 이 모듈의 어떤 함수도 키 값을 돌려주지 않는다 —
   설정 여부와 마스킹된 꼬리 4자뿐이다(`api_keys` 와 같은 규약).
2. **manifest 에는 이름만 적는다.** `registry/roster/*.json` 은 git 추적 대상이라,
   값이 한 번 들어가면 파일을 지워도 이력에 박힌다(`AGENTS.md` 「알려진 함정」).
3. **알려진 모양의 이름만 받는다.** 임의의 환경변수를 남의 dotenv 에 심는 경로가 되면 안 된다.

## ⚠️ dsh 저장소에는 `os.environ` 을 안 건드린다

레포 `.env` 쪽은 저장 즉시 `os.environ` 에 반영한다 — 안 그러면 백엔드를 재시작할
때까지 안 먹는다(`load_env` 에 1회 로드 가드가 있다). **dsh 쪽은 정반대다.**
dsh 의 자격증명 계층은
`프로세스 환경변수 > $DSH_HOME/.credentials.yaml > <cwd>/.env > $DSH_HOME/.env` 순인데,
환경변수로 공급하면 dsh Web UI 의 Models 페이지가 *"launching environment 가 read-only 로
공급한다"* 며 **이후 키 저장을 거부한다**. 그래서 파일에만 쓴다. 어차피
`cli_common.clean_env()` 가 서브프로세스 환경에서 `*_API_KEY` 를 벗기므로 환경변수로
넘겨 봐야 dsh 에 닿지도 않는다.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

from backend import hostpath, storage
from backend.roster import HTTP_RUNTIMES

STORE_NABLA = "nabla"
STORE_DSH = "dsh"
STORES = (STORE_NABLA, STORE_DSH)

# 런타임 → 저장소. 여기 없는 런타임은 키를 안 쓴다(구독 CLI). HTTP 런타임은 전부 Nabla 의 `.env` 다 — 낱말은 로스터의 것을
# 읽는다(S13 에서 `anthropic` 을 넣을 때는 이 표를 따로 고쳐야 했다).
_ROUTE = {**{name: STORE_NABLA for name in HTTP_RUNTIMES}, "dsh": STORE_DSH}

# 환경변수 이름의 모양. 대문자·숫자·밑줄만 받는다 — 이 좁음이 방어다:
# 값이 아니라 **이름**이 임의 문자열이면 남의 dotenv 에 아무 줄이나 심는 길이 열린다.
_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")

# 모양이 맞아도 받지 않는 이름(D146). 이 모듈은 이름을 `.env` 에 쓰고 곧바로 `os.environ` 에 올린다. 올린 이름은 자식 환경에서
# 벗겨지지만(`env.mark_nabla`) **서버 자신**은 그것을 읽는다 — 그래서 목록의 기준은 "시스템 · 런타임이 읽는 이름" 과 "서버가 스스로
# 읽는 이름" 이다. API 어댑터의 httpx 는 env 를 믿어(`trust_env`) 프록시 · CA 번들 · `SSLKEYLOGFILE` · `NETRC` 를 읽고, 사용량 조회는
# kimi 의 토큰 갱신 주소(`KIMI_CODE_OAUTH_HOST`)로 refresh_token 을 보내며, `PUBLIC` 은 노드 작업 폴더의 뿌리다(바꾸면 홈 트리 안으로
# 들어가 D20 이 깨진다). `mcp/registry` 의 `_ENV_DENY` 와 같은 방식이다.
_DENY = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PUBLIC", "TEMP", "TMP", "TMPDIR", "HOME", "SHELL", "IFS", "ENV",
    "BASH_ENV", "PWD", "USER", "USERNAME", "LOGNAME", "NODE_OPTIONS", "NODE_PATH", "HTTP_PROXY", "HTTPS_PROXY",
    "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE", "NETRC", "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE", "DSH_HOME", "KIMI_CODE_HOME", "KIMI_CODE_OAUTH_HOST", "KIMI_OAUTH_HOST",
})
_DENY_PREFIX = ("NABLA_", "ELECTRON_", "CLAUDE_CODE", "CODEX", "GIT_", "NPM_CONFIG_", "LD_", "DYLD_", "XDG_")
# 인터프리터가 읽는 이름 — `PYTHONPATH` 처럼 밑줄이 없거나 3.13 의 `PYTHON_COLORS` 처럼 `PYTHON_` 로 시작한다. 그냥 접두로 막으면
# `PYTHONANYWHERE_API_TOKEN` 같은 정상 키 이름까지 거절한다(S15 검토).
_PYTHON_RE = re.compile(r"PYTHON(?:[A-Z0-9]*|_[A-Z0-9_]*)")


class CredentialError(ValueError):
    """호출측이 400 으로 매핑한다."""


def _shape_problem(name: Optional[str]) -> Optional[str]:
    if not _NAME_RE.fullmatch(name or ""):
        return (f"'{name}' is not a usable environment variable name "
                "(A-Z, 0-9 and _ only, must start with a letter)")
    return None


def is_reserved(name: str) -> bool:
    return name in _DENY or name.startswith(_DENY_PREFIX) or bool(_PYTHON_RE.fullmatch(name))


def env_name_allowed(name: str) -> bool:
    """다른 정의(MCP 서버 정의 · Custom 앱 정의)가 자식 환경에 싣는 env 이름이 예약 이름도 소유 이름도 아닌가 - 슬롯 쓰기와 같은 두 검사다.

    MCP 등록(`backend.mcp.registry._env_name_allowed`, 공개판에 없다)과 공개 코드인 Custom 앱 정의(`app_connections._custom`)가 이 한 판정을 함께
    부른다. 전에는 Custom 앱 쪽이 registry 를 늦게 import 해, MCP 꾸러미가 없는 공개판에서 env 를 단 Custom 정의의 추가가 `ModuleNotFoundError` 였다."""
    from backend.env import is_owned_name

    return not is_reserved(name) and not is_owned_name(name)


_OWNED_PROBLEM = "'{}' is managed by {} and cannot be stored or named here"


def _owned_problem(name: str) -> str:
    """소유 이름(`env.OWNED_PREFIXES`)을 일반 자리에서 쓰려 할 때의 문장 — 그 이름을 다루는 화면을 말한다(알림 채널 D182 · 개인 에이전트 깨우기 D499)."""
    from backend.env import owner_of

    return _OWNED_PROBLEM.format(name, owner_of(name) or "a Nabla setting")


def env_name_problem(name: Optional[str]) -> Optional[str]:
    """그 이름을 키 이름으로 쓸 수 없는 까닭(표시 문자열), 쓸 수 있으면 None.

    한 기능이 소유한 이름(`env.OWNED_PREFIXES` — 알림 채널의 `NOTIFY_*` D182 · 깨우기의 `WAKE_*` D499)도 여기서 거절한다. 이 판정을 쓰는 자리(등록 폼 ·
    하네스 · 이 모듈의 일반 쓰기)가 그 이름을 받으면 사람 확인을 지나는 그 라우트 밖에서 목적지를 바꾸거나 값을 다른 끝점으로 보낸다."""
    from backend.env import is_owned_name

    problem = _shape_problem(name)
    if problem:
        return problem
    if is_reserved(name):
        return f"'{name}' is reserved for the system or for Nabla and cannot be stored as a key"
    if is_owned_name(name):
        return _owned_problem(name)
    return None


def is_env_name(name: Optional[str]) -> bool:
    """쓸 수 있는 환경변수 이름인가. 검증을 하는 자리가 여럿이라(빌더 폼 · 등록 폼 ·
    이 모듈의 writer) 판정을 **한 곳에서** 낸다 — 갈리면 한쪽만 통과하는 이름이 생긴다."""
    return env_name_problem(name) is None


def store_for(runtime: Optional[str]) -> Optional[str]:
    """이 런타임의 키가 사는 저장소. None = 키를 안 쓴다."""
    return _ROUTE.get((runtime or "").strip())


def store_path(store: str) -> Path:
    """그 저장소의 dotenv 경로.

    **화면이 이 문자열을 그대로 보여 준다.** 레포 안일 수도 사용자 홈일 수도 있어서,
    어디에 쓰는지 안 보이면 사용자가 자기 홈이 편집되는 것을 모른 채 저장하게 된다.
    """
    if store == STORE_NABLA:
        return storage.root() / ".env"
    if store == STORE_DSH:
        from backend import dsh_presets      # 지연 — 순환 import 회피

        # ⚠️ `DSH_HOME` 해석을 여기서 다시 쓰지 않는다. 두 벌이면 갈라지고, 갈라지면
        #    "저장은 됐는데 dsh 가 못 읽는" 상태가 된다.
        return dsh_presets.dsh_home() / ".env"
    raise CredentialError(f"unknown credential store: {store}")


def store_label(store: str) -> str:
    return {STORE_NABLA: "Nabla", STORE_DSH: "DeepSeek Harness"}.get(store, store)


from backend.env import mask_secret as mask, parse_dotenv as _parse, read_dotenv as _read  # noqa: E402



def has_line_break(value: str) -> bool:
    """값에 줄을 나누는 글자가 있는가 — CR · LF 만이 아니라 `str.splitlines` 가 줄로 보는 글자 전부다(U+2028 · U+2029 · U+0085 ·
    수직 탭 · 폼 피드 · 제어 문자 0x1C ~ 0x1E). `env.load_env` 는 그 글자에서도 줄을 나누므로 그런 값은 한 값 안에 다른 줄(예약
    이름 포함)을 숨겨 들인다."""
    return bool(value) and value.splitlines() != [value]


def _physical_lines(text: str) -> list[str]:
    """CR · LF · CRLF 에서만 나눈 줄. `splitlines` 와 달리 U+2028 류에서는 나누지 않는다(`scripts/windows/serve-backend.ps1` 이 읽는 줄과 같다)."""
    lines = re.split(r"\r\n|\r|\n", text)
    if lines and lines[-1] == "":
        lines.pop()                           # 마지막 개행 뒤의 빈 조각 — splitlines 와 같게
    return lines


def edit_dotenv(path: Path, updates: dict[str, Any], *, owned: bool = False) -> list[str]:
    """dotenv 를 **줄 단위로 수술**한다. 바뀐 이름 목록을 돌려준다.

    통째로 다시 쓰지 않는 이유는 우리가 모르는 줄이 살아남아야 하기 때문이다 —
    주석, `NABLA_ALLOWED_ORIGINS`, dsh 쪽이라면 사용자가 손으로 넣은 다른 키들.

    값이 빈 문자열이나 None 이면 그 줄을 **지운다.**

    ⚠️ `newline` 을 명시한다. Windows 에서 빼면 개행이 `os.linesep` 으로 번역돼 파일
    전체가 CRLF 가 된다(`AGENTS.md` 「알려진 함정」). `.env` 는 gitignore 대상이라 diff 가
    뒤집히지는 않지만, 남의 파서에 CRLF 를 먹이는 것은 우리가 고를 일이 아니다.

    `owned=True` 는 한 기능이 소유한 이름(`env.OWNED_PREFIXES`)만 쓰고 지우는 그 기능의 문이다(알림 채널 D182 · 개인 에이전트 깨우기 D499). 기본(`False`)은
    그 이름의 쓰기와 지우기를 둘 다 거절한다 — 지우기만 열어 두어도 사람 확인 밖에서 알림을 끊을 수 있다.
    """
    from backend.env import is_owned_name
    from backend.decision_providers import KEYRING_ONLY

    # 줄은 CR · LF 로만 나눈다 — `splitlines` 로 읽으면 아래 검사 전에 저장된 값 안의 U+2028 류가 이번 저장에서 독립된 줄로
    # 풀려, 그 값에 숨긴 예약 이름이 진짜 줄이 된다(#55 검토).
    lines = _physical_lines(path.read_text(encoding="utf-8")) if path.is_file() else []
    changed: list[str] = []

    for name, raw in updates.items():
        val = "" if raw is None else str(raw).strip()
        if val and name.upper() in KEYRING_ONLY:
            raise CredentialError("Save decision keys in the OS keyring through Settings")
        if owned:
            problem = _shape_problem(name) or (None if is_owned_name(name) and not is_reserved(name)
                                               else f"'{name}' is not a notification channel or wake secret name")
        elif is_owned_name(name):
            problem = _owned_problem(name)
        else:
            # 지우기는 모양만 본다 — 거부 목록이 생기기 전에 저장한 예약 이름 줄도 화면에서 지울 수 있게(쓰기만 막는다).
            problem = env_name_problem(name) if val else _shape_problem(name)
        if problem:
            raise CredentialError(problem)
        if has_line_break(val):
            # 붙여넣기 사고와 줄 숨기기를 여기서 막는다 — 개행이 섞이면 dotenv 가 통째로 깨지고, U+2028 류는 `env.load_env` 가
            # 다른 줄로 읽는다(값으로 예약 이름 검사를 넘던 길, #55 검토)
            raise CredentialError(f"{name}: the value contains a line break")

        hit = None
        for i, line in enumerate(lines):
            if line.split("=", 1)[0].strip() == name and not line.strip().startswith("#"):
                hit = i
                break
        if val:
            new = f"{name}={val}"
            if hit is None:
                lines.append(new)
            elif lines[hit] != new:
                lines[hit] = new
            else:
                continue                      # 같은 값 — 파일도 안 건드린다
        else:
            if hit is None:
                continue                      # 원래 없던 것을 지운 것 — 변경 아님
            lines.pop(hit)
        changed.append(name)

    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = "\n".join(lines).rstrip("\n") + "\n"
        path.write_text(body, encoding="utf-8", newline="\n")
        hostpath.harden_file(path)            # 비밀값 파일 — 소유자만
    return changed


def put(store: str, name: str, value: str, *, owned: bool = False) -> dict[str, Any]:
    """키 하나를 그 저장소에 넣는다. **값은 응답에 안 실린다.** `owned` 는 `edit_dotenv` 와 같다(알림 채널 · 깨우기만 켠다)."""
    if owned and store != STORE_NABLA:
        raise CredentialError("Notification channel and wake secrets live in Nabla's .env")
    path = store_path(store)
    # 일반 쓰기는 예전 그대로 인자 둘로 부른다 — 시험이 이 함수를 인자 둘짜리로 바꿔 끼운다
    changed = edit_dotenv(path, {name: value}, owned=True) if owned else edit_dotenv(path, {name: value})
    # 소유 이름은 파일이 그대로여도 서버 환경을 맞춘다 — 파일과 같은 값을 다시 넣는 것이 바깥에서 바뀐 환경 값을 고치는 길이다(D182)
    if store == STORE_NABLA and (changed or (owned and os.environ.get(name) != str(value).strip())):
        # 즉시 반영 — `.env` 만 고치면 `load_env` 의 1회 로드 가드 때문에 재시작 전까지 안 먹는다
        # Nabla 가 올린 이름으로 기록 — CLI 자식 프로세스 환경에서 벗긴다(clean_env, D117). 이름을 먼저 적고 값을 둔다, 한 잠금 안에서
        # (`env.set_private` — 자식 환경을 거르는 쪽이 반쯤 올린 값을 보지 않게, #295 리뷰)
        from backend.env import set_private

        set_private(name, str(value).strip())
        from backend import availability

        # 15초 판정만 잊는다 — 인증 프로브는 clean_env 위에서 돌아 이 키를 못 보므로 로그인 판정은 그대로다(S19, 키 저장 지연)
        availability.forget_checks()
    # dsh 저장소는 **일부러** os.environ 을 안 건드린다 — 모듈 머리말 참조.
    return {"store": store, "name": name, "path": str(path),
            "written": bool(changed), "masked": mask(str(value))}


def drop(store: str, name: str, *, owned: bool = False) -> dict[str, Any]:
    if owned and store != STORE_NABLA:
        raise CredentialError("Notification channel and wake secrets live in Nabla's .env")
    path = store_path(store)
    changed = edit_dotenv(path, {name: ""}, owned=True) if owned else edit_dotenv(path, {name: ""})
    # 예약 이름은 파일에서만 지운다 — 서버 환경에서 `PATH` 같은 이름을 빼면 그 뒤의 모든 자식 실행이 깨진다(D146).
    # 소유 이름은 파일에 줄이 없어도 서버 환경에서 뺀다(D182 — 채널을 지우면 값이 어디에도 남지 않게).
    if store == STORE_NABLA and (changed or (owned and name in os.environ)) and not is_reserved(name):
        os.environ.pop(name, None)
        from backend import availability

        availability.forget_checks()
    return {"store": store, "name": name, "path": str(path), "removed": bool(changed)}


def status(store: str, name: str) -> dict[str, Any]:
    """이 키가 설정돼 있나. **값은 안 낸다** — 설정 여부·마스킹·출처·경로뿐이다.

    `source` 를 같이 주는 이유는 `api_keys.list_keys` 와 같다: 셸에서 export 한 키는
    파일에서 지워도 안 없어진다. 그걸 모르면 "지웠는데 왜 그대로냐"가 된다.

    ⚠️ dsh 저장소에서는 `os.environ` 을 **안 본다.** 우리 프로세스의 환경은 dsh 의
    자격증명과 무관하고(서브프로세스 환경에서 벗겨진다), 보면 화면이 거짓 초록을 띄운다.

    이 프로세스의 값이 OS 키링에서 왔으면(Settings › Connections · 에이전트 상세의 넣기, 기동의 `provider_keys.hydrate`, D525) 출처는
    `keyring` 이고 그 값의 꼬리는 내지 않는다 — `api_keys.list_keys` 와 같은 규칙이다(`.env` 에 줄이 남았으면 출처는 `file` 이고 꼬리는 그 줄의 것).
    셸의 값(`env`)으로 부르면 끊을 수 없는 키처럼 읽히고, 꼬리를 내면 키링의 값 조각이 응답에 실린다.
    """
    from backend import provider_keys       # 지연 — provider_keys 가 이 모듈을 부른다

    path = store_path(store)
    in_file = (_read(path).get(name) or "").strip()
    # 값과 출처는 한 짝으로 읽는다(`provider_keys.process_copy`) — 따로 읽으면 그 사이의 끊기 · 넣기가 키링 값을 셸 값으로 보이게 해 꼬리가 샌다
    live, from_keyring = provider_keys.process_copy(name) if store == STORE_NABLA else ("", False)
    live = live.strip()
    secure = bool(live) and from_keyring
    tail = in_file if secure else (live or in_file)
    return {
        "store": store, "name": name, "path": str(path),
        "label": store_label(store),
        "configured": bool(in_file or live),
        "masked": mask(tail) if tail else None,
        "source": "file" if in_file else ("keyring" if secure else ("env" if live else None)),
    }
