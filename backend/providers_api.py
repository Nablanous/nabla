"""프로바이더 프리셋과 모델 목록 프록시(S13 api-agents) — `GET /registry/providers` · `GET /registry/providers/{provider_id}/models`.

`main.py` 에 새 엔드포인트를 더하지 않는 관행대로 라우터로 잇는다. **신뢰 경계**(설계 회차 1 critical): 키 env 이름은 요청에서 받지 않는다 —
`PROVIDERS[provider_id].api_key_env` 만이고, 키 헤더(openai_compat: `Authorization: Bearer` · anthropic: `x-api-key` + version)는 **프리셋 호스트로만**
나간다. `base_url` 덮어쓰기는 `local`·`custom` 에서만 받고(http/https 만) 이 둘은 키 없이 간다. 그러지 않으면 `load_env()` 가 `os.environ` 에 심은 `.env` 의
어떤 비밀값이든 이름만 알면 임의 호스트로 실려 나간다(CORS 는 응답 읽기만 막는다). 응답의 `error` 는 고정 어휘이고 상류 본문을 통과시키지 않는다
(401 본문에 부분 키가 온다). 모델 호출이 아니라 과금 0.

**주소를 요청이 정하는 두 프리셋(`local`·`custom`)의 GET 은 좁힌다(감사 S-20, 2026-09-27).** 브라우저발은 D117 의 가드가 막지만 tailnet
피어·로컬 프로세스는 여전히 부를 수 있어서, 이 GET 이 클라우드 메타데이터·링크-로컬을 두드리는 발판이 되지 않게 한다(`_guarded_get`):
이름을 한 번 풀어 **모든** 주소를 검사하고(링크-로컬·메타데이터 이름과 주소·0.0.0.0·멀티캐스트·브로드캐스트 거절), 검사한 그 주소에
그대로 붙는다(다시 풀지 않는다 — DNS 재바인딩). 리다이렉트는 따르지 않고 환경의 프록시도 쓰지 않는다. 루프백·사설 LAN·tailnet(CGNAT
대역)은 정상 용도라 연다 — 로컬 Ollama·LAN 모델 서버가 이 프리셋의 존재 이유다.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from typing import Any, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException

from backend import local_models
from backend.env import load_env


def _httpx():
    """httpx 는 처음 쓸 때 읽는다 - 이 모듈을 끌어 쓰는 판이 import 때 httpx 를 싣지 않게. 바깥에서는 `모듈.httpx` 로 닿는다(`__getattr__` - 시험이
    `모듈.httpx.AsyncClient` 를 바꿔 끼운다). 모듈 이름 `httpx` 를 바꿔 끼웠으면 그것을 쓴다."""
    mod = globals().get("httpx")
    if mod is None:
        import httpx as mod
    return mod


def __getattr__(name: str) -> Any:
    if name == "httpx":
        return _httpx()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


router = APIRouter()
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
LOOPBACK_PROVIDERS = frozenset({"local", "lmstudio", "llamacpp", "vllm"})

# ── 요청이 정한 주소의 경계(S-20) ─────────────────────────────────────────
# 거절하는 대역과 그 이유(표시 문자열). 루프백·사설(10/8·172.16/12·192.168/16·fc00::/7)·CGNAT(100.64/10 — tailnet)은 여기 없다.
_BLOCKED_NETS: tuple[tuple[Any, str], ...] = tuple((ipaddress.ip_network(net), why) for net, why in (
    ("0.0.0.0/8", "an unspecified address"),              # 0.0.0.0 은 리눅스에서 루프백으로 붙는다
    ("::/128", "an unspecified address"),
    ("169.254.0.0/16", "a link-local address, where cloud metadata services live"),
    ("fe80::/10", "a link-local address, where cloud metadata services live"),
    ("224.0.0.0/4", "a multicast address"),
    ("ff00::/8", "a multicast address"),
    ("255.255.255.255/32", "the broadcast address"),
))
# 링크-로컬 밖의 알려진 메타데이터 주소 — AWS IMDS 의 IPv6(사설 ULA 대역 안이라 대역 규칙으로는 열린다)·알리바바(CGNAT 대역 안)·
# Azure WireServer.
_METADATA_ADDRS = frozenset(ipaddress.ip_address(a) for a in ("fd00:ec2::254", "100.100.100.200", "168.63.129.16"))
# 메타데이터 서비스의 이름 — 주소를 보기 전에 이름으로도 거절한다(대소문자·끝의 점은 무시).
_METADATA_NAMES = frozenset({"metadata", "metadata.google.internal", "metadata.goog",
                             "instance-data", "instance-data.ec2.internal", "metadata.tencentyun.com"})
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_V4_COMPAT = ipaddress.ip_network("::/96")
_MAX_ADDRS = 4           # 한 이름에서 차례로 붙어 볼 주소 수 — 이중 스택(::1 → 127.0.0.1)이면 둘이다


def _resolve(host: str, port: int) -> list[str]:
    """이름 → 주소 문자열(OS 가 준 순서, 중복 없이). **DNS 이음매** — 테스트가 이것을 갈아끼워 실 DNS 를 안 탄다."""
    out: list[str] = []
    for *_, sockaddr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        ip = str(sockaddr[0]).split("%", 1)[0]          # IPv6 스코프 id 는 판정에도 연결에도 안 쓴다(링크-로컬은 어차피 거절)
        if ip not in out:
            out.append(ip)
    return out


def _embedded_v4(ip: Any) -> list[Any]:
    """IPv6 주소 안에 실린 IPv4 — `::ffff:a.b.c.d`(매핑)·6to4·NAT64(64:ff9b::/96)·옛 호환형(`::a.b.c.d`). 그 IPv4 도 같이 판정한다."""
    if ip.version != 6:
        return []
    out = [a for a in (ip.ipv4_mapped, ip.sixtofour) if a is not None]
    if ip in _NAT64 or (ip in _V4_COMPAT and int(ip) > 1):
        out.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return out


def address_problem(ip_text: str) -> Optional[str]:
    """이 주소로 나가면 안 되는 이유(표시 문자열), 괜찮으면 None."""
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return "not an IP address"
    for a in (ip, *_embedded_v4(ip)):
        if a in _METADATA_ADDRS:
            return "a cloud metadata address"
        for net, why in _BLOCKED_NETS:
            if a.version == net.version and a in net:
                return why
    return None


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _guarded_get(url: str, *, headers: dict[str, str], timeout: float, loopback_only: bool = False,
                 transport: Optional[httpx.BaseTransport] = None) -> httpx.Response:
    """요청이 정한 주소로 나가는 GET(S-20). 거절은 ValueError(라우트가 400), 이름을 못 풀면 `httpx.ConnectError`(종전처럼 "연결 실패").

    - 이름을 **한 번** 풀어 나온 주소 전부를 검사한다 — 하나라도 막힌 주소면 거절한다(좋은 주소와 섞어 내는 이름).
    - 검사한 주소에 그대로 붙는다: URL 의 호스트를 그 주소로 바꾸고 `Host` 헤더·TLS 이름(SNI·인증서 확인)은 원래 이름이다. httpx 가
      다시 풀게 두면 그 사이에 DNS 가 답을 바꾸는 재바인딩으로 검사를 건너뛴다.
    - 리다이렉트를 따르지 않는다(3xx 는 `api 3xx`) — Location 이 검사 밖 주소로 가는 길이 된다.
    - `trust_env=False` — 환경의 프록시가 이름을 대신 풀면 이 검사가 무의미해지고, `.netrc` 자격증명이 실릴 수도 있다.
    - 연결이 안 되면 다음 주소(`_MAX_ADDRS` 까지) — `localhost` 가 `::1` 먼저 풀려도 127.0.0.1 에만 붙는 Ollama 에 닿는다.
    """
    httpx = _httpx()
    target = httpx.URL(url)
    host = target.host
    if not host:
        raise ValueError("base_url has no host")
    if host.rstrip(".").lower() in _METADATA_NAMES:
        raise ValueError(f"base_url host '{host}' is a cloud metadata name — refused")
    port = target.port or (443 if target.scheme == "https" else 80)
    try:
        addrs = _resolve(host, port)
    except (OSError, UnicodeError) as e:                 # socket.gaierror 는 OSError 다
        raise httpx.ConnectError(f"could not resolve {host!r}: {e}") from e
    if not addrs:
        raise httpx.ConnectError(f"could not resolve {host!r}")
    for ip in addrs:
        problem = address_problem(ip)
        if problem:
            raise ValueError(f"base_url host '{host}' resolves to {ip}, {problem} — refused")
        if loopback_only and not ipaddress.ip_address(ip).is_loopback:
            raise ValueError(f"local provider only takes a loopback base_url — '{host}' resolves to {ip}")
    sent = {**headers, "Host": target.netloc.decode("ascii")}
    ext = {"sni_hostname": host} if target.scheme == "https" and not _is_ip(host) else {}
    last: Optional[Exception] = None
    with httpx.Client(timeout=httpx.Timeout(timeout), transport=transport, follow_redirects=False, trust_env=False) as client:
        for ip in addrs[:_MAX_ADDRS]:
            try:
                return client.get(target.copy_with(host=ip), headers=sent, extensions=ext)
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                last = e                                   # 다음 주소 — create_connection 이 하던 일
    assert last is not None
    raise last

PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "api_key_env": "OPENAI_API_KEY", "format": "openai_compat", "allow_base_url": False},
    "anthropic": {"label": "Anthropic", "base_url": "https://api.anthropic.com/v1", "api_key_env": "ANTHROPIC_API_KEY", "format": "anthropic", "allow_base_url": False},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "api_key_env": "DEEPSEEK_API_KEY", "format": "openai_compat", "allow_base_url": False},
    "xai": {"label": "xAI", "base_url": "https://api.x.ai/v1", "api_key_env": "XAI_API_KEY", "format": "openai_compat", "allow_base_url": False},
    # OpenRouter(D115) — 한 키로 수백 모델. `GET /models` 는 키 없이도 답하지만 프리셋 규칙대로 키를 실어 보낸다(계정별 목록).
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "api_key_env": "OPENROUTER_API_KEY", "format": "openai_compat", "allow_base_url": False},
    "local": {"label": "Local / Ollama", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": None, "format": "openai_compat", "allow_base_url": True},
    "lmstudio": {"label": "LM Studio", "base_url": "http://127.0.0.1:1234/v1", "api_key_env": None, "format": "openai_compat", "allow_base_url": True},
    "llamacpp": {"label": "llama.cpp", "base_url": "http://127.0.0.1:8080/v1", "api_key_env": None, "format": "openai_compat", "allow_base_url": True},
    "vllm": {"label": "vLLM", "base_url": "http://127.0.0.1:8000/v1", "api_key_env": None, "format": "openai_compat", "allow_base_url": True},
    "custom": {"label": "Custom endpoint", "base_url": None, "api_key_env": None, "format": "openai_compat", "allow_base_url": True},
}
# Connect API 키 저장 뒤 키 확인 · 모델 목록 조회에 쓰는 추가 고정 호스트 제공자(`registry/model-catalog.json` 의 끝점과 같다).
# HTTP 폼 프리셋(`PROVIDERS`)과는 분리해 기존 폼 표 계약을 건드리지 않는다.
EXTRA_KEY_PROVIDERS: dict[str, dict[str, Any]] = {
    "google": {
        "label": "Google",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "api_key_env": "GEMINI_API_KEY",
        "format": "openai_compat",
        "allow_base_url": False,
    },
    "sakana": {
        "label": "Sakana AI",
        "base_url": "https://api.sakana.ai/v1",
        "api_key_env": "SAKANA_API_KEY",
        "format": "openai_compat",
        "allow_base_url": False,
    },
}
# OpenRouter 의 `GET /models` 는 잘못된 키에도 200 을 내므로, `verify_key=True` 일 때 고정 호스트의 `/key` 로 키 유효성을 먼저 잰다(과금 0).
_KEY_CHECK_PATH: dict[str, str] = {"openrouter": "/key"}
# Google OpenAI 호환 `/models` 는 잘못된 키에 400 을 낼 수 있고, 모델 id 앞에 `models/` 를 붙여 돌려준다.
_INVALID_KEY_STATUSES: dict[str, frozenset[int]] = {"google": frozenset({400})}
_MODEL_ID_PREFIX: dict[str, str] = {"google": "models/"}
ANTHROPIC_VERSION = "2023-06-01"
MAX_MODELS = 1000        # OpenRouter 는 수백 종이다 — 화면이 검색 픽커라 목록이 길어도 된다(D115)


def presets() -> list[dict[str, Any]]:
    return [{"id": pid, **p} for pid, p in PROVIDERS.items()]


# 클라우드 제공자의 `/models` 에 섞여 나오는 비-에이전트 모델(이미지 · 음성 · 전사 · 실시간 · 구 완결 모델 등) 접두/조각(모델 이름 리터럴 금지 규칙 준수).
_CLOUD_NON_AGENT_VISION_PATTERNS = ("dall-e", "-imagine", "imagine-", "sora-", "veo-")
_CLOUD_NON_AGENT_OTHER_PATTERNS = ("transcribe", "realtime", "babbage-", "davinci-", "lyria")
_CLOUD_NON_AGENT_EXACT = frozenset({"aqa", "tts"})
_NON_AGENT_MODES_EMBED = frozenset({"embedding", "embeddings", "rerank"})
_NON_AGENT_MODES_VISION = frozenset({"image", "image_generation", "video"})
_NON_AGENT_MODES_STT = frozenset({"stt", "transcription", "audio_transcription"})
_NON_AGENT_MODES_OTHER = frozenset({"audio", "audio_speech", "tts", "speech", "moderation"})


def _norm_modality_set(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {str(item).strip().lower() for item in value if isinstance(item, str) and str(item).strip()}


def _split_modality_arrow(value: Any) -> tuple[set[str], set[str]]:
    if not isinstance(value, str) or "->" not in value:
        return set(), set()
    lhs, rhs = value.lower().split("->", 1)
    in_mods = {tok.strip() for tok in lhs.replace(",", "+").split("+") if tok.strip()}
    out_mods = {tok.strip() for tok in rhs.replace(",", "+").split("+") if tok.strip()}
    return in_mods, out_mods


def _extract_model_rows(obj: Any) -> Optional[list[Any]]:
    """OpenAI 호환(`{"data": [...]}`), 네이티브(`{"models": [...]}`), 배열(`[...]`) 목록을 안전하게 꺼낸다."""
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        if "data" in obj:
            data = obj.get("data")
            return data if isinstance(data, list) else None
        if "models" in obj:
            models = obj.get("models")
            return models if isinstance(models, list) else None
    return None


def _cloud_non_agent_role(model_id: str, row: Optional[dict[str, Any]] = None) -> Optional[str]:
    """클라우드 모델의 구조화 모달리티/생성 메타데이터와 이름 규칙으로 비-에이전트 역할을 판별한다."""
    explicit_text_only_output = False
    if isinstance(row, dict):
        for field in ("mode", "type"):
            kind = str(row.get(field) or "").strip().lower()
            if kind in _NON_AGENT_MODES_EMBED:
                return local_models.ROLE_EMBEDDING
            if kind in _NON_AGENT_MODES_VISION:
                return local_models.ROLE_VISION
            if kind in _NON_AGENT_MODES_STT:
                return local_models.ROLE_STT
            if kind in _NON_AGENT_MODES_OTHER:
                return local_models.ROLE_OTHER

        arch = row.get("architecture") if isinstance(row.get("architecture"), dict) else {}
        in_mods = _norm_modality_set(row.get("input_modalities")) or _norm_modality_set(arch.get("input_modalities"))
        out_mods = _norm_modality_set(row.get("output_modalities")) or _norm_modality_set(arch.get("output_modalities"))
        modality_raw = (arch.get("modality") if isinstance(arch.get("modality"), str) and arch.get("modality").strip()
                        else row.get("modality"))
        arrow_in, arrow_out = _split_modality_arrow(modality_raw)
        if not in_mods:
            in_mods = arrow_in
        if not out_mods:
            out_mods = arrow_out
        if out_mods and "text" not in out_mods:
            if "embedding" in out_mods or "embeddings" in out_mods:
                return local_models.ROLE_EMBEDDING
            if "image" in out_mods or "video" in out_mods:
                return local_models.ROLE_VISION
            return local_models.ROLE_OTHER
        if in_mods and "text" not in in_mods:
            if "audio" in in_mods:
                return local_models.ROLE_STT
            if "image" in in_mods:
                return local_models.ROLE_VISION
            return local_models.ROLE_OTHER
        if out_mods == {"text"}:
            explicit_text_only_output = True

        gen_methods = row.get("supportedGenerationMethods") or row.get("supported_generation_methods")
        if isinstance(gen_methods, list) and gen_methods:
            methods = {str(m).strip().lower() for m in gen_methods if isinstance(m, str) and str(m).strip()}
            if methods and "generatecontent" not in methods:
                if any("embed" in m for m in methods):
                    return local_models.ROLE_EMBEDDING
                return local_models.ROLE_OTHER

    low = model_id.strip().lower()
    if low in _CLOUD_NON_AGENT_EXACT:
        return local_models.ROLE_OTHER
    tail = low.rsplit("/", 1)[-1]
    if tail in _CLOUD_NON_AGENT_EXACT:
        return local_models.ROLE_OTHER
    if tail.startswith("tts-") or "-tts-" in tail or tail.endswith("-tts"):
        return local_models.ROLE_OTHER
    if tail.startswith("audio-") or "-audio-" in tail or tail.endswith("-audio"):
        return local_models.ROLE_OTHER
    if not explicit_text_only_output and "-image" in tail:
        return local_models.ROLE_VISION
    if any(pat in tail for pat in _CLOUD_NON_AGENT_VISION_PATTERNS):
        return local_models.ROLE_VISION
    if any(pat in tail for pat in _CLOUD_NON_AGENT_OTHER_PATTERNS):
        return local_models.ROLE_OTHER
    return None


def _filter_by_role(
    details: list[dict[str, Any]],
    role: Optional[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    want = (role or "").strip().lower()
    if want == local_models.ROLE_AGENT:
        kept = [d for d in details if d.get("agent_capable")]
        excluded = [d for d in details if not d.get("agent_capable")]
        return kept, excluded
    if want in local_models.KNOWN_ROLES:
        kept = [d for d in details if d.get("role") == want]
        excluded = [d for d in details if d.get("role") != want]
        return kept, excluded
    return details, [d for d in details if not d.get("agent_capable")]


def list_models(provider_id: str, *, base_url: Optional[str] = None, role: Optional[str] = None,
                verify_key: bool = False,
                transport: Optional[httpx.BaseTransport] = None,
                timeout: float = 10.0) -> dict[str, Any]:
    """`{"ok", "models": [id…], "error"}`. 모르는 provider 는 KeyError, `base_url` 이 잘못됐거나 덮어쓰기를 안 받는 프리셋이면·키 env 가 비어 있으면
    ValueError(라우트가 404·400 으로 옮긴다). 키는 프리셋의 env 이름으로만, 프리셋 호스트로만 — 응답에는 없다. `local`·`lmstudio`·`llamacpp`·`vllm`·`custom` 은
    `_guarded_get` 을 지나 검사한 주소로만 나가고, 막힌 주소도 ValueError 다(S-20).
    `verify_key=True` 이고 제공자의 `/models` 가 잘못된 키에도 200 을 내는 경우(OpenRouter)에는 같은 고정 호스트의 `/key` 로 키를 먼저 확인한다(과금 0).
    로컬 프리셋이거나 `role` 이 주어지면 모델 역할 분류(`model_details` · `excluded_non_agent`)를 함께 돌려준다."""
    httpx = _httpx()
    preset = PROVIDERS.get(provider_id) or EXTRA_KEY_PROVIDERS.get(provider_id)
    if preset is None:
        raise KeyError(provider_id)                       # KeyError → 404
    if base_url is not None and base_url.strip():
        if not preset["allow_base_url"]:
            raise ValueError(f"provider '{provider_id}' does not take a custom base_url — its host is fixed so the key never leaves it")
        url = base_url.strip().rstrip("/")
    else:
        url = (preset.get("base_url") or "").rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")
    loopback_only = provider_id in LOOPBACK_PROVIDERS
    if loopback_only:
        # 로컬 프리셋은 이름 그대로 이 기계만 — 키 없는 GET 이라도 내부망 프로브 표면을 열어 두지 않는다(설계 회차 2)
        host = (urlparse(url).hostname or "").lower()
        if host not in LOCAL_HOSTS:
            raise ValueError(f"provider '{provider_id}' only takes a loopback base_url (127.0.0.1, localhost, ::1)")
    key_env = preset.get("api_key_env")                   # 요청에서는 받지 않는다
    key = ""
    if key_env:
        load_env()
        key = os.environ.get(key_env, "")
        if not key:
            raise ValueError(f"API key env {key_env} is not set — save the key first")
    fmt = preset.get("format") or "openai_compat"
    headers = ({"anthropic-version": ANTHROPIC_VERSION, "x-api-key": key} if fmt == "anthropic"
               else ({"Authorization": f"Bearer {key}"} if key else {}))

    try:
        if preset["allow_base_url"]:
            # 주소를 요청이 정하는 프리셋(키 없음) — 검사한 주소로만 나간다(S-20)
            resp = _guarded_get(f"{url}/models", headers=headers, timeout=timeout, transport=transport,
                                loopback_only=loopback_only)
        else:
            with httpx.Client(timeout=httpx.Timeout(timeout), transport=transport, follow_redirects=False) as client:
                key_check_path = _KEY_CHECK_PATH.get(provider_id) if verify_key else None
                if key_check_path:
                    key_resp = client.get(f"{url}{key_check_path}", headers=headers)
                    if key_resp.status_code != 200:
                        return {"ok": False, "models": [], "error": f"api {key_resp.status_code}"}
                resp = client.get(f"{url}/models", headers=headers)
    except httpx.InvalidURL:
        raise ValueError("base_url is not a valid URL") from None
    except httpx.TimeoutException:
        return {"ok": False, "models": [], "error": "timeout"}
    except httpx.HTTPError:
        return {"ok": False, "models": [], "error": "api connection failed"}
    if resp.status_code != 200:
        if resp.status_code in _INVALID_KEY_STATUSES.get(provider_id, frozenset()):
            return {"ok": False, "models": [], "error": "api 401"}
        return {"ok": False, "models": [], "error": f"api {resp.status_code}"}      # 상류 본문은 싣지 않는다 — 401 본문에 부분 키가 온다
    try:
        obj = resp.json()
    except ValueError:
        return {"ok": False, "models": [], "error": "api response parse failed"}
    if provider_id == "vllm" and urlparse(url).port == 8000:
        if not isinstance(obj, dict) or obj.get("object") != "list" or not isinstance(obj.get("data"), list):
            return {"ok": False, "models": [], "model_details": [], "excluded_non_agent": [], "error": "api: not an OpenAI-compatible vLLM server"}
    rows = _extract_model_rows(obj)
    if rows is None:
        return {"ok": False, "models": [], "error": "api response parse failed"}
    prefix = _MODEL_ID_PREFIX.get(provider_id, "")
    row_by_id: dict[str, dict[str, Any]] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        raw_id = r.get("id") if r.get("id") is not None else r.get("name")
        if not isinstance(raw_id, (str, int)) or isinstance(raw_id, bool):
            continue
        mid = str(raw_id).strip()
        if prefix and mid.startswith(prefix):
            mid = mid[len(prefix):].strip()
        if mid:
            row_by_id.setdefault(mid, r)
    all_ids = sorted(row_by_id)
    if not loopback_only and not (role or "").strip():
        capped = all_ids[:MAX_MODELS]
        return {"ok": bool(capped), "models": capped, "error": None if capped else "api: empty model list"}

    if provider_id == "local" and transport is None and all_ids:
        details = local_models.enrich_ollama_details(url, all_ids[:MAX_MODELS], timeout=min(timeout, 2.0))
    else:
        server_kind = "ollama" if provider_id == "local" else provider_id
        details = []
        for mid in all_ids:
            row = row_by_id[mid]
            detail = local_models._build_detail(
                mid,
                server_kind=server_kind,
                base_url=url,
                capabilities=[str(c) for c in (row.get("capabilities") or []) if isinstance(c, str)]
                if isinstance(row.get("capabilities"), list) else [],
            )
            if not loopback_only and detail.get("agent_capable"):
                non_agent_role = _cloud_non_agent_role(mid, row)
                if non_agent_role is not None:
                    detail = {
                        **detail,
                        "role": non_agent_role,
                        "agent_capable": False,
                        "slot_hint": local_models.slot_hint_for_role(non_agent_role),
                    }
            details.append(detail)
    kept, excluded = _filter_by_role(details, role)
    kept_ids = [str(d["id"]) for d in kept][:MAX_MODELS]
    err_msg = None if kept_ids else ("api: no agent-capable models found" if (role or "").strip().lower() == local_models.ROLE_AGENT and excluded else "api: empty model list")
    return {
        "ok": bool(kept_ids),
        "models": kept_ids,
        "model_details": kept[:MAX_MODELS],
        "excluded_non_agent": excluded,
        "error": err_msg,
    }


@router.get("/registry/local-models/discover")
def discover_local_models(labs_url: Optional[str] = None):
    """이 PC 의 로컬 모델 서버(Ollama · LM Studio · llama.cpp · vLLM · Labs)와 모델을 역할별로 탐지한다(루프백 전용 · 과금 0)."""
    try:
        return local_models.discover_local_servers(labs_url=labs_url)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/registry/providers")
def registry_providers():
    """프리셋 목록 — 라벨 · base_url · 키 env **이름** · format · base_url 덮어쓰기 가능 여부. 값은 없다."""
    return {"providers": presets()}


@router.get("/registry/providers/{provider_id}/models")
def provider_models(provider_id: str, base_url: Optional[str] = None, role: Optional[str] = None, verify_key: bool = False):
    """모델 목록 프록시(과금 0). 404 모르는 provider · 400 base_url·키 env 문제. 세그먼트 넷이지만 둘째가 리터럴 `providers` 라
    `/registry/roster/{agent_id}/models` 와 가림 짝이 없다."""
    try:
        return list_models(provider_id, base_url=base_url, role=role, verify_key=verify_key)
    except KeyError:
        raise HTTPException(404, f"Unknown provider '{provider_id}'")
    except ValueError as e:
        raise HTTPException(400, str(e))
