# 상류 고지 — Hermes Agent by Nous Research (https://github.com/NousResearch/hermes-agent), MIT License, Copyright (c) 2025 Nous Research.
# 라이선스 원문: https://github.com/NousResearch/hermes-agent/blob/main/LICENSE
# 이 파일의 `HERMES_PROVIDER_ALIASES` 는 커밋 a938f00f 의 `hermes_cli/auth.py` `_PROVIDER_ALIASES`(별칭 → 정본 id)를 글자 그대로 옮겼다. 제공자 · 프로필 ·
# 옵션의 해석은 Hermes 의 동작(`resolve_provider` · `normalize_profile_name` · `get_profile_dir` · `_scan_profile_flag` · argparse 축약 · `_apply_safe_mode`)을
# 따를 뿐 그 코드는 옮기지 않았다. 판 · 옮긴 자리 · 라이선스 전문은 THIRD_PARTY_LICENSES.md 의 Hermes Agent 절에 있고, 이 파일은 NOTICE 에도 적혀 있다.
"""연결 방식이 말하는 과금(D527) — Claude Code · Codex 밖의 하네스 가운데 이 PC 의 설정에서 연결 방식을 비밀 값 없이 알 수 있는 편의 증거.

owner 지시(2026-10-29): Hermes 의 과금은 설치(프로필)마다 그 연결이 정한다 — 계정 · OAuth 로 붙은 설치는 구독, API 키로 붙은 설치는 종량. 모든 Hermes 에
선언 하나를 씌우지 않는다. 같은 규칙을 dsh 에 쓴다 — dsh 는 제공자 API 키로만 돈다(빌더의 후보는 모델 카탈로그 끝점의 `api_key_env`, 넷 다 종량 끝점).
**API 는 API 다**(같은 날 owner 결정): API 키로 붙는 요금제는 정액이어도(Kimi · GLM · Alibaba 의 코딩 플랜) 종량이고 어떤 경로로도 구독으로 읽지 않는다. 그래서
API 키 이름을 적은 CLI 등록(`auth.api_key_env` · `engine.api_key_env`)도 키 연결이다 — API 런타임 행은 이 함수 밖의 규칙(`api_row` · 로컬 판정)이 정한다.

돌려주는 값은 공식 로그인 상태(`accounts.identity.status`)와 같은 꼴(`vendor` · `auth_method` · `logged_in`)이라 `spend_gate._official` 이 그대로 읽는다. 키 연결은
종량 증거라 사람의 선언이 낮추지 못하고(Claude Code 의 API 키 로그인과 같다), 계정 연결은 그 프로필에 자격 파일이 있을 때만 구독이다.

**판정은 어댑터가 실행 직전에 만드는 argv 그대로를 본다.** 외부 어댑터는 `external_cli.run_argv`(`call` 이 띄우는 그 함수), ACP 는 `acp_cli._argv` 로 그린다 —
판정이 조립을 흉내 내면 갈라진다(PR #294 리뷰: 1회차 P1 은 실측 `engine.headless.args` 를 못 봤고, 2회차 P1 은 값이 없으면 빠지는 묶음을 늘 넣고 덧붙는 재개의 자리를
틀렸다). 있을 수도 없을 수도 있는 값(모델 · 강도 · 재개 토큰)은 모든 경우를 그린다. argv 마다 마지막 `--provider`(argparse 는 마지막 값이 이긴다, `--` 뒤는 글)가
그 호출의 제공자이고, 없으면 **그 argv 의 프로필**(첫 `--profile` · `-p` — 인벤토리와 같은 `roster.hermes_profile_from_args`, 없으면 `HERMES_HOME` 의 프로필 폴더나
`active_profile`)의 `config.yaml` 제공자다. 자격 파일도 그 argv 의 프로필 폴더에서 본다(2회차 P1 — 재개 템플릿이 다른 프로필로 갈아끼우면 첫 프로필의 증거를 쓰면 안 된다).
홈은 **그 실행의 실제 자식 환경**으로 푼다 — 외부 어댑터는 `external_cli.run_env`(`clean_env` + `cli.env`), ACP 는 `acp_cli.acp_env`(+ `acp.env`)
(3회차 P1: 판정이 인벤토리의 `cli.env` · `engine.env` 로 풀어, `acp.env` 로 도는 유료 ACP 실행을 다른 홈의 계정 증거로 읽었다). 격리 홈을 만들어야 하는 갈래는
판정하지 않는다(폴더를 만들지 않는다). **모든 실행 형태를 끝까지 보고 종량 증거가 하나라도 있으면 종량이다** — 명시한 유료 `--provider` 는 프로필을 몰라도
종량 증거다(3회차 P1: 앞 형태가 판정 불가라 곧바로 멈춰, 뒤의 재개 argv 의 `--provider openrouter` 를 못 보고 사람의 Subscription 선언이 이겼다). 종량이 없고
하나라도 정하지 못하면 판정하지 않음이며, **모든 형태가 계정 제공자일 때만** 계정 연결이다.

**비밀 값은 읽지 않는다.** Hermes 는 그 프로필 `config.yaml` 에서 `model.provider` 이름만 읽고(`hermes_import.probe.config_summary` — 값을 펼치지 않고 비밀 꼴의
글은 버린다), OAuth 자격 파일 `auth.json` 은 있는지만 본다(열지 않는다). API 키가 사는 `.env` 는 열지 않는다 — 키 제공자는 제공자 이름이 곧 키 연결이다.
명령은 띄우지 않으므로 이벤트 루프 위의 분류(`cached_only`)에서도 같은 답이다.

제공자 표는 공식 문서와 Hermes 의 해석기에서 옮겼다(`SOURCES`, `CHECKED_ON` 에 읽음). **제공자 이름은 Hermes 와 같이 정규화한다** — `strip().lower()` 다음 별칭 표
(`hermes_cli/auth.py` 의 `_PROVIDER_ALIASES` — `alibaba_coding` → `alibaba-coding-plan`, `kimi-cn` → `kimi-coding-cn`, `chatgpt` → `openai-codex` …, 밑줄을 하이픈으로 바꾸지
않는다)를 argv 의 `--provider` 와 `config.yaml` 의 값 둘 다에 쓴다(PR #294 리뷰 4회차 P1 — 공식 별칭이 표에 없어 증거가 None 이 되고 사람의 선언이 비용 문을 열었다).
둘 다 되는 제공자(Anthropic 의 Claude Max OAuth 와 API 키, GitHub Copilot 의 기기 로그인과 토큰)와 끝점이 정하는 편(custom · `custom:<이름>` · LM Studio · Actual Computer)
과 `auto`(가진 자격으로 고른다)는 이름만으로 갈리지 않아 판정하지 않는다(None — 모름이라 종량으로 다루고, 사람이 선언한다). OpenRouter 는 OAuth 로 붙어도 크레딧이 토큰마다
줄어 종량이고, Vertex · Bedrock 은 클라우드 자격의 종량이다. **계정 제공자도 판정하지 않는 편도 아닌 이름은 모두 종량 증거다** — 표에 없는 별칭 · 새 제공자가 선언으로
구독이 되지 않게(API 는 API 다). Hermes 는 모르는 제공자를 `invalid_provider` 로 거절하므로 이 판정이 막는 실행은 돈을 쓰지 않는다.
"""
from __future__ import annotations

