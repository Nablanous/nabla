"""로컬 모델 서버 탐지 · 역할 분류 · Nabla Labs 엔드포인트 수용(Core 공용 모듈).

에이전트용 모델(`agent`)과 비-에이전트 특수/도구형 모델(`utility_text` · `embedding` · `stt` · `ocr_parsing` · `vision` · `other`)을
같은 스키마로 판별해, 임베딩·음성인식·OCR·비전 전용 모델이 에이전트 픽커에 섞이지 않게 거르고 제자리(Memory Embeddings · Voice/STT ·
Text Generators · 도구 슬롯)로 안내한다.

보안 경계:
- 자동 탐지와 로컬 모델 메타데이터 조회는 **루프백 주소(`127.0.0.1` · `localhost` · `::1`)만** 허용한다.
- 포트 `:8000` 은 Nabla 백엔드 자신이 쓰고 있으므로 vLLM 판정 시 반드시 `GET /v1/models` 의 OpenAI 목록 응답(`object == "list"`)을 확인해
  자기 자신을 vLLM 으로 오인하지 않는다.
- 비밀·자격증명은 읽지 않으며 로컬 프로브에는 어떤 인증 헤더도 싣지 않는다.
"""
from __future__ import annotations

import ipaddress
import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from backend import labs_descriptor

ROLE_AGENT = "agent"
ROLE_UTILITY_TEXT = "utility_text"
ROLE_EMBEDDING = "embedding"
ROLE_STT = "stt"
ROLE_OCR_PARSING = "ocr_parsing"
ROLE_VISION = "vision"
ROLE_OTHER = "other"

KNOWN_ROLES = frozenset({
    ROLE_AGENT,
    ROLE_UTILITY_TEXT,
    ROLE_EMBEDDING,
    ROLE_STT,
    ROLE_OCR_PARSING,
    ROLE_VISION,
    ROLE_OTHER,
})

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
LOCAL_REASONING_EFFORTS: tuple[str, ...] = ("none", "low", "medium", "high")

# 비-에이전트 특수 모델의 권장 연결 슬롯 표지(UI 안내 · 원클릭 연결에 사용)
SLOT_HINTS: dict[str, str] = {
    ROLE_AGENT: "agent",
    ROLE_UTILITY_TEXT: "text_generators",
    ROLE_EMBEDDING: "memory_embeddings",
    ROLE_STT: "voice_stt",
    ROLE_OCR_PARSING: "tool_ocr",
    ROLE_VISION: "tool_vision",
    ROLE_OTHER: "other",
}

# 기본 로컬 탐지 대상(전부 루프백 고정)
DEFAULT_OLLAMA_ROOT = "http://127.0.0.1:11434"
DEFAULT_LMSTUDIO_URL = "http://127.0.0.1:1234/v1"
DEFAULT_LLAMACPP_URL = "http://127.0.0.1:8080/v1"
# llama-server 의 기본 포트가 9931 로 바뀌었다(b13604 `--help`, 2026-12-23). 옛 판은 8080 이라 둘 다 묻는다
LLAMACPP_URLS: tuple[str, ...] = (DEFAULT_LLAMACPP_URL, "http://127.0.0.1:9931/v1")
DEFAULT_VLLM_URL = "http://127.0.0.1:8000/v1"
DEFAULT_LABS_PORT = 47600


def _labs_root() -> str:
    """이 판의 Labs 주소. 데스크톱 셸이 판마다 다른 포트를 싣는다(`desktop/src/env.js` 의 labsEnv). Labs 를 띄우는 쪽(`backend/labs_service.py`)도 같은 값을 읽는다."""
    port = os.environ.get("NABLA_LABS_PORT", "")
    good = re.fullmatch(r"[1-9][0-9]{0,4}", port) and int(port) <= 65535
    return f"http://127.0.0.1:{port if good else DEFAULT_LABS_PORT}"


DEFAULT_LABS_ROOT = _labs_root()
KNOWN_ADDRESSES = frozenset({f"{DEFAULT_OLLAMA_ROOT}/v1", DEFAULT_LMSTUDIO_URL, *LLAMACPP_URLS, DEFAULT_VLLM_URL,
                              f"{DEFAULT_LABS_ROOT}/published/v1/endpoints"})
SERVER_LABELS: dict[str, str] = {"ollama": "Ollama", "lmstudio": "LM Studio", "llamacpp": "llama.cpp", "vllm": "vLLM", "labs": "Labs"}
#: 고른 로컬 모델을 적어 두는 이름 `<서버>:<모델>`(발견 목록의 `ref`). 서버는 정해진 주소(`KNOWN_ADDRESSES`)의 것이다. Labs 는 `labs:ep_<id>` 로
#: 판 번호 없이 적어 판이 올라가도 같은 모델이다(`find_model`)
MODEL_REF = re.compile(r"(ollama|lmstudio|llamacpp|vllm|labs):([^\x00-\x1f\x7f]{1,300})")
LABS_UNREADABLE = "Nabla couldn't read the models in Labs."
LABS_TIMEOUT = "Labs didn't respond in time."
#: Labs 는 켜 둔 모델만 싣고, 켜 둔 것이 없으면 쉰다 - 끈 것인지 지운 것인지, Labs 가 쉬는지는 사람이 할 일을 바꾸지 않는다
LABS_OFF = "This model isn't turned on in Labs. Turn it on there, or choose another one."
# Labs 의 모델 이름은 `<alias>@r<판>` 이다(계약의 `model_name`, 판 번호는 1~9자리)
_LABS_MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}@r[1-9][0-9]{0,8}")
# Labs 계약 서빙/발행 경로 - 일반 로컬 OpenAI 호환 서버의 `/serve/...` 경로와 구분한다(D720)
_LABS_SERVE_PATH = re.compile(r"/serve/(ep_[0-9a-f]{16})@r[1-9][0-9]{0,8}/v1")
_LABS_PUBLISHED_PATH = re.compile(r"/published/v1/endpoints(?:/ep_[0-9a-f]{16})?")
# Chat 이 Labs 모델을 부르는 이름 - `labs:ep_<id>@r<판>` 이고 판 없는 `ep_<id>` 는 지금 판이다
_LABS_CHAT_NAME = re.compile(r"(?:labs:)?(ep_[0-9a-f]{16})(?:@r[1-9][0-9]{0,8})?")