import ntpath
from pathlib import Path
from typing import Any, Optional

SOURCES = ("https://hermes-agent.nousresearch.com/docs/integrations/providers",
           "https://hermes-agent.nousresearch.com/docs/integrations/nous-portal",
           "https://github.com/NousResearch/hermes-agent/blob/main/hermes_cli/auth.py",       # resolve_provider · _PROVIDER_ALIASES · 등록부의 auth_type
           "https://github.com/NousResearch/hermes-agent/blob/main/hermes_cli/profiles.py")   # normalize_profile_name · get_profile_dir 의 `default`
CHECKED_ON = "2026-10-29"

#: 계정 로그인(OAuth)으로만 붙는 Hermes 제공자 — 자격은 그 프로필의 `auth.json` 에 산다. Nous Portal 은 "billed against your Nous subscription" 이다
HERMES_ACCOUNT_PROVIDERS = frozenset({"nous", "openai-codex", "xai-oauth", "qwen-oauth", "minimax-oauth"})
#: 토큰마다 과금되는 Hermes 연결 — API 키 제공자(정액 코딩 플랜의 키 포함 — API 는 API 다) · OpenRouter(키 · OAuth 둘 다 크레딧) · 클라우드 자격(Vertex · Bedrock)
HERMES_METERED_PROVIDERS = frozenset({
    "openrouter", "router", "fireworks", "novita", "ai-gateway", "zai", "kimi-coding", "kimi-coding-cn", "arcee", "gmi",
    "nebius-token-factory", "minimax", "minimax-cn", "xai", "alibaba", "alibaba-coding-plan", "alibaba-coding-plan-cn",
    "alibaba-token-plan", "alibaba-token-plan-cn", "kilocode", "xiaomi", "tencent-tokenhub", "tencent-tokenplan", "opencode-zen",
    "commandcode", "commandcode-anthropic", "opencode-go", "deepseek", "huggingface", "gemini", "openai-api", "azure-foundry",
    "nvidia", "ollama-cloud", "stepfun", "meta-ai", "vertex", "bedrock",
})
#: 이름만으로 갈리지 않는 제공자 — 판정하지 않는다(사람이 선언한다). `custom:<이름>` 도 같다
HERMES_UNDECIDED_PROVIDERS = frozenset({"anthropic", "copilot", "copilot-acp", "custom", "lmstudio", "actual", "auto"})
#: Hermes 의 제공자 별칭(`hermes_cli/auth.py` 의 `_PROVIDER_ALIASES`, 2026-10-29 읽음) — 별칭 → 정본 id. 플러그인 별칭은 이 표가 이긴 뒤에만 더해진다(setdefault)
HERMES_PROVIDER_ALIASES = {
    "glm": "zai", "z-ai": "zai", "z.ai": "zai", "zhipu": "zai",
    "google": "gemini", "google-gemini": "gemini", "google-ai-studio": "gemini",
    "x-ai": "xai", "x.ai": "xai", "grok": "xai",
    "xai-oauth": "xai-oauth", "x-ai-oauth": "xai-oauth", "grok-oauth": "xai-oauth", "xai-grok-oauth": "xai-oauth",
    "kimi": "kimi-coding", "kimi-for-coding": "kimi-coding", "moonshot": "kimi-coding",
    "kimi-cn": "kimi-coding-cn", "moonshot-cn": "kimi-coding-cn",
    "step": "stepfun", "stepfun-coding-plan": "stepfun",
    "arcee-ai": "arcee", "arceeai": "arcee", "gmi-cloud": "gmi", "gmicloud": "gmi",
    "actual-computer": "actual", "actualcomputer": "actual", "aci": "actual",
    "minimax-china": "minimax-cn", "minimax_cn": "minimax-cn",
    "minimax-portal": "minimax-oauth", "minimax-global": "minimax-oauth", "minimax_oauth": "minimax-oauth",
    "alibaba_coding": "alibaba-coding-plan", "alibaba-coding": "alibaba-coding-plan", "alibaba_coding_plan": "alibaba-coding-plan",
    "claude": "anthropic", "claude-code": "anthropic",
    "aigateway": "ai-gateway", "vercel": "ai-gateway", "vercel-ai-gateway": "ai-gateway",
    "opencode": "opencode-zen", "zen": "opencode-zen",
    "qwen-portal": "qwen-oauth", "qwen-cli": "qwen-oauth", "qwen-oauth": "qwen-oauth",
    "hf": "huggingface", "hugging-face": "huggingface", "huggingface-hub": "huggingface",
    "mimo": "xiaomi", "xiaomi-mimo": "xiaomi",
    "tencent": "tencent-tokenhub", "tokenhub": "tencent-tokenhub", "tencent-cloud": "tencent-tokenhub", "tencentmaas": "tencent-tokenhub",
    "tokenplan": "tencent-tokenplan", "tencent-lkeap": "tencent-tokenplan",
    "aws": "bedrock", "aws-bedrock": "bedrock", "amazon-bedrock": "bedrock", "amazon": "bedrock",
    "go": "opencode-go", "opencode-go-sub": "opencode-go",
    "kilo": "kilocode", "kilo-code": "kilocode", "kilo-gateway": "kilocode",
    "lmstudio": "lmstudio", "lm-studio": "lmstudio", "lm_studio": "lmstudio",
    "chatgpt": "openai-codex", "chatgpt-codex": "openai-codex",
    "local": "custom", "ollama": "custom", "vllm": "custom", "llamacpp": "custom", "llama.cpp": "custom", "llama-cpp": "custom",
    "ollama_cloud": "ollama-cloud",
}
ACCOUNT, API_KEY, PLAN = "account", "api_key", "plan"
#: 그 argv 의 제공자 · 프로필을 정할 수 없다(자리표시가 든 값 · 틀린 프로필 이름) — 판정하지 않는다
_UNDECIDED = object()
#: Hermes 의 argparse 파서(최상위 · `chat`, `hermes_cli/_parser.py`)는 `allow_abbrev` 가 기본값이라 긴 옵션의 앞부분 축약을 받는다 — `--prov` 는 `--provider` 다.
#: 축약이 다른 옵션과 겹치면 argparse 가 실행을 거절하므로(돈이 나가지 않는다) 앞부분이면 모두 그 옵션으로 읽는다. `--profile` 은 argparse 옵션이 아니다 —
#: argparse 앞의 `_scan_profile_flag` 가 `--profile` · `-p` · `--profile=` 을 정확히 같을 때만 지운다(그래서 `--pro` 도 `--provider` 다).
_PROVIDER_OPTION = "--provider"
#: 사용자 설정(`config.yaml`)을 무시하는 표지 — 옵션(축약 포함)과, `_apply_safe_mode` · `_apply_user_config_bypass` 가 세우고 설정을 읽는 쪽이 보는 환경 변수
_CONFIG_BYPASS_OPTIONS = ("--ignore-user-config", "--safe-mode")
_CONFIG_BYPASS_ENV = ("HERMES_IGNORE_USER_CONFIG", "HERMES_SAFE_MODE")
#: `config.yaml` 에 제공자가 없을 때(또는 무시될 때) Hermes 가 보는 환경 변수 — 그다음이 `auto`(가진 자격으로 고른다)다
_PROVIDER_ENV = "HERMES_INFERENCE_PROVIDER"
#: argv 를 그릴 때 넣는 자리 값 — 제공자 · 프로필 값으로 나타나면 그 값은 노드가 정하는 것이라 판정하지 않는다
_SAMPLES = {"prompt": "<prompt>", "model": "<model>", "effort": "<effort>", "session": "<session>", "usage_file": "<usage-file>",
            "emptydir": "<empty-dir>"}
_PROFILE_FLAGS = ("--profile", "-p")
#: 키 · 끝점을 argv 에 직접 주는 옵션(축약 포함) — 제공자 이름과 상관없이 그 실행은 키 · 끝점으로 돈다(PR #294 리뷰 6회차 P1). 계정 제공자여도 종량이다
_EXPLICIT_KEY_OPTIONS = ("--api-key", "--base-url")
#: `config.yaml` 의 `model` 이 이 판정이 확실히 읽지 못하는 꼴(흐름 표기 · 앵커 · 태그 · 여러 문서 · 같은 키 반복)이다 — "제공자 없음"과 다르다
_UNREADABLE = object()


def _stem(path: Any) -> str:
    return ntpath.basename(str(path or "")).split(".")[0].strip().lower()


def _undecided(value: str) -> bool:
    return not value or "{" in value or "<" in value or value in _SAMPLES.values()


def _canonical(name: str) -> str:
    """Hermes 의 `resolve_provider` 와 같은 정규화 — `strip().lower()` 다음 별칭 표. 밑줄을 하이픈으로 바꾸지 않는다."""
    key = name.strip().lower()
    return HERMES_PROVIDER_ALIASES.get(key, key)


def _kind(provider: str) -> Optional[str]:
    """정본 제공자의 연결 — `account` · `metered` · None(판정하지 않음). 계정도 판정 보류도 아닌 이름은 종량이다(키 · 크레딧 · 클라우드 · 모르는 이름)."""
    if provider in HERMES_ACCOUNT_PROVIDERS:
        return ACCOUNT
    if provider in HERMES_UNDECIDED_PROVIDERS or provider.startswith("custom:"):
        return None
    return "metered"