REMOTE_POLICY_NOTE = "Models on this computer are free to use."

# 모델 이름 기반 보조 분류 패턴(벤더 프론티어 모델 리터럴 금지 규칙 준수)
_EMBED_PATTERNS = (
    "embed", "bge-", "bge_", "e5-", "e5_", "gte-", "gte_", "snowflake-arctic-embed",
    "mxbai-embed", "nomic-embed", "minilm", "rerank", "bge-reranker", "jina-reranker",
)
_STT_PATTERNS = (
    "whisper", "faster-whisper", "parakeet", "sensevoice", "wav2vec", "hubert",
    "canary-", "moonshine", "distil-whisper", "asr",
)
_OCR_PATTERNS = (
    "ocr", "docling", "nougat", "surya", "pix2tex", "trocr", "olmocr", "got-ocr",
    "dots-ocr", "marker-pdf", "layoutlm", "donut-",
)
_VISION_ONLY_PATTERNS = (
    "clip-", "siglip", "eva-clip", "dino", "sam-", "sam2", "yolo", "florence",
    "stable-diffusion", "sdxl", "flux-", "flux.", "imagen", "kandinsky",
)
_TTS_PATTERNS = (
    "kokoro", "piper-", "bark-", "chatterbox", "f5-tts", "xtts", "orpheus-tts", "cosyvoice",
)
_UTILITY_NAME_PATTERNS = (
    "guard", "shield", "moderation", "classifier", "summarizer", "title-gen", "commit-gen",
)
_PARAM_BILLIONS_RE = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*([bm])")


def parse_url(url: str):
    """`urlparse` · `httpx.URL` · 라벨 길이/빈 라벨/`xn--` 검증을 거쳐 유효한 http(s) URL 만 돌려준다."""
    text = str(url or "").strip()
    if not text or re.search(r"[\s\x00-\x1f\x7f]", text):
        return None
    try:
        parsed = urlparse(text)
        _ = parsed.port
        hu = httpx.URL(text)
        _ = hu.host
        ascii_host = hu.raw_host.decode("ascii")
    except (httpx.InvalidURL, ValueError, UnicodeError):
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or not ascii_host:
        return None
    try:
        ipaddress.ip_address(ascii_host)
        return parsed
    except ValueError:
        pass
    trimmed = ascii_host[:-1] if ascii_host.endswith(".") else ascii_host
    if not trimmed or len(trimmed) > 253:
        return None
    labels = trimmed.split(".")
    if any(not label or len(label) > 63 or label.lower() == "xn--" for label in labels):
        return None
    return parsed


def ipv4_loopback_url(url: str) -> str:
    """`localhost` 를 `127.0.0.1` 로 바꾼 주소 - 로컬 서버(Ollama · LM Studio …)는 기본으로 IPv4 에만 붙는데 httpx 는 `localhost` 를
    `::1` 부터 부르고, Windows 는 닫힌 IPv6 루프백을 거절하는 데 2초쯤 쓴다. 루프백 안에서만 바꾸므로 경계(`is_loopback_url`)는 그대로다."""
    raw = str(url or "").strip()
    parsed = parse_url(raw)
    if parsed is None or (parsed.hostname or "").lower() != "localhost":
        return raw
    netloc = "127.0.0.1" + (f":{parsed.port}" if parsed.port is not None else "")
    return parsed._replace(netloc=netloc).geturl()


def _not_listening(url: str, *, transport: Optional[httpx.BaseTransport]) -> Optional[str]:
    """그 루프백 포트에 아무도 없으면 까닭, 있으면(또는 시험의 가짜 전송로면) None. 묻기 전에 잰다 - Windows 의 HTTP 클라이언트는 닫힌 포트에서 제한
    시간을 다 쓰는데(`backend/loopback_ports.py`), 대개의 PC 에서 로컬 서버 다섯은 거의 다 꺼져 있다."""
    if transport is not None:
        return None
    parsed = parse_url(url)
    if parsed is None:
        return "invalid endpoint URL"
    from backend import loopback_ports

    port = loopback_ports.port_of(parsed.port, parsed.scheme)
    return f"Nothing is listening on port {port}" if loopback_ports.nobody_listens(parsed.hostname or "", port) else None