def _long_option(arg: str, option: str) -> bool:
    """`arg` 의 옵션 이름(`=` 앞)이 `option` 이거나 그 앞부분 축약(`--p` 이상)인가 — argparse 의 `allow_abbrev` 와 같은 읽기."""
    name = arg.split("=", 1)[0]
    return name.startswith("--") and len(name) > 2 and option.startswith(name)


def _last_provider(tokens: list[Any]) -> Any:
    """그 argv 의 마지막 `--provider` — 정확한 꼴과 축약(`--prov openrouter` · `--prov=openrouter`) 모두다(PR #294 리뷰 5회차 P1). 없으면 None, 정할 수
    없는 값이면 `_UNDECIDED`. argparse 와 같이 마지막 값이 이기고 `--` 뒤는 인자가 아니다."""
    found: Any = None
    for i, arg in enumerate(tokens):
        if not isinstance(arg, str):
            continue
        if arg == "--":
            break
        if not _long_option(arg, _PROVIDER_OPTION):
            continue
        if "=" in arg:
            value = arg.split("=", 1)[1]
        else:
            value = tokens[i + 1] if i + 1 < len(tokens) and isinstance(tokens[i + 1], str) else ""
        value = value.strip()
        found = _UNDECIDED if (_undecided(value) or value.startswith("-")) else _canonical(value)
    return found


def _bypasses_user_config(tokens: list[Any], env: dict[str, str]) -> bool:
    """이 실행이 `config.yaml` 을 읽지 않는가 — `--ignore-user-config` · `--safe-mode`(축약 포함)나 환경의 `HERMES_IGNORE_USER_CONFIG` · `HERMES_SAFE_MODE`
    (PR #294 리뷰 5회차 P1 — Hermes 는 그때 사용자 설정을 무시하고 자격만 읽어, 설정의 Nous 로 판정한 실행이 자동 선택된 OpenRouter 키로 돌았다). 값이 비었거나
    꺼짐을 뜻하는 환경 값은 무시로 읽지 않는다 — 모르는 값은 무시로 읽는다(구독 확정을 막는 쪽)."""
    for arg in tokens:
        if not isinstance(arg, str):
            continue
        if arg == "--":
            break
        if any(_long_option(arg, option) for option in _CONFIG_BYPASS_OPTIONS):
            return True
    return any(str(env.get(name) or "").strip().lower() not in ("", "0", "false", "no", "off") for name in _CONFIG_BYPASS_ENV)


def _explicit_endpoint(tokens: list[Any]) -> bool:
    """이 argv 가 `--api-key` · `--base-url`(정확한 꼴 · 축약 · `=` 꼴)을 직접 준다 — 키 · 끝점 연결이라 종량 증거다(PR #294 리뷰 6회차 P1: 제공자 이름과 `auth.json` 만
    보아 `--provider nous --api-key …` 를 구독으로 읽었다). 값은 읽지 않는다 — 옵션이 있다는 것만 본다."""
    for arg in tokens:
        if not isinstance(arg, str):
            continue
        if arg == "--":
            break
        if any(_long_option(arg, option) for option in _EXPLICIT_KEY_OPTIONS):
            return True
    return False


def _model_provider(home: Path) -> Any:
    """그 홈 `config.yaml` 의 `model.provider` — 정본 이름, 없으면 None, 이 판정이 확실히 읽지 못하면 `_UNREADABLE`(PR #294 리뷰 6회차 P1: 흐름 표기
    `model: {default: …, provider: openrouter}` 를 요약기가 놓쳐 "제공자 없음"으로 읽고 `HERMES_INFERENCE_PROVIDER=nous` 로 넘어가 구독으로 판정했다).
    `model` 절만 본다 — 블록 꼴의 `provider:` 줄, 흐름 꼴 `{…}` 의 `provider` 키. 값은 제공자 이름 말고는 펼치지 않는다."""
    path = home / "config.yaml"
    if path.is_symlink():
        return _UNREADABLE                                   # ??? ??? ?? ??? ? "??? ??"? ???(PR #294 ?? 7?? P1)
    if not path.exists():
        return None
    if not path.is_file():
        return _UNREADABLE
    try:
        if path.stat().st_size > 1024 * 1024:
            return _UNREADABLE
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return _UNREADABLE
    if len(text) > 256 * 1024:
        return _UNREADABLE
    try:
        import yaml       # uvicorn[standard] 가 끌어오는 의존성이다(harness_inventory.hermes 와 같다) — 없으면 읽지 못함
    except ImportError:
        return _UNREADABLE
    # 손 파서 대신 실제 YAML 로더로 `model.provider` 만 본다(PR #294 리뷰 9회차 P1: 이스케이프 키 · 따옴표 안 `provider:` 를 손 파서가 잘못 읽었다).
    # 같은 키 반복은 로더마다 이기는 값이 달라 읽지 못함으로 친다. 어떤 실패든 `_UNREADABLE` — 절대 "제공자 없음"으로 떨어지지 않는다.
    class _Loader(yaml.SafeLoader):
        pass

    def _mapping(loader: Any, node: Any, deep: bool = False) -> dict:
        loader.flatten_mapping(node)
        keys = [loader.construct_object(k, deep=deep) for k, _ in node.value]
        if len(keys) != len(set(map(repr, keys))):
            raise yaml.constructor.ConstructorError(None, None, "duplicate key", node.start_mark)
        return loader.construct_mapping(node, deep=deep)

    _Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)
    try:
        data = yaml.load(text, Loader=_Loader)  # noqa: S506 — SafeLoader 하위 클래스
    except Exception:
        return _UNREADABLE
    if data is None:
        return None
    if not isinstance(data, dict):
        return _UNREADABLE
    # Hermes resolution (PR #294 reviews 10-11 P1) mirrors hermes_cli/config.py::_normalize_root_model_keys (v0.20.2):
    # for alias in (default, model, name), a mapping value's non-empty nested provider becomes model.provider when the
    # outer provider is empty or "auto" (so the first such alias wins, and a later one only replaces "auto"); then the
    # root provider fills an empty model.provider. Anything this reader cannot mirror exactly is _UNREADABLE.
    def _pick(v: Any) -> Any:
        if not isinstance(v, str):
            return _UNREADABLE
        v = v.strip()
        return _canonical(v) if v and not _undecided(v) else _UNREADABLE

    model = data.get("model")
    if model is not None and not isinstance(model, (str, dict)):
        return _UNREADABLE
    present = "provider" in data
    outer: Any = None
    if isinstance(model, dict):
        present = present or "provider" in model
        outer = model.get("provider")
        if outer is not None and not isinstance(outer, str):
            return _UNREADABLE
        for alias in ("default", "model", "name"):
            value = model.get(alias)
            if value is None or isinstance(value, str):
                continue
            if not isinstance(value, dict):
                return _UNREADABLE
            nested = value.get("provider")
            if nested is None:
                continue
            present = True
            if not isinstance(nested, str):
                return _UNREADABLE
            if nested.strip() and (not (outer or "").strip() or (outer or "").strip() == "auto"):
                outer = nested.strip()
    if outer:
        return _pick(outer)
    root = data.get("provider")
    if root:
        return _pick(root)
    return _UNREADABLE if present else None