def is_loopback_url(url: str) -> bool:
    """`url` 이 http/https 루프백(`127.0.0.1` · `localhost` · `::1` · `127.x.x.x`) 주소인가."""
    raw = str(url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return False
    parsed = parse_url(raw)
    if parsed is None:
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    if host in LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def in_ollama_cloud(model: Any) -> bool:
    """Ollama 가 자기 서버에서 돌리는 모델의 이름인가 - 이 PC 의 주소로 내놓지만 보내는 글은 Ollama 로 간다. 그런 이름은 `cloud` 로 끝난다."""
    return str(model or "").partition("@")[0].lower().endswith("cloud")


def model_runs_here(model: Any, *, labs_url: str = DEFAULT_LABS_ROOT, transport: Optional[httpx.BaseTransport] = None) -> bool:
    """이 PC 의 모델 서버가 이 이름으로 내놓는 모델이 정말 이 PC 에서 도는가 - 그러면 보내는 글이 이 PC 를 떠나지 않는다.

    Labs 의 모델은 다른 컴퓨터에서 돌아도 이 PC 의 주소로 오고, 사람이 언제든 옮긴다(D811). 그래서 부를 때마다 Labs 에 묻고 답이 없으면 이 PC 밖으로 읽는다."""
    endpoint = endpoint_id_of(str(model or ""))
    if endpoint is None:
        return not in_ollama_cloud(model)
    try:
        return find_model(f"labs:{endpoint}", labs_url=labs_url, timeout=2.0, transport=transport)["locality"] == "local"
    except LocalModelError:
        return False


def runs_here(entry: Any, model: Optional[str] = None, *, transport: Optional[httpx.BaseTransport] = None) -> bool:
    """이 모델 행(`model` 은 노드가 고른 이름)이 열쇠 없이 이 PC 에서 도는가. Labs 의 모델이면 Labs 에 묻는다(`model_runs_here`)."""
    api = entry.get("api") if isinstance(entry, dict) and entry.get("interface") == "api" else None
    if not isinstance(api, dict) or api.get("api_key_env") or not is_loopback_url(api.get("base_url") or ""):
        return False
    url = api["base_url"]
    return model_runs_here(labs_endpoint_of(url) or model or api.get("model") or entry.get("id"), labs_url=url, transport=transport)


def server_label(base_url: str) -> str:
    """이 주소에서 도는 모델 서버의 이름. 정해진 주소(`KNOWN_ADDRESSES`)가 아니면 `The model server` 다."""
    url = ipv4_loopback_url(base_url).rstrip("/")
    kinds = {f"{DEFAULT_OLLAMA_ROOT}/v1": "ollama", DEFAULT_LMSTUDIO_URL: "lmstudio", **dict.fromkeys(LLAMACPP_URLS, "llamacpp"), DEFAULT_VLLM_URL: "vllm"}
    return SERVER_LABELS.get("labs" if is_labs_endpoint_url(url) else kinds.get(url, ""), "The model server")


def slot_hint_for_role(role: str) -> str:
    return SLOT_HINTS.get(role, "other")


def is_agent_role(role: str) -> bool:
    return role == ROLE_AGENT


def _parse_param_billions(param_size: Optional[str]) -> Optional[float]:
    if not param_size:
        return None
    m = _PARAM_BILLIONS_RE.search(str(param_size))
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    return val / 1000.0 if unit == "m" else val


def classify_model_role(
    model_id: str,
    *,
    capabilities: Optional[list[str] | set[str] | tuple[str, ...]] = None,
    family: Optional[str] = None,
    pipeline_tag: Optional[str] = None,
    parameter_size: Optional[str] = None,
    descriptor_caps: Optional[dict[str, Any]] = None,
) -> str:
    """모델 이름 · 런타임 능력 · HF pipeline_tag · Labs descriptor capabilities 로 역할을 판별한다."""
    if isinstance(descriptor_caps, dict):
        explicit = str(descriptor_caps.get("role") or "").strip().lower()
        if explicit in KNOWN_ROLES:
            return explicit
        if descriptor_caps.get("embedding") is True and not descriptor_caps.get("tool_calling"):
            return ROLE_EMBEDDING

    pipe = str(pipeline_tag or "").strip().lower()
    if pipe in ("feature-extraction", "sentence-similarity"):
        return ROLE_EMBEDDING
    if pipe in ("automatic-speech-recognition", "audio-classification"):
        return ROLE_STT
    if pipe in ("document-question-answering", "image-to-text"):
        return ROLE_OCR_PARSING
    if pipe in (
        "text-to-image", "image-classification", "object-detection", "image-segmentation",
        "zero-shot-image-classification", "depth-estimation", "image-feature-extraction",
    ):
        return ROLE_VISION
    if pipe in ("text-to-speech", "text-to-audio"):
        return ROLE_OTHER

    caps = {str(c).strip().lower() for c in (capabilities or []) if str(c).strip()}
    if "embedding" in caps and "completion" not in caps:
        return ROLE_EMBEDDING

    hay = f"{model_id} {family or ''}".lower()
    if any(tok in hay for tok in _EMBED_PATTERNS):
        return ROLE_EMBEDDING
    if any(tok in hay for tok in _STT_PATTERNS):
        return ROLE_STT
    if any(tok in hay for tok in _OCR_PATTERNS):
        return ROLE_OCR_PARSING
    if any(tok in hay for tok in _VISION_ONLY_PATTERNS):
        return ROLE_VISION
    if any(tok in hay for tok in _TTS_PATTERNS):
        return ROLE_OTHER

    if caps:
        if "tools" in caps or "thinking" in caps:
            return ROLE_AGENT
        if "completion" in caps:
            billions = _parse_param_billions(parameter_size)
            if any(tok in hay for tok in _UTILITY_NAME_PATTERNS):
                return ROLE_UTILITY_TEXT
            if billions is not None and billions <= 2.0:
                return ROLE_UTILITY_TEXT
            return ROLE_AGENT
        if "vision" in caps:
            return ROLE_VISION

    if any(tok in hay for tok in _UTILITY_NAME_PATTERNS):
        return ROLE_UTILITY_TEXT

    return ROLE_AGENT


def normalize_ollama_root(base_url: str) -> str:
    """`http://127.0.0.1:11434/v1` · `http://127.0.0.1:11434` → `http://127.0.0.1:11434`."""
    raw = str(base_url or "").strip().rstrip("/")
    if raw.endswith("/v1"):
        return raw[:-3]
    return raw


def normalize_labs_root(base_url: str) -> str:
    """Labs 주소(`/published/v1/endpoints` · `/serve/...` 포함) → Labs 루트 origin."""
    raw = str(base_url or "").strip().rstrip("/")
    u = parse_url(raw)
    if u is not None and u.scheme in ("http", "https") and u.netloc:
        return f"{u.scheme}://{u.netloc}"
    return raw


def labs_endpoint_of(base_url: str) -> Optional[str]:
    """Nabla Labs 계약 서빙 경로(`/serve/ep_<hex16>@r<1..9자리>/v1`)의 endpoint id. 그 경로가 아니면 None."""
    parsed = parse_url(base_url)
    match = _LABS_SERVE_PATH.fullmatch((parsed.path or "").rstrip("/")) if parsed is not None else None
    return match.group(1) if match else None


def is_labs_serve_url(base_url: str) -> bool:
    """주소가 Nabla Labs 계약 서빙 경로인가."""
    return labs_endpoint_of(base_url) is not None


def endpoint_id_of(name: str) -> Optional[str]:
    """Chat 이 부르는 모델 이름이 가리키는 Labs endpoint. Labs 모델의 이름이 아니면 None."""
    match = _LABS_CHAT_NAME.fullmatch(name)
    return match.group(1) if match else None


def is_labs_endpoint_url(base_url: str) -> bool:
    """주소가 Nabla Labs 계약 서빙 경로(`/serve/ep_<id>@r<rev>/v1`) 또는 발행 경로(`/published/v1/endpoints`)인가."""
    parsed = parse_url(base_url)
    if parsed is None:
        return False
    path = (parsed.path or "").rstrip("/")
    return _LABS_SERVE_PATH.fullmatch(path) is not None or _LABS_PUBLISHED_PATH.fullmatch(path) is not None


def _extract_context_length(model_info: Any) -> Optional[int]:
    if not isinstance(model_info, dict):
        return None
    for k, v in model_info.items():
        if str(k).endswith(".context_length") and isinstance(v, int) and v > 0:
            return v
    return None


def _build_detail(
    model_id: str,
    *,
    server_kind: str,
    base_url: str,
    capabilities: Optional[list[str]] = None,
    family: Optional[str] = None,
    parameter_size: Optional[str] = None,
    quantization: Optional[str] = None,
    context_length: Optional[int] = None,
    descriptor_caps: Optional[dict[str, Any]] = None,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    caps = sorted({str(c).strip().lower() for c in (capabilities or []) if str(c).strip()})
    role = classify_model_role(
        model_id,
        capabilities=caps,
        family=family,
        parameter_size=parameter_size,
        descriptor_caps=descriptor_caps,
    )
    has_thinking = "thinking" in caps or bool((descriptor_caps or {}).get("thinking"))
    has_tools = "tools" in caps or bool((descriptor_caps or {}).get("tool_calling"))
    has_vision = "vision" in caps or bool((descriptor_caps or {}).get("vision"))
    efforts = list(LOCAL_REASONING_EFFORTS) if (role == ROLE_AGENT and has_thinking) else []
    detail: dict[str, Any] = {
        "id": model_id,
        "role": role,
        "agent_capable": is_agent_role(role),
        "slot_hint": slot_hint_for_role(role),
        "capabilities": caps,
        "supports_tools": has_tools,
        "supports_thinking": has_thinking,
        "supports_vision": has_vision,
        "efforts": efforts,
        "server_kind": server_kind,
        "base_url": base_url,
    }
    if family:
        detail["family"] = family
    if parameter_size:
        detail["parameter_size"] = parameter_size
    if quantization:
        detail["quantization"] = quantization
    if context_length:
        detail["context_length"] = context_length
    if extra:
        detail.update(extra)
    return detail


def _ollama_show(
    client: httpx.Client,
    root: str,
    model_id: str,
) -> tuple[list[str], Optional[str], Optional[str], Optional[str], Optional[int]]:
    try:
        resp = client.post(f"{root}/api/show", json={"name": model_id})
        if resp.status_code != 200:
            return [], None, None, None, None
        doc = resp.json()
    except (httpx.HTTPError, ValueError):
        return [], None, None, None, None
    if not isinstance(doc, dict):
        return [], None, None, None, None
    caps = [str(c).strip().lower() for c in (doc.get("capabilities") or []) if isinstance(c, str) and c.strip()]
    details = doc.get("details") if isinstance(doc.get("details"), dict) else {}
    family = str(details.get("family") or "").strip() or None
    param_size = str(details.get("parameter_size") or "").strip() or None
    quant = str(details.get("quantization_level") or "").strip() or None
    ctx = _extract_context_length(doc.get("model_info"))
    return caps, family, param_size, quant, ctx


def _ollama_shows(client: httpx.Client, root: str, model_ids: list[str]) -> list[tuple]:
    """여러 모델의 `/api/show` 를 함께 묻고 물은 차례로 돌려준다 - 모델이 많은 PC 에서 하나씩 기다리지 않는다."""
    if len(model_ids) < 2:
        return [_ollama_show(client, root, mid) for mid in model_ids]
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="nabla-ollama-show") as pool:
        return list(pool.map(lambda mid: _ollama_show(client, root, mid), model_ids))


def enrich_ollama_details(
    base_url: str,
    model_ids: list[str],
    *,
    timeout: float = 2.0,
    transport: Optional[httpx.BaseTransport] = None,
    max_show: int = 32,
) -> list[dict[str, Any]]:
    """루프백 Ollama 서버에서 `/api/show` 로 모델별 능력·역할을 보강한다(실패 시 이름 기반 분류로 폴백)."""
    root = normalize_ollama_root(base_url)
    v1_url = f"{root}/v1"
    if not is_loopback_url(root):
        return [_build_detail(mid, server_kind="ollama", base_url=v1_url) for mid in model_ids]
    out: list[dict[str, Any]] = []
    from backend import loopback_peer

    with httpx.Client(timeout=httpx.Timeout(timeout), transport=transport, follow_redirects=False, trust_env=False,
                      verify=loopback_peer.verify_for_url(root, trust_env=False)) as client:
        shown = _ollama_shows(client, root, model_ids[:max_show])
        for idx, mid in enumerate(model_ids):
            caps, family, param_size, quant, ctx = shown[idx] if idx < len(shown) else ([], None, None, None, None)
            out.append(_build_detail(
                mid,
                server_kind="ollama",
                base_url=v1_url,
                capabilities=caps,
                family=family,
                parameter_size=param_size,
                quantization=quant,
                context_length=ctx,
                extra={"ollama_root": root},
            ))
    return out


def _probe_failure(exc: Exception) -> str:
    """요청 주소나 응답 원문 없이 모델 목록을 읽지 못한 단계를 알린다."""
    if isinstance(exc, httpx.TimeoutException):
        return "The local model server didn't respond in time."
    if isinstance(exc, httpx.ConnectError):
        return "Nabla couldn't connect to the local model server."
    return "Nabla couldn't read the list of local models."


def probe_ollama_models(
    base_url: str = DEFAULT_OLLAMA_ROOT,
    *,
    timeout: float = 2.0,
    transport: Optional[httpx.BaseTransport] = None,
    show_only: Optional[str] = None,
) -> tuple[bool, list[dict[str, Any]], Optional[str]]:
    """루프백 Ollama 의 `/api/tags` + `/api/show` 로 설치된 모델과 역할을 읽는다. `show_only` 가 있으면 그 이름의 모델만 `/api/show` 로 보강한다
    (설치 확인 한 번이 모델 수만큼 묻지 않게 - 나머지는 이름 기반 분류다)."""
    root = normalize_ollama_root(base_url)
    if not is_loopback_url(root):
        return False, [], "Ollama probe only allows loopback URLs"
    if (closed := _not_listening(root, transport=transport)) is not None:
        return False, [], closed
    v1_url = f"{root}/v1"
    try:
        from backend import loopback_peer

        with httpx.Client(timeout=httpx.Timeout(timeout), transport=transport, follow_redirects=False, trust_env=False,
                          verify=loopback_peer.verify_for_url(root, trust_env=False)) as client:
            resp = client.get(f"{root}/api/tags")
            if resp.status_code != 200:
                return False, [], f"api {resp.status_code}"
            obj = resp.json()
            if not isinstance(obj, dict) or not isinstance(obj.get("models"), list):
                return False, [], "not an Ollama /api/tags response"
            models: list[dict[str, Any]] = []
            named = [(idx, mid, row) for idx, row in enumerate(obj["models"]) if isinstance(row, dict)
                     and (mid := str(row.get("name") or row.get("model") or "").strip())]
            asked = [(idx, mid) for idx, mid, _row in named
                     if idx < 32 and (show_only is None or _match_model_name(show_only, mid, ollama=True))]
            shown = {idx: got for (idx, _mid), got in zip(asked, _ollama_shows(client, root, [mid for _idx, mid in asked]))}
            for idx, mid, row in named:
                details = row.get("details") if isinstance(row.get("details"), dict) else {}
                family = str(details.get("family") or "").strip() or None
                param_size = str(details.get("parameter_size") or "").strip() or None
                quant = str(details.get("quantization_level") or "").strip() or None
                caps: list[str] = []
                ctx: Optional[int] = None
                if idx in shown:
                    s_caps, s_fam, s_param, s_quant, s_ctx = shown[idx]
                    caps = s_caps
                    family = s_fam or family
                    param_size = s_param or param_size
                    quant = s_quant or quant
                    ctx = s_ctx
                models.append(_build_detail(
                    mid,
                    server_kind="ollama",
                    base_url=v1_url,
                    capabilities=caps,
                    family=family,
                    parameter_size=param_size,
                    quantization=quant,
                    context_length=ctx,
                    # Ollama 의 클라우드 모델은 목록에 함께 나오지만 이 PC 에서 돌지 않는다
                    extra={"ollama_root": root, **({"runs_elsewhere": True} if row.get("remote_host") else {})},
                ))
            return True, models, None
    except (httpx.HTTPError, ValueError) as exc:
        return False, [], _probe_failure(exc)


def probe_openai_compat_models(
    base_url: str,
    *,
    server_kind: str,
    timeout: float = 1.5,
    transport: Optional[httpx.BaseTransport] = None,
    require_openai_list_shape: bool = False,
) -> tuple[bool, list[dict[str, Any]], Optional[str]]:
    """루프백 OpenAI 호환 서버(LM Studio · llama.cpp · vLLM)의 `GET /models` 를 읽는다."""
    url = str(base_url or "").strip().rstrip("/")
    if not is_loopback_url(url):
        return False, [], "local probe only allows loopback URLs"
    if (closed := _not_listening(url, transport=transport)) is not None:
        return False, [], closed
    try:
        from backend import loopback_peer

        with httpx.Client(timeout=httpx.Timeout(timeout), transport=transport, follow_redirects=False, trust_env=False,
                          verify=loopback_peer.verify_for_url(url, trust_env=False)) as client:
            resp = client.get(f"{url}/models")
            if resp.status_code != 200:
                return False, [], f"api {resp.status_code}"
            obj = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        return False, [], _probe_failure(exc)
    if require_openai_list_shape:
        # 포트 :8000 은 Nabla 백엔드와 겹친다 — OpenAI 목록 모양(`object == "list"` + `data: [...]`)만 vLLM 으로 인정한다.
        if not isinstance(obj, dict) or obj.get("object") != "list" or not isinstance(obj.get("data"), list):
            return False, [], "not an OpenAI-compatible /v1/models list"
    rows = obj.get("data") if isinstance(obj, dict) else (obj if isinstance(obj, list) else None)
    if not isinstance(rows, list):
        return False, [], "unexpected model list payload"
    seen: set[str] = set()
    models: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        mid = str(row.get("id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        caps = row.get("capabilities") if isinstance(row.get("capabilities"), list) else []
        models.append(_build_detail(
            mid,
            server_kind=server_kind,
            base_url=url,
            capabilities=[str(c) for c in caps if isinstance(c, str)],
            context_length=row.get("max_model_len") if isinstance(row.get("max_model_len"), int) else None,
        ))
    return True, models, None


def _plain(text: Optional[str], *, keep_lines: bool = False) -> str:
    """Labs 에서 사람이 적은 글에서 보이지 않는 글자(제어 · 방향 바꿈 · 폭 없는 글자)를 뺀다. `keep_lines` 가 아니면 한 줄로 편다."""
    kept = "".join(c if c.isprintable() or c in "\n\t" else " " if c.isspace() else "" for c in str(text or "").replace("\r\n", "\n"))
    return kept.strip() if keep_lines else " ".join(kept.split())


def _labs_label(item: Any) -> str:
    """읽지 못한 descriptor 의 이름 - 계약의 이름 꼴일 때만 옮기고 아니면 고정 글이다(상류 원문을 화면에 싣지 않는다)."""
    if isinstance(item, dict):
        for key, pattern in (("model_name", _LABS_MODEL_NAME), ("endpoint_id", labs_descriptor.ENDPOINT_ID)):
            value = item.get(key)
            if isinstance(value, str) and pattern.fullmatch(value):
                return value
    return "Labs model"


def parse_labs_endpoints_payload(raw: bytes, *, origin: str = DEFAULT_LABS_ROOT) -> Optional[list[dict[str, Any]]]:
    """Nabla Labs `GET /published/v1/endpoints` 본문(`nabla.endpoint/1` 의 목록)을 모델 상세 행으로 바꾼다(D720). 본문 전체를 읽지 못하면 None.

    행마다 `labs_verdict`(`labs_descriptor.judge` 의 판정)를 싣는다. 읽지 못한 항목도 `schema_invalid` 행으로 남겨 사람이 까닭을 본다. 이을 수 있는
    행만 에이전트 · 특수 모델 목록에 오르는 것은 부르는 쪽(`discover_local_servers` · `providers_api.list_models`)이 `labs_row_connectable` 로 정한다."""
    try:
        items = labs_descriptor.loads(raw)
    except labs_descriptor.SchemaInvalid:
        return None
    if not isinstance(items, list):
        return None
    out: list[dict[str, Any]] = []
    for item in items:
        d = labs_descriptor.descriptor_or_none(item)
        verdict = labs_descriptor.judge(d, labs_origin=origin)
        extra: dict[str, Any] = {"labs_origin": origin, "labs_verdict": verdict.to_json()}
        if d is None:
            out.append(_build_detail(_labs_label(item), server_kind="labs", base_url=origin, extra=extra))
            continue
        caps = ["completion"]
        if d.tool_calling == "native":
            caps.append("tools")
        if d.thinking:
            caps.append("thinking")
        if d.vision:
            caps.append("vision")
        if d.embedding:
            caps.append("embedding")
        use = d.use
        # 사람이 Labs 에서 에이전트로 정한 모델은 에이전트다. Labs 는 도구를 부르지 못하는 모델을 크기와 상관없이 `utility_text` 로 적는다. 그런 에이전트는 대화만 한다
        talks = use is not None and use.kind == "agent" and d.role == ROLE_UTILITY_TEXT
        descriptor_caps: dict[str, Any] = {
            "role": ROLE_AGENT if talks else d.role,
            "embedding": d.embedding,
            "tool_calling": d.tool_calling == "native",
            "thinking": d.thinking,
            "vision": d.vision,
        }
        out.append(_build_detail(
            d.model_name,
            server_kind="labs",
            base_url=d.base_url,
            capabilities=caps,
            quantization=d.quantization,
            context_length=d.context,
            descriptor_caps=descriptor_caps,
            extra={
                **extra,
                "serve_base_url": d.base_url,
                "endpoint_id": d.endpoint_id,
                "revision": d.revision,
                "use_as": use.kind if use else None,
                "display_name": _plain(use.title if use else None) or d.alias,
                "summary": _plain(use.summary if use else None),
                "instructions": _plain(use.instructions if use else None, keep_lines=True),
                "base_model": _plain(d.base_model),
                "status": d.state,
                "cost_class": d.cost_class,
                "locality": d.locality,
                # 다른 컴퓨터에서 돌면 사람이 Labs 에서 그 컴퓨터에 붙인 이름
                "runs_on": _plain(d.runs_on) or None,
                "weights_verified": d.weights_verified,
                "weights_digest": d.weights_digest,
                "descriptor_digest": d.descriptor_digest,
            },
        ))
    return out


def labs_row_connectable(row: dict[str, Any]) -> bool:
    """이 행을 이을 수 있는가 - Labs 행은 판정이 있고 통과했을 때만, 다른 서버의 행은 늘 그렇다."""
    verdict = row.get("labs_verdict")
    if row.get("server_kind") == "labs":
        return isinstance(verdict, dict) and verdict.get("acceptable") is True
    return not isinstance(verdict, dict) or verdict.get("acceptable") is True


def _probe_labs_raw(
    base_url: str = DEFAULT_LABS_ROOT,
    *,
    timeout: float = 1.5,
    transport: Optional[httpx.BaseTransport] = None,
) -> tuple[bool, bool, list[dict[str, Any]], Optional[str]]:
    """루프백 Nabla Labs `GET /published/v1/endpoints` 프로브. `(reachable, responded, rows, error)` 를 돌려준다.

    `responded` 는 연결을 얻기 전에 실패한 경우(`ConnectError` · `ConnectTimeout` · `PoolTimeout`)와,
    연결 뒤 서버가 응답하지 않거나 발행 목록을 읽지 못한 경우(`LABS_UNREADABLE` · 비-200 HTTP · `ReadTimeout` · `WriteTimeout`)를 구분한다."""
    origin = normalize_labs_root(base_url)
    if not is_loopback_url(origin):
        return False, False, [], "Labs is only read on this computer"
    if (closed := _not_listening(origin, transport=transport)) is not None:
        return False, False, [], closed
    try:
        from backend import loopback_peer

        with httpx.Client(timeout=httpx.Timeout(timeout), transport=transport, follow_redirects=False, trust_env=False,
                          verify=loopback_peer.verify_for_url(origin, trust_env=False)) as client:
            resp = client.get(f"{origin}/published/v1/endpoints")
            if resp.status_code != 200:
                return False, True, [], f"Labs returned HTTP {resp.status_code}"
            raw = resp.content
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        return False, False, [], LABS_OFF
    except httpx.TimeoutException:
        return False, True, [], LABS_TIMEOUT
    except httpx.HTTPError:
        return False, True, [], LABS_UNREADABLE
    rows = parse_labs_endpoints_payload(raw, origin=origin)
    if rows is None:
        return False, True, [], LABS_UNREADABLE
    return True, True, rows, None


def probe_labs_endpoints(
    base_url: str = DEFAULT_LABS_ROOT,
    *,
    timeout: float = 1.5,
    transport: Optional[httpx.BaseTransport] = None,
) -> tuple[bool, list[dict[str, Any]], Optional[str]]:
    """루프백 Nabla Labs 의 `GET /published/v1/endpoints` 에서 발행된 `nabla.endpoint/1` 목록을 읽는다. 행마다 판정이 실린다."""
    ok, _responded, rows, err = _probe_labs_raw(base_url, timeout=timeout, transport=transport)
    return ok, rows, err


def discover_local_servers(
    *,
    labs_url: Optional[str] = None,
    timeout: float = 1.5,
    transport: Optional[httpx.BaseTransport] = None,
) -> dict[str, Any]:
    """이 PC 에서 실행 중인 로컬 모델 서버 다섯(Ollama · LM Studio · llama.cpp · vLLM · Nabla Labs)을 탐지한다."""
    labs_root = normalize_labs_root(labs_url) if labs_url else DEFAULT_LABS_ROOT
    if not is_loopback_url(labs_root):
        raise ValueError("labs_url must be a loopback address (127.0.0.1, localhost, ::1)")

    servers: list[dict[str, Any]] = []
    agent_models: list[dict[str, Any]] = []
    non_agent_models: list[dict[str, Any]] = []
    labs_endpoints: list[dict[str, Any]] = []

    def _collect(
        kind: str,
        label: str,
        base_url: str,
        reachable: bool,
        models: list[dict[str, Any]],
        error: Optional[str],
        *,
        responded: Optional[bool] = None,
    ) -> None:
        if base_url in KNOWN_ADDRESSES:
            models = [{**m, "ref": ref_of(m)} for m in models]
        # 판정을 지나지 못한 Labs 행은 `labs_endpoints` 에만 남는다 - 에이전트 · 특수 모델 목록(Connect · Settings › Memory)에 오르지 않는다(D720)
        usable = [m for m in models if labs_row_connectable(m)]
        row: dict[str, Any] = {
            "kind": kind,
            "label": label,
            "base_url": base_url,
            "reachable": reachable,
            "model_count": len(models),
            "agent_count": sum(1 for m in usable if m.get("agent_capable")),
            "non_agent_count": sum(1 for m in usable if not m.get("agent_capable")),
            "error": None if reachable else error,
        }
        if responded is not None:
            row["responded"] = responded
        servers.append(row)
        if kind == "labs":
            labs_endpoints.extend(models)
        for m in usable:
            if m.get("agent_capable"):
                agent_models.append(m)
            else:
                non_agent_models.append(m)

    # 한꺼번에 묻고 정해진 차례로 모은다 - 느린 서버 하나가 나머지의 답을 막지 않는다
    ask: dict[str, Any] = {"timeout": timeout, "transport": transport}
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="nabla-local-probe") as pool:
        ollama = pool.submit(probe_ollama_models, DEFAULT_OLLAMA_ROOT, **ask)
        lmstudio = pool.submit(probe_openai_compat_models, DEFAULT_LMSTUDIO_URL, server_kind="lmstudio", **ask)
        llamacpp = [pool.submit(probe_openai_compat_models, url, server_kind="llamacpp", **ask) for url in LLAMACPP_URLS]
        vllm = pool.submit(probe_openai_compat_models, DEFAULT_VLLM_URL, server_kind="vllm", require_openai_list_shape=True, **ask)
        labs = pool.submit(_probe_labs_raw, labs_root, **ask)

    _collect("ollama", "Ollama", f"{DEFAULT_OLLAMA_ROOT}/v1", *ollama.result())
    _collect("lmstudio", "LM Studio", DEFAULT_LMSTUDIO_URL, *lmstudio.result())
    answers = [(url, probe.result()) for url, probe in zip(LLAMACPP_URLS, llamacpp)]
    llama_url, llama_answer = next((a for a in answers if a[1][0]), answers[0])
    _collect("llamacpp", "llama.cpp", llama_url, *llama_answer)
    _collect("vllm", "vLLM", DEFAULT_VLLM_URL, *vllm.result())
    labs_ok, labs_responded, models, labs_err = labs.result()
    _collect("labs", SERVER_LABELS["labs"], f"{labs_root}/published/v1/endpoints", labs_ok, models, labs_err, responded=labs_responded)

    return {
        "servers": servers,
        "agent_models": agent_models,
        "non_agent_models": non_agent_models,
        "labs_endpoints": labs_endpoints,
        "labs_error": labs_err if (not labs_ok and labs_responded) else None,
        "policy_note": REMOTE_POLICY_NOTE,
    }


def _match_model_name(target: str, candidate: str, *, ollama: bool = False) -> bool:
    if target == candidate:
        return True
    if ollama:
        # Ollama 는 태그를 생략한 이름(`foo`)과 `foo:latest` 를 같은 모델로 본다.
        t = target if ":" in target else f"{target}:latest"
        c = candidate if ":" in candidate else f"{candidate}:latest"
        return t == c
    return False


def list_models_for_endpoint(
    base_url: str,
    *,
    timeout: float = 2.0,
    transport: Optional[httpx.BaseTransport] = None,
    show_only: Optional[str] = None,
) -> tuple[bool, list[dict[str, Any]], Optional[str]]:
    """루프백 API 엔드포인트 한 곳에서 설치된 모델과 역할/능력 메타데이터를 조회한다. `localhost` 는 `127.0.0.1` 로 부른다(`ipv4_loopback_url`)."""
    raw_url = str(base_url or "").strip().rstrip("/")
    if not is_loopback_url(raw_url):
        return False, [], "not a loopback endpoint"

    # Nabla Labs 계약 엔드포인트(`/serve/ep_<id>@r<rev>/v1` 또는 `/published/v1/endpoints`) - 출처 호스트를 바꾸지 않고 발행 목록과 정확히 대조한다(D720).
    # `/models` 폴백이나 다른 endpoint 이름으로의 폴백은 판정을 우회하므로 절대 하지 않는다.
    if is_labs_endpoint_url(raw_url):
        ok, eps, err = probe_labs_endpoints(raw_url, timeout=timeout, transport=transport)
        if not ok:
            return False, [], err or LABS_UNREADABLE
        if is_labs_serve_url(raw_url):
            matched = [e for e in eps if str(e.get("serve_base_url") or "").rstrip("/") == raw_url]
            return True, matched, None
        return True, eps, None

    url = ipv4_loopback_url(raw_url)
    parsed = parse_url(url)
    if parsed is None:
        return False, [], "invalid endpoint URL"

    # Ollama(기본 포트 11434 또는 `/api/tags` 응답 시)
    ok_ollama, ollama_models, _ = probe_ollama_models(url, timeout=timeout, transport=transport, show_only=show_only)
    if ok_ollama:
        return True, ollama_models, None

    # 일반 OpenAI 호환 로컬 서버(LM Studio · llama.cpp · vLLM)
    return probe_openai_compat_models(
        url,
        server_kind="local",
        timeout=timeout,
        transport=transport,
        require_openai_list_shape=(parsed.port == 8000),
    )


def installed_model_check(
    base_url: str,
    target_model: str,
    *,
    weights_digest: Optional[str] = None,
    timeout: float = 1.5,
    transport: Optional[httpx.BaseTransport] = None,
) -> tuple[Optional[bool], str, Optional[dict[str, Any]]]:
    """루프백 로컬 서버에 `target_model` 이 실제로 설치돼 있는지 확인한다.

    반환: `(present, reason, detail)`:
    - `(True, "", detail)`: 설치 확인됨(비-에이전트 역할 여부는 `detail["agent_capable"]` 로 호출부가 판정).
    - `(False, reason, None)`: 서버가 정상적으로 모델 목록을 답했으나 `target_model` 이 없거나, Labs endpoint 의 판정/목록 읽기가 실패함.
    - `(None, "", None)`: 일반 로컬 서버가 HTTP 모델 목록을 답하지 않음(포트만 열린 단순/모의 서버 — 기존 포트 판정을 유지). Labs URL 은 절대 None 을 내지 않는다.

    가중치 digest 를 함께 저장한 Labs 모델은 지금의 판으로 확인한다(`find_model`). digest 가 없는 행은 저장한 판과 정확히 같을 때만 있다고 한다.
    """
    target = str(target_model or "").strip()
    raw_url = str(base_url or "").strip().rstrip("/")
    if not target or not is_loopback_url(raw_url):
        return None, "", None
    if weights_digest and (endpoint := labs_endpoint_of(raw_url)):
        result = lookup_model(f"labs:{endpoint}", weights_digest=weights_digest, labs_url=raw_url, timeout=timeout, transport=transport)
        return (False, result, None) if isinstance(result, str) else (True, "", result)
    labs_url = is_labs_endpoint_url(raw_url)
    ok, models, err = list_models_for_endpoint(raw_url, timeout=timeout, transport=transport, show_only=target)
    if not ok:
        if labs_url:
            return False, err or LABS_UNREADABLE, None
        return None, "", None
    if labs_url:
        if not is_labs_serve_url(raw_url):
            return False, "This address isn't a model in Labs", None
        for m in models:
            if m.get("server_kind") != "labs":
                continue
            if str(m.get("serve_base_url") or "").rstrip("/") != raw_url:
                continue
            if _match_model_name(target, str(m.get("id") or ""), ollama=False):
                if not labs_row_connectable(m):
                    # 이었던 Labs endpoint 가 지금 판정을 지나지 못한다(멈춤 · 판 바뀜 등) - 그 까닭을 그대로 보인다(D720)
                    return False, refusal_of(m), None
                return True, "", m
        return False, LABS_OFF, None
    for m in models:
        is_ollama = m.get("server_kind") == "ollama"
        if _match_model_name(target, str(m.get("id") or ""), ollama=is_ollama):
            if not labs_row_connectable(m):
                return False, refusal_of(m), None
            return True, "", m
    return False, f"Model '{target}' is not installed on the local server", None


class LocalModelError(ValueError):
    """고른 로컬 모델을 지금 쓸 수 없는 까닭. 문장이 그대로 사람과 에이전트에게 간다."""


def ref_of(row: dict[str, Any]) -> str:
    """이 행을 적어 둘 이름(`MODEL_REF`)."""
    return f"{row['server_kind']}:{row.get('endpoint_id') or row['id']}"


def refusal_of(row: dict[str, Any]) -> str:
    """판정을 지나지 못한 Labs 행의 첫 까닭."""
    verdict = row.get("labs_verdict") if isinstance(row.get("labs_verdict"), dict) else {}
    reasons = verdict.get("reasons") or [{}]
    return str(reasons[0].get("detail") or "Labs refused this model.")


def lookup_model(
    ref: str,
    *,
    weights_digest: Optional[str] = None,
    labs_url: str = DEFAULT_LABS_ROOT,
    timeout: float = 5.0,
    transport: Optional[httpx.BaseTransport] = None,
) -> dict[str, Any] | str:
    """저장한 이름(`MODEL_REF`)의 모델을 그 서버에 지금 물어 찾는다. 없으면 거절 문장을 돌려주고, 다른 서버나 다른 모델로 넘어가지 않는다.

    Labs 의 판은 엔진이나 문맥 크기만 바뀌어도 오른다. endpoint 와 가중치가 같으면 같은 모델이므로 새 판을 그대로 쓰고, 가중치가 다르면
    사람이 다시 고른다. 판정(D720)은 부를 때마다 다시 한다. 서빙 주소를 저장한 쪽은 그 주소를 `labs_url` 로 주어 같은 Labs 에 묻는다."""
    match = MODEL_REF.fullmatch(str(ref or ""))
    if match is None:
        return "Name a local model, such as ollama:qwen3:4b."
    kind, name = match.groups()
    if kind == "labs":
        name = name.partition("@")[0]               # Chat 의 이름 `labs:ep_<id>@r<판>` 도 같은 모델이다
    label = SERVER_LABELS[kind]
    ask: dict[str, Any] = {"timeout": timeout, "transport": transport}
    if kind == "labs":
        ok, rows, error = probe_labs_endpoints(labs_url, **ask)
    elif kind == "ollama":
        ok, rows, error = probe_ollama_models(DEFAULT_OLLAMA_ROOT, show_only=name, **ask)
    else:
        urls = {"lmstudio": (DEFAULT_LMSTUDIO_URL,), "llamacpp": LLAMACPP_URLS, "vllm": (DEFAULT_VLLM_URL,)}[kind]
        for url in urls:
            ok, rows, error = probe_openai_compat_models(url, server_kind=kind, require_openai_list_shape=kind == "vllm", **ask)
            if ok:
                break
    if not ok:
        if error in (LABS_UNREADABLE, LABS_TIMEOUT):
            return error
        return LABS_OFF if kind == "labs" else f"{label} isn't running. Start it and try again."
    row = next((r for r in rows if (r.get("endpoint_id") == name if kind == "labs"
                                    else _match_model_name(name, str(r.get("id") or ""), ollama=kind == "ollama"))), None)
    if row is None:
        return LABS_OFF if kind == "labs" else f"This model is no longer in {label}. Choose another one."
    if not labs_row_connectable(row):
        return refusal_of(row)
    if weights_digest and row.get("weights_digest") != weights_digest:
        return "This model was replaced in Labs. Choose it again."
    return row


def find_model(
    ref: str,
    *,
    weights_digest: Optional[str] = None,
    labs_url: str = DEFAULT_LABS_ROOT,
    timeout: float = 5.0,
    transport: Optional[httpx.BaseTransport] = None,
) -> dict[str, Any]:
    """모델이 꼭 필요한 실행 경로에서는 거절을 LocalModelError 로 알린다."""
    result = lookup_model(ref, weights_digest=weights_digest, labs_url=labs_url, timeout=timeout, transport=transport)
    if isinstance(result, str):
        raise LocalModelError(result)
    return result