def _profile_of(tokens: list[Any]) -> Any:
    """그 argv 의 프로필 — 첫 `--profile` · `-p` · `--profile=` · `-p=`(`--` 뒤는 글, 인벤토리의 `roster.hermes_profile_from_args` 와 같은 자리). 플래그가 없으면
    None, 명시한 `default`(대소문자 무관)는 `DEFAULT_PROFILE`(루트 홈 — Hermes `normalize_profile_name` · `get_profile_dir`), 그 밖은 소문자로 바꿔 Hermes 가 받는 이름
    이면 그 이름이고 아니면 `_UNDECIDED` 다(PR #294 리뷰 4회차 P1 — 옛 추출기가 `default` 에 None 을 돌려 플래그 없음과 섞였다). `HERMES_HOME=…/profiles/<p>` 항목도
    인벤토리처럼 그 프로필로 읽는다."""
    from backend import roster
    from backend.harness_inventory import hermes as inventory

    for i, arg in enumerate(tokens):
        if not isinstance(arg, str):
            continue
        if arg == "--":
            break
        value = None
        if arg in _PROFILE_FLAGS:
            value = tokens[i + 1] if i + 1 < len(tokens) and isinstance(tokens[i + 1], str) else ""
        elif arg.startswith(tuple(f + "=" for f in _PROFILE_FLAGS)):
            value = arg.split("=", 1)[1]
        elif arg.startswith("HERMES_HOME="):
            named = roster.hermes_profile_from_env_home(arg[len("HERMES_HOME="):])
            if named:
                return named
            continue
        if value is not None:
            value = value.strip()
            if value.casefold() == inventory.DEFAULT_PROFILE:
                return inventory.DEFAULT_PROFILE
            name = value.lower()
            return name if (not _undecided(name) and not name.startswith("-") and roster._valid_hermes_profile(name)) else _UNDECIDED
    return None


def _runs(doc: dict[str, Any], entry: dict[str, Any]) -> Optional[list[tuple[list[str], Optional[dict[str, str]]]]]:
    """실제 실행이 띄울 수 있는 (argv, 자식 환경) 쌍 — 어댑터의 조립 · 환경 함수 그대로다. 환경이 None 이면 격리 홈(판정하지 않는 갈래)이다.
    외부 어댑터도 ACP 도 아니면 None(그릴 수 없다)."""
    from backend import roster
    from backend.executor.adapters import adapter_target, acp_cli, external_cli

    command = str(entry.get("command") or roster.command_of(doc) or "")
    target = adapter_target(entry) or ""
    out: list[tuple[list[str], Optional[dict[str, str]]]] = []
    if target.endswith(":AcpCLIAdapter"):
        acp = entry.get("acp") if isinstance(entry.get("acp"), dict) else {}
        envs: list[Optional[dict[str, str]]] = []
        for isolated in (False, True):                       # 상속 · 격리 모드 — 격리 홈이 없는 행은 둘이 같다
            env = acp_cli.acp_env(entry, isolated=isolated, build_isolated=False)
            if env not in envs:
                envs.append(env)
        for env in envs:
            for model in (_SAMPLES["model"], None):
                for effort in (_SAMPLES["effort"], None):
                    argv = acp_cli._argv(acp.get("args"), {"model": model, "effort": effort, "emptydir": _SAMPLES["emptydir"]})
                    if argv is not None:
                        out.append(([command, *argv], env))
        return out
    if not target.endswith(":ExternalCLIAdapter"):
        return None
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    cli = entry.get("cli") if isinstance(entry.get("cli"), dict) else {}
    env = external_cli.run_env(cli)
    hints = {k: engine[k] for k in ("headless", "stream", "resume") if isinstance(engine.get(k), dict)}   # `sessions` 가 노드에 싣는 그대로
    use_stdin = bool(cli.get("stdin"))
    models = [_SAMPLES["model"], None] + ([str(entry["cli_model"])] if entry.get("cli_model") else [])
    for model in models:
        for effort in (_SAMPLES["effort"], None):
            for token in (None, _SAMPLES["session"]):
                values = {"prompt": "" if use_stdin else _SAMPLES["prompt"], "model": model, "effort": effort,
                          "session": token if entry.get("supports_session") else None,
                          "usage_file": _SAMPLES["usage_file"] if cli.get("usage_file_args") else None}
                spec = {"_engine": hints, **({"memory": "session"} if token else {})}
                argv = external_cli.run_argv(command, cli, spec, values, resume_token=token, use_stdin=use_stdin, workspace_dir=Path.cwd())
                if argv is not None:
                    out.append((argv, env))
    return out


def _is_dsh(doc: dict[str, Any], command: str) -> bool:
    return doc.get("runtime") == "dsh" or _stem(command) == "dsh" or _stem((doc.get("provenance") or {}).get("origin")) == "dsh"


def _names_a_key(doc: dict[str, Any], entry: dict[str, Any]) -> bool:
    """CLI 등록이 API 키 이름을 적었다 — 그 키로 돈다. API 런타임 행(`interface: api`)은 여기서 보지 않는다(로컬 서버는 형식뿐인 키 이름을 적기도 한다)."""
    if entry.get("interface") == "api" or doc.get("runtime") not in ("cli", "dsh"):
        return False
    names = ((doc.get("auth") or {}).get("api_key_env"), (doc.get("engine") or {}).get("api_key_env"))
    return any(isinstance(n, str) and n.strip() for n in names)


def _hermes(doc: dict[str, Any], entry: dict[str, Any]) -> Optional[dict[str, Any]]:
    from backend.harness_inventory import hermes as inventory
    from backend.hermes_import.probe import config_summary

    runs = _runs(doc, entry)
    if not runs:
        return None
    homes: dict[Any, Any] = {}
    configured: dict[Any, Any] = {}

    def home_of(profile: Any, env: dict[str, str]) -> Any:
        key = (profile, *(env.get(k) for k in ("HERMES_HOME", "LOCALAPPDATA", "HOME", "USERPROFILE")))
        if key not in homes:
            homes[key] = inventory.profile_home(doc, profile, env)
        return homes[key]

    def configured_of(home: Any) -> Any:
        if home is None:
            return _UNREADABLE
        if home not in configured:
            try:
                ours = _model_provider(home)                 # 읽지 못함(`_UNREADABLE`)과 제공자 없음(None)을 가른다 — 6회차 P1
                config_summary(home)                         # 크기 · 형식 오류만 확인한다 — 그 `provider` 는 더 깊은 줄도 잡아 쓰지 않는다(리뷰 8회차 P1)
                if ours is _UNREADABLE:
                    configured[home] = _UNREADABLE
                elif ours is not None:
                    configured[home] = ours
                else:
                    configured[home] = None                  # 읽었고 제공자가 없다 — 그때만 환경 변수로 넘어간다
            except (OSError, ValueError, UnicodeDecodeError):
                configured[home] = _UNREADABLE
        return configured[home]

    def verdict(argv: list[str], env: Optional[dict[str, str]]) -> Optional[tuple[Any, ...]]:
        tokens = argv[1:]
        if _explicit_endpoint(tokens):
            return ("metered", _last_provider(tokens) if isinstance(_last_provider(tokens), str) else "explicit-endpoint")
        flagged = _last_provider(tokens)
        if flagged is not None and flagged is not _UNDECIDED and _kind(flagged) == "metered":
            return ("metered", flagged)                      # 명시한 유료 제공자 — 프로필 · 홈과 상관없이 종량 증거다
        if env is None:
            return None                                      # 격리 홈 — 그 프로필 폴더는 띄울 때 만들어진다
        profile = _profile_of(tokens)
        if profile is _UNDECIDED:
            return None
        home = home_of(profile, env)
        provider = flagged
        if provider is None:
            # Hermes 의 순서 — `config.yaml` 의 `model.provider`(무시 표지가 없을 때만), 그다음 `HERMES_INFERENCE_PROVIDER`, 그다음 `auto`(판정하지 않는다)
            provider = None if _bypasses_user_config(tokens, env) else configured_of(home)
            if provider is _UNREADABLE:
                return None                                  # 설정을 읽지 못했다 — 환경 변수로 넘어가지 않는다(설정이 이길 수 있다, 6회차 P1)
            if provider is None:                             # 설정을 읽었고 제공자가 없다(또는 무시된다) — 그때만 환경 변수
                named = str(env.get(_PROVIDER_ENV) or "").strip()
                provider = _canonical(named) if named and not _undecided(named) else _UNDECIDED
        if provider is _UNDECIDED:
            return None
        kind = _kind(provider)
        if kind == "metered":
            return ("metered", provider)
        if kind != ACCOUNT:
            return None
        return ("account", provider, bool(home is not None and (home / "auth.json").is_file()))

    verdicts = [verdict(argv, env) for argv, env in runs]          # 모든 형태를 끝까지 본다 — 앞 형태가 판정 불가여도 멈추지 않는다
    metered = next((v for v in verdicts if v is not None and v[0] == "metered"), None)
    if metered is not None:
        return {"vendor": "hermes", "auth_method": API_KEY, "logged_in": None, "provider": metered[1]}
    if any(v is None for v in verdicts):
        return None
    named = sorted({v[1] for v in verdicts})
    return {"vendor": "hermes", "auth_method": ACCOUNT, "logged_in": all(v[2] for v in verdicts),
            "provider": named[0] if len(named) == 1 else ",".join(named)}


#: 제 공식 창구가 **요금제의 남은 양**을 답하는 CLI 와 그렇게 적은 공식 문서(D863). API 키나 클라우드 프로젝트로 붙은 로그인에는 그 답이 없다.
#: 요금제를 다 쓴 뒤의 지출(Antigravity 의 AI credits, Kimi 의 Extra Usage)은 사람이 벤더에서 미리 사 두고 스스로 켠 것에서만 나간다.
PLAN_METERS = {"antigravity": "https://antigravity.google/docs/plans", "kimi": "https://www.kimi.com/code/docs/en/kimi-code/membership.html"}


def _on_the_kimi_plan(model: Any) -> bool:
    """Kimi Code 가 제 요금제로 돌리는 모델인가. 이름 머리(`제공자/`)는 카탈로그가 그 CLI 에 적은 모델에서 읽는다 - 사람이 설정에 더한 다른 제공자의 모델은 그 제공자의 요금이다."""
    from backend import model_catalog

    head, slash, _ = str(model or "").partition("/")
    return bool(slash) and any(c.get("origin") == "builtin" and c["harness"] == "kimi-cli" and c["model"].startswith(f"{head}/")
                               for c in model_catalog.load().combos)


def plan(doc: Any, model: Any = None, *, cached_only: bool = False) -> Optional[dict[str, Any]]:
    """벤더가 이 에이전트의 로그인에 요금제의 남은 양을 답하면 그 증거(`connection` 과 같은 꼴), 아니면 None(D863). `cached_only` 면 이미 읽은 답만 본다."""
    from backend import usage
    from backend.accounts import store

    vendor = store.vendor_of(doc) if isinstance(doc, dict) else None
    if vendor not in PLAN_METERS or (vendor == "kimi" and not _on_the_kimi_plan(model)):
        return None
    if vendor in store.ENV_NAMES:
        account = store.usage_id(doc, store.usage_rows())
    else:
        account = None if (doc.get("engine") or {}).get("env") else vendor      # 제 환경으로 도는 등록은 기본 로그인이 아닐 수 있다
    if account == vendor:
        found = usage.plan_windows(vendor, cached_only=cached_only)
    else:                                                                       # 더한 계정은 사용량 폴링이 읽는다
        rows = (usage.snapshot(cached_only=True) or {}).get("accounts") or []
        found = next((a.get("windows") for a in rows if account and a.get("id") == account and a.get("status") == "ok"), None)
    return {"vendor": PLAN, "auth_method": PLAN, "logged_in": True, "provider": vendor} if found else None


def connection(doc: Any, entry: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """이 에이전트의 연결이 말하는 과금 증거 — `{vendor, auth_method, logged_in, provider}` 또는 None(판정하지 않음). `entry` 는 그 호출의 모델 행이다.
    종량 증거가 먼저다 — dsh, 키 이름을 적은 CLI 등록, 그다음 Hermes 의 프로필."""
    if not isinstance(doc, dict):
        return None
    from backend import roster

    entry = entry if isinstance(entry, dict) else (roster.model_entry(doc) or {})
    command = roster.command_of(doc) or str(entry.get("command") or "")
    if _is_dsh(doc, command):
        return {"vendor": "dsh", "auth_method": API_KEY, "logged_in": None, "provider": None}
    if _names_a_key(doc, entry):
        return {"vendor": "registration", "auth_method": API_KEY, "logged_in": None, "provider": None}
    if roster.is_hermes_command(command):
        return _hermes(doc, entry)
    return None
