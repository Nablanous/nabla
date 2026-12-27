"""의미 검색의 임베딩 제공자(D175 — 2026-10-13 제품 결정: 의미 검색은 opt-in).

**기본은 `none` 이다.** 키워드 검색(SQLite FTS5 · Postgres 전문 검색)만 돌고 아무것도 더 깔지 않는다 — Ollama 도 OpenAI 도 없이 기억이
돈다. 의미 검색(SQLite 는 프로세스 안 코사인, Postgres 는 pgvector)을 켜려면 제공자를 고른다. 설정은 다른 공급자 키처럼 env(`.env`)의 이름이다:

- `NABLA_MEMORY_EMBEDDINGS_PROVIDER` — `none`(기본) · `ollama`(로컬) · `openai`(OpenAI 호환 `/embeddings` — OpenAI · OpenRouter · 같은
  꼴의 게이트웨이). 모르는 값은 꺼진 것으로 보고 상태가 까닭을 말한다
- `NABLA_MEMORY_EMBEDDINGS_MODEL` — 비우면 제공자의 기본 모델(`PROVIDERS`). 벡터는 모델 이름과 함께 저장되고 검색은 같은 모델의 벡터만 본다
- `NABLA_MEMORY_EMBEDDINGS_BASE_URL` — 비우면 제공자의 기본 주소(`openai` 는 `https://api.openai.com/v1`, OpenRouter 는
  `https://openrouter.ai/api/v1`). 질의 · 조각이 든 주소는 받지 않는다(`_plain`)
- `NABLA_MEMORY_EMBEDDINGS_API_KEY_ENV` — `openai` 의 키를 담은 env 의 **이름**(기본 `OPENAI_API_KEY`, OpenRouter 면 `OPENROUTER_API_KEY`).
  키는 env 에서만 읽고 로그 · 상태 · 오류 문장에 싣지 않는다. Nabla 자신의 비밀(API 토큰 · DB URL · 기억 열쇠)을 담은 이름은 받지 않는다 —
  잘못 적은 이름 하나로 그 값이 바깥 끝점에 Bearer 로 나가지 않게. 루프백 주소의 호환 서버(LM Studio · vLLM)는 키 없이도 받는다

제공자는 `Embedder`(제공자 · 모델 · `embed`) 하나의 꼴 뒤에 있다 — 새 제공자(나중의 유료 클라우드 기억 서비스)는 `PROVIDERS` 에 한 줄로
붙는다. 평문 http 는 루프백 주소에만 허락한다 — 기억 본문이 네트워크로 나가는 길이라서다. 제공자를 나중에 켜면 이미 있는 항목의 벡터는
서버가 뒤에서 채운다(`MemoryStore.backfill`).
"""
from __future__ import annotations

import hmac
import json
import math
import os
import re
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Protocol
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx

from backend import atomic_io, credentials, filelock, storage
from backend import env as nabla_env
from backend.memory import keys as memory_keys

ENV_PROVIDER = "NABLA_MEMORY_EMBEDDINGS_PROVIDER"
ENV_MODEL = "NABLA_MEMORY_EMBEDDINGS_MODEL"
ENV_BASE_URL = "NABLA_MEMORY_EMBEDDINGS_BASE_URL"
ENV_KEY_ENV = "NABLA_MEMORY_EMBEDDINGS_API_KEY_ENV"
SETTINGS_KEY_ENV = "MEMORY_EMBEDDINGS_API_KEY"
NONE = "none"
PROVIDER_ALIASES = {
    "none": NONE,
    "ollama": "ollama",
    "openai": "openai",
    "openai-compatible": "openai",
    "openai_compatible": "openai",
}
#: 키를 담은 env 이름으로 받지 않는 것 — Nabla 자신의 자격 전부(`env.ALWAYS_PRIVATE` — API 토큰 · DB URL · 터미널 훅 키 · 노드 승인 키)와
#: 기억 열쇠. 받으면 그 값이 끝점의 Authorization 헤더로 나간다(교차 검토 12차 P3-1 — 표를 따로 적어 터미널 훅 키가 빠져 있었다)
NOT_KEY_ENVS = frozenset(nabla_env.ALWAYS_PRIVATE | {memory_keys.ENV})
_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
#: 시험이 끝점을 흉내 낼 때만 바꾼다(`httpx.MockTransport`) — 제품 경로는 None(실제 네트워크)
TRANSPORT: Optional[httpx.BaseTransport] = None
BATCH = 64
MAX_DIM = 16000                 # pgvector 의 `vector` 가 받는 차원 상한
FLOAT32_MAX = 3.4028234663852886e38   # pgvector 의 원소는 float32 — 그보다 큰 유한한 float64(1e100 따위)는 DB 가 거절한다
TURN_ON = f"set {ENV_PROVIDER} to ollama or openai to turn it on"
#: 앱 전체의 임베딩 호출을 닫는 공개 스위치 — 기본 None 이라 지금과 같다. 글이 들어 있으면 설정 파일 · env 가 무엇을 고르든 꺼짐이고(`selection()` 이 이 글을
#: 까닭으로 돌려준다) 기동 backfill 도 뜨지 않으며(`opted_in()` 이 거짓), 설정만으로 다시 켜는 길이 없다 — 이 값을 바꾸는 코드만 연다. 모듈 전역이다.
CLOSED_REASON: Optional[str] = None
#: 종량 · 모름 제공자(루프백 주소가 아닌 `openai` 호환 끝점 - OpenAI · OpenRouter · 게이트웨이)를 소스에서 닫는 스위치(Nebula N1 design §6.8) - 임베딩은 run 이 아니라 시작 문이 닿지 않는데
#: 기억의 검색 · 쓰기와 기동 backfill 이 직접 HTTP 를 보내므로, 닫지 않으면 모델 run 의 하루 상한(5 USD)과 따로 지출한다. 켜져 있으면 `selection()` 이 꺼짐과 까닭을 돌려준다 - 검색은
#: 키워드로, 저장은 벡터 없이, 기동 backfill 은 뜨지 않는다(HTTP 0). 설정 쓰기는 거절하지 않는다 - 닫힘은 읽는 코드가 한다. 로컬 제공자(`ollama` · 루프백 호환 서버)는 그대로다.
#: 다시 여는 길(제공자 · 모델 · 주소의 지문에 묶인 상시 예산)은 N1b-1b 가 짓는다. 모듈 전역이다 - 시험이 끄고 되돌린다.
CLOSE_PAID_PROVIDERS: bool = True
PAID_CLOSED_REASON = "Paid embedding providers are paused by the daily spend cap"


class EmbeddingError(RuntimeError):
    """끝점이 실패했거나 설정이 틀렸다 — 키 · 응답 원문을 싣지 않는다."""


def _split(base_url: str) -> SplitResult:
    """바탕 주소를 나눈다 — 꼴이 틀린 주소(닫히지 않은 IPv6 괄호 · 숫자가 아닌 포트)는 `ValueError` 가 아니라 설정 오류(`EmbeddingError`)다.
    `selection` 이 그것을 꺼짐과 까닭으로 돌려줘야 서버 기동(lifespan 의 `opted_in`)이 막히지 않는다(교차 검토 12차 P2-2)."""
    try:
        url = urlsplit(base_url)
        url.port                                    # 숫자가 아닌 포트는 여기서 ValueError
    except ValueError:
        raise EmbeddingError(f"{ENV_BASE_URL} is not a valid URL") from None
    return url


def _plain(base_url: str) -> None:
    """질의(`?`) · 조각(`#`)이 든 바탕 주소는 설정 오류다 — 요청 주소는 바탕 주소 뒤에 경로(`/embeddings` · `/api/embed`)를 붙여 짓는데,
    그 경로가 질의 · 조각 안으로 들어가 다른 주소를 불렀다(교차 검토 Codex P3-1). 문서의 바탕 주소(OpenAI · OpenRouter · Ollama)에는 둘 다
    없다. 빈 질의(`…/v1?`)도 같은 일이 생기므로 나눈 값이 아니라 글자로 본다."""
    if "?" in base_url or "#" in base_url:
        raise EmbeddingError(f"{ENV_BASE_URL} must not have a query string or fragment")


def shown_url(base_url: Optional[str]) -> Optional[str]:
    """상태에 보이는 바탕 주소 — 사용자 정보(`user:pass@`) · 질의 · 조각은 뺀다(주소에 자격을 넣은 설정이 상태 응답으로 새지 않게).
    꼴이 틀린 주소는 None 이다(까닭은 `reason` 이 말한다)."""
    if not base_url:
        return None
    try:
        url = _split(base_url)
    except EmbeddingError:
        return None
    host = url.hostname or ""
    netloc = (f"[{host}]" if ":" in host else host) + (f":{url.port}" if url.port else "")
    return urlunsplit((url.scheme, netloc, url.path, "", ""))


def valid_vector(vec: Any) -> bool:
    """pgvector 가 받는 벡터인가 — 비지 않은 숫자 목록, 차원 상한 안, 원소마다 float32 로 유한한 값(빈 벡터 · NaN · Infinity · float32
    범위 밖은 DB 가 거절한다 — 교차 검토 2차 P2-1)."""
    return (isinstance(vec, list) and 0 < len(vec) <= MAX_DIM
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and abs(x) <= FLOAT32_MAX
                    for x in vec))


class Embedder(Protocol):
    """제공자 하나의 꼴 — 저장소는 이것만 안다."""
    provider: str
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class _HttpEmbedder:
    """HTTP 제공자의 공통 몸 — 주소 검사, 묶음 요청, 오류를 `EmbeddingError` 하나로. 키는 헤더에만 싣고 문장 · repr 에는 싣지 않는다."""
    provider = ""

    def __init__(self, base_url: str, model: str, api_key: Optional[str] = None, *, timeout: float = 20.0,
                 transport: Optional[httpx.BaseTransport] = None):
        url = _split(base_url)
        if url.scheme not in {"https", "http"} or (url.scheme == "http" and not loopback(base_url)) or url.username or url.password:
            raise EmbeddingError(f"{ENV_BASE_URL} must be https, or http on a loopback address, without credentials")
        _plain(base_url)
        if not model or len(model) > 200:
            raise EmbeddingError(f"{ENV_MODEL} must name a model")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._key = api_key or None
        self._timeout = timeout
        self._transport = transport if transport is not None else TRANSPORT

    def __repr__(self) -> str:
        return f"{type(self).__name__}(provider={self.provider!r}, model={self.model!r}, base_url={self.base_url!r})"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    def _request(self, client: httpx.Client, chunk: list[str]) -> list[list[float]]:
        raise NotImplementedError

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        from backend import loopback_peer

        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport, follow_redirects=False,
                              verify=loopback_peer.verify_for_url(self.base_url),
                              trust_env=False, headers=self._headers()) as client:
                for i in range(0, len(texts), BATCH):
                    chunk = texts[i:i + BATCH]
                    out.extend(self._request(client, chunk))
        except httpx.HTTPError as exc:
            raise EmbeddingError("The embedding endpoint is not reachable") from exc
        except EmbeddingError:
            raise
        except Exception as exc:  # noqa: BLE001 — 깨진 답의 어떤 꼴도 같은 오류 하나로(교차 검토 P2-2)
            raise EmbeddingError("The embedding endpoint returned an unreadable answer") from exc
        if not out or len({len(v) for v in out}) != 1:
            raise EmbeddingError("The embedding endpoint returned vectors of different sizes")
        return out

    @staticmethod
    def _checked(res: httpx.Response) -> Any:
        if not res.is_success:
            raise EmbeddingError(f"The embedding endpoint refused the request (HTTP {res.status_code})")
        return res.json()

    @staticmethod
    def _finite(vectors: list[Any], expected: int) -> list[list[float]]:
        if len(vectors) != expected:
            raise EmbeddingError("The embedding endpoint returned the wrong number of vectors")
        if not all(valid_vector(v) for v in vectors):
            raise EmbeddingError("The embedding endpoint returned an empty or non-finite vector")
        return [[float(x) for x in v] for v in vectors]


class OllamaEmbedder(_HttpEmbedder):
    """Ollama 의 임베딩 API — `POST {base}/api/embed` `{"model", "input": [...]}` → `{"embeddings": [[...], ...]}`(입력 순서)."""
    provider = "ollama"

    def _request(self, client: httpx.Client, chunk: list[str]) -> list[list[float]]:
        doc = self._checked(client.post(f"{self.base_url}/api/embed", json={"model": self.model, "input": chunk}))
        rows = doc.get("embeddings") if isinstance(doc, dict) else None
        if not isinstance(rows, list):
            raise EmbeddingError("The embedding endpoint returned the wrong number of vectors")
        return self._finite(rows, len(chunk))


class OpenAIEmbedder(_HttpEmbedder):
    """OpenAI 호환 임베딩 API — `POST {base}/embeddings` `{"model", "input": [...]}` → `data[i].embedding`. OpenAI 와 같은 꼴의 끝점(OpenRouter
    `https://openrouter.ai/api/v1` · Azure 호환 게이트웨이 · vLLM · LM Studio)은 주소 · 모델 · 키 이름만 바꿔 쓴다 — 따로 제공자를 두지 않는다."""
    provider = "openai"

    def _request(self, client: httpx.Client, chunk: list[str]) -> list[list[float]]:
        doc = self._checked(client.post(f"{self.base_url}/embeddings", json={"model": self.model, "input": chunk}))
        rows = doc.get("data") if isinstance(doc, dict) else None
        if not isinstance(rows, list) or len(rows) != len(chunk) or not all(isinstance(r, dict) for r in rows):
            raise EmbeddingError("The embedding endpoint returned the wrong number of vectors")
        indexes = [r.get("index", i) for i, r in enumerate(rows)]
        if sorted(indexes) != list(range(len(chunk))):
            raise EmbeddingError("The embedding endpoint returned vectors out of order")
        ordered = [row for _, row in sorted(zip(indexes, rows), key=lambda pair: pair[0])]
        return self._finite([row.get("embedding") for row in ordered], len(chunk))


@dataclass(frozen=True)
class Provider:
    """제공자 하나의 등록 — 만드는 법과 기본값. `default_key_env` 가 있으면 키를 쓰는 제공자다(키를 담은 env 의 이름은
    `NABLA_MEMORY_EMBEDDINGS_API_KEY_ENV` 로 바꾼다). 루프백 주소가 아니면 키가 있어야 켜진다."""
    factory: Callable[..., Embedder]
    default_model: str
    default_base_url: str
    default_key_env: Optional[str] = None


#: 제공자 등록표 — `none` 은 표에 없다(꺼짐). 새 제공자는 여기에 한 줄을 더한다
PROVIDERS: dict[str, Provider] = {
    "ollama": Provider(OllamaEmbedder, "nomic-embed-text", "http://127.0.0.1:11434"),
    "openai": Provider(OpenAIEmbedder, "text-embedding-3-small", "https://api.openai.com/v1", default_key_env="OPENAI_API_KEY"),
}


def loopback(base_url: str) -> bool:
    try:
        return _split(base_url).hostname in {"localhost", "127.0.0.1", "::1"}
    except EmbeddingError:
        return False                                # 꼴이 틀린 주소는 루프백이 아니다(설정 오류는 `selection` 이 따로 말한다)


@dataclass(frozen=True)
class Selection:
    """지금 설정이 고른 제공자 — 상태 라우트가 그대로 보인다(키는 없다). `embedder` 가 None 이면 의미 검색이 꺼져 있고 `reason` 이 까닭이다."""
    provider: str
    model: Optional[str] = None
    base_url: Optional[str] = None
    embedder: Optional[Embedder] = None
    reason: Optional[str] = None
    api_key_env: Optional[str] = None              # 키를 담은 env 의 이름(값이 아니다)
    closed: bool = False                           # 종량 제공자라 비용 문이 닫았다 - 고른 제공자는 그대로 보이지만 켜진 것으로 치지 않는다

    @property
    def opted_in(self) -> bool:
        """사람이 제공자를 골랐는가(설정이 틀려도) — 고르지 않았으면 pgvector 를 건드리지 않는다. 비용 문이 닫은 제공자는 고른 것으로 치지 않는다 - 기동 backfill 이 뜨지 않고
        PostgreSQL 에서 확장도 표도 건드리지 않는다(이미 있는 표는 쓰지 않을 뿐 그대로다)."""
        return self.provider != NONE and not self.closed

    def describe(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "base_url": shown_url(self.base_url),
                **({"api_key_env": self.api_key_env} if self.api_key_env else {}),
                "enabled": self.embedder is not None, **({"reason": self.reason} if self.reason else {}),
                **({"paused": True} if self.closed else {})}


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _config_path() -> Path:
    return storage.root() / "config" / "memory-embeddings.json"


def _read_config() -> Optional[dict[str, Any]]:
    path = _config_path()
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _dotenv_path() -> Path:
    return _config_path().parent.parent / ".env"


def _key_status() -> dict[str, Any]:
    """Settings 가 보이는 키 상태 - 보내는 쪽(`selection`)과 같은 출처 판정(`_stored_key`)이다. 다른 프로세스가 지운 키의 사본은
    설정되지 않은 것으로, 셸에서 export 한 키는 `env` 로 보인다."""
    value, source = _stored_key()
    if value or source == "env":
        return {"configured": True, "source": source}
    return {"configured": False, "source": None}


def _put_key(value: str) -> None:
    path = _dotenv_path()
    if path == credentials.store_path(credentials.STORE_NABLA):
        credentials.put(credentials.STORE_NABLA, SETTINGS_KEY_ENV, value)
        return
    credentials.edit_dotenv(path, {SETTINGS_KEY_ENV: value})
    nabla_env.set_private(SETTINGS_KEY_ENV, value.strip())     # 이름을 먼저 적고 값을 둔다(#295 리뷰)


def _drop_key() -> None:
    path = _dotenv_path()
    if path == credentials.store_path(credentials.STORE_NABLA):
        credentials.drop(credentials.STORE_NABLA, SETTINGS_KEY_ENV)
        return
    credentials.edit_dotenv(path, {SETTINGS_KEY_ENV: ""})
    os.environ.pop(SETTINGS_KEY_ENV, None)


#: 설정 파일에서 저장한 키가 닿을 주소 - 키를 넣을 때의 주소다. 키는 그 주소에만 간다: 클라우드 키를 둔 채 루프백 서버(LM Studio · Ollama)로
#: 옮겨도 그 키가 로컬 서버의 Authorization 으로 나가지 않는다. 이 칸이 없는 옛 설정의 키는 루프백이 아닌 주소에만 간다
KEY_SAVED_FOR = "key_saved_for"

#: 그 주소에 묶인 키의 지문 - 소금을 친 HMAC 의 앞부분이라 키를 되살릴 수 없다. 보내려는 키가 이 지문과 맞을 때만 간다: 다른 프로세스가 키와 주소를
#: 바꾼 뒤 이 프로세스 환경에 남은 옛 키, 저장 도중 한쪽만 바뀐 짝은 어디로도 가지 않는다
KEY_FINGERPRINT = "key_fingerprint"

#: 한 프로세스 안의 저장과 읽기를 한 짝으로 묶는다 - 프로세스 사이의 저장은 `_config_lock()` 파일 잠금이 줄 세운다
_KEY_LOCK = threading.RLock()


def _bare(base: str) -> str:
    return (base or "").strip().rstrip("/")


def _fingerprint(key: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(8)
    return f"v1:{salt}:{hmac.new(bytes.fromhex(salt), key.encode('utf-8'), 'sha256').hexdigest()[:32]}"


def _fingerprint_matches(key: str, fingerprint: Any) -> bool:
    parts = fingerprint.split(":") if isinstance(fingerprint, str) else []
    if len(parts) != 3 or parts[0] != "v1":
        return False
    try:
        return hmac.compare_digest(_fingerprint(key, parts[1]), fingerprint)
    except ValueError:                              # 소금이 16진이 아니다 - 손댄 설정은 묶음이 없는 것이다
        return False


def _key_bound(cfg: dict[str, Any], base: str, key: str) -> bool:
    """설정 화면이 넣은 키 `key` 를 `base` 로 보내도 되는가 - 그 키를 넣은 주소이고 지문이 바로 이 키와 맞을 때다. 주소를 적지 않은 옛 키는 원격 주소로만 간다."""
    saved_for = _bare(str(cfg.get(KEY_SAVED_FOR) or ""))
    if not saved_for:
        return not loopback(base)
    return saved_for == _bare(base) and _fingerprint_matches(key, cfg.get(KEY_FINGERPRINT))


def _stored_key() -> tuple[Optional[str], Optional[str]]:
    """설정 이름의 키를 그 정본(디스크의 `.env` · OS 키링)에서 읽는다 - `(값, 출처)`. 이 프로세스 환경의 사본은 다른 프로세스의 저장을 모른다.
    출처가 `env` 면 Nabla 가 올리지 않은 값, 곧 셸에서 export 한 값이라 설정 화면의 키가 아니다(`KEY_SAVED_FOR` 와 무관하다)."""
    path = _dotenv_path()
    in_file = (credentials._read(path).get(SETTINGS_KEY_ENV) or "").strip()
    if in_file:
        return in_file, "file"
    if path == credentials.store_path(credentials.STORE_NABLA):
        from backend import provider_keys          # 지연 - provider_keys 가 credentials 를 부른다

        live, from_keyring = provider_keys.process_copy(SETTINGS_KEY_ENV)
        if live and from_keyring:
            try:
                return provider_keys.secret(SETTINGS_KEY_ENV, app=provider_keys.APP), "keyring"
            except Exception:  # noqa: BLE001 - 키링을 못 읽으면 그 키를 모르는 것이다(보내지 않는다)
                return None, "keyring"
    if not _env(SETTINGS_KEY_ENV):
        return None, None
    # Nabla 가 올린 사본(`.env` 로드 · 저장 · 키링)인데 정본에 없다 - 다른 프로세스가 지운 키라 셸의 키로 치지 않는다(보내지 않는다)
    return None, "file" if nabla_env.is_nabla_env(SETTINGS_KEY_ENV) else "env"


def _config_lock() -> Path:
    return _config_path().with_suffix(".lock")


def _paid(name: str, base: str) -> bool:
    """고른 제공자 · 주소가 돈이 나가는(종량 · 모름) 끝점인가. 분류는 `spend_gate.billing_class` 와 같은 한 곳이다."""
    if name != "openai":
        return False
    from backend import spend_gate

    return spend_gate.embedding_billing(base)["class"] == spend_gate.METERED


def selection() -> Selection:
    """설정 파일(`config/memory-embeddings.json`) 또는 env 를 읽어 제공자를 고른다(부를 때마다 — 값싼 검사뿐이다). 틀린 설정은 꺼짐과 그 까닭이다(던지지 않는다).
    `CLOSED_REASON` 이 있으면 설정을 읽지도 않고 꺼짐이다."""
    if CLOSED_REASON:
        return Selection(NONE, reason=CLOSED_REASON)
    with _KEY_LOCK:                                 # 이 프로세스의 저장(`save_settings`)과 엇갈려 읽지 않는다
        return _select()


def _select() -> Selection:
    cfg = _read_config()
    if cfg is not None:
        raw_name = str(cfg.get("provider") or "").strip().lower() or NONE
        name = PROVIDER_ALIASES.get(raw_name, raw_name)
        cfg_model = str(cfg.get("model") or "").strip()
        cfg_base = str(cfg.get("base_url") or "").strip()
    else:
        raw_name = _env(ENV_PROVIDER).lower() or NONE
        name = PROVIDER_ALIASES.get(raw_name, raw_name)
        cfg_model = _env(ENV_MODEL)
        cfg_base = _env(ENV_BASE_URL)
    if name == NONE:
        return Selection(NONE, reason=f"semantic search is off ({TURN_ON})")
    spec = PROVIDERS.get(name)
    if spec is None:
        return Selection(name, reason=f"{ENV_PROVIDER}={name!r} is not a known embedding provider (use none, ollama or openai)")
    model = cfg_model or spec.default_model
    base = cfg_base or spec.default_base_url
    try:
        _split(base)
    except EmbeddingError as exc:                   # 키 검사보다 먼저 — 틀린 주소를 "키가 없다" 로 잘못 말하지 않게
        return Selection(name, model, None, reason=str(exc))
    try:
        _plain(base)
    except EmbeddingError as exc:                   # 나눌 수는 있는 주소다 — 상태에는 질의 · 조각을 뺀 주소가 보인다(`shown_url`)
        return Selection(name, model, base, reason=str(exc))
    key_env, key = None, None
    if spec.default_key_env:
        default_key_env = SETTINGS_KEY_ENV if cfg is not None else spec.default_key_env
        key_env = _env(ENV_KEY_ENV) or default_key_env
        # 알림 채널이 소유한 이름(`NOTIFY_*`, D182)도 키가 아니다 — 웹훅 주소 · 비밀이 끝점의 Bearer 로 나가지 않게
        if not _ENV_NAME.fullmatch(key_env) or key_env in NOT_KEY_ENVS or nabla_env.is_owned_name(key_env):
            return Selection(name, model, base, reason=f"{ENV_KEY_ENV} must name the environment variable that holds the "
                                                       "API key (not one of Nabla's own credentials)")
        if CLOSE_PAID_PROVIDERS and _paid(name, base):
            # 종량 · 모름 제공자 - 루프백이 아닌 `openai` 호환 끝점은 돈이 나간다(모름 = 종량, Nebula N1 design §6.8). 키 이름 검사 뒤 · 키 유무 검사 앞이다 -
            # 틀린 키 이름의 까닭은 그대로 먼저 말하고, 닫힌 제공자는 키를 넣어도 닫혀 있으니 "키가 필요하다" 보다 닫힘을 말한다
            return Selection(name, model, base, reason=PAID_CLOSED_REASON, closed=True)
        key = _env(key_env) or None
        if cfg is not None and key_env == SETTINGS_KEY_ENV:
            stored, source = _stored_key()
            if source in {"file", "keyring"}:
                # 설정 화면의 키는 이 프로세스 사본이 아니라 정본의 값을, 그 주소 · 지문과 맞을 때만 보낸다(`KEY_SAVED_FOR` · `KEY_FINGERPRINT`)
                key = stored if stored and _key_bound(cfg, base, stored) else None
        if not key and not loopback(base):
            return Selection(name, model, base, api_key_env=key_env,
                             reason=f"the {name} embedding provider needs an API key in {key_env}")
    try:
        return Selection(name, model, base, embedder=spec.factory(base, model, key), api_key_env=key_env)
    except EmbeddingError as exc:
        return Selection(name, model, base, api_key_env=key_env, reason=str(exc))


def load_settings() -> dict[str, Any]:
    """Settings 화면이 읽는 임베딩 설정. 비밀 키 값(및 마스킹 문자열)은 절대 응답에 싣지 않는다."""
    cfg = _read_config()
    sel = selection()
    if cfg is not None:
        raw_prov = str(cfg.get("provider") or "").strip().lower() or NONE
        prov = PROVIDER_ALIASES.get(raw_prov, NONE)
        spec = PROVIDERS.get(prov)
        base_url = (shown_url(str(cfg.get("base_url") or "").strip()) or (spec.default_base_url if spec else "")) if spec else ""
        model = (str(cfg.get("model") or "").strip() or spec.default_model) if spec else ""
    else:
        prov = sel.provider if sel.provider in PROVIDERS else NONE
        spec = PROVIDERS.get(prov)
        base_url = (shown_url(sel.base_url) or spec.default_base_url) if spec else ""
        model = (sel.model or spec.default_model) if spec else ""
    key_info = _key_status()
    return {
        "provider": prov,
        "base_url": base_url,
        "model": model,
        "api_key_configured": key_info["configured"],
        "api_key_source": key_info["source"],
        "api_key_env": SETTINGS_KEY_ENV,
        "defaults": {
            name: {"base_url": p.default_base_url, "model": p.default_model}
            for name, p in PROVIDERS.items()
        },
        "status": sel.describe(),
    }


def save_settings(body: dict[str, Any]) -> dict[str, Any]:
    """Settings 화면에서 받은 임베딩 설정을 `config/memory-embeddings.json` 과 `.env` 에 저장한다."""
    if not isinstance(body, dict):
        raise ValueError("JSON object expected")
    raw_provider = body.get("provider", NONE)
    if not isinstance(raw_provider, str):
        raise ValueError("provider must be none, ollama, or openai")
    provider = PROVIDER_ALIASES.get(raw_provider.strip().lower())
    if provider is None:
        raise ValueError("provider must be none, ollama, or openai")

    if provider == NONE:
        base_url = ""
        model = ""
    else:
        spec = PROVIDERS[provider]
        raw_base = body.get("base_url")
        raw_model = body.get("model")
        if raw_base is not None and not isinstance(raw_base, str):
            raise ValueError("base_url must be a string")
        if raw_model is not None and not isinstance(raw_model, str):
            raise ValueError("model must be a string")
        base_url = (raw_base or "").strip() or spec.default_base_url
        model = (raw_model or "").strip() or spec.default_model
        try:
            url = _split(base_url)
            if url.scheme not in {"https", "http"} or (url.scheme == "http" and not loopback(base_url)) or url.username or url.password:
                raise EmbeddingError(f"{ENV_BASE_URL} must be https, or http on a loopback address, without credentials")
            _plain(base_url)
        except EmbeddingError as exc:
            raise ValueError(str(exc)) from None
        if not model or len(model) > 200 or credentials.has_line_break(model):
            raise ValueError(f"{ENV_MODEL} must name a model")

    clear_key = body.get("clear_api_key") is True
    has_api_key_field = "api_key" in body and body["api_key"] is not None
    if has_api_key_field and not isinstance(body["api_key"], str):
        raise ValueError("api_key must be a string")
    raw_key = body["api_key"].strip() if has_api_key_field else None
    drop = clear_key or (has_api_key_field and raw_key == "")
    doc = {
        "provider": provider,
        "base_url": base_url.rstrip("/") if base_url else "",
        "model": model,
    }
    # 키와 그 묶음(주소 · 지문)을 쓰는 동안 다른 저장이 끼지 않는다 - 이 프로세스(`_KEY_LOCK`)와 다른 프로세스(파일 잠금) 모두.
    # 읽는 쪽은 잠그지 않아도 된다: 키 · 설정 사이에서 읽은 짝은 지문이 맞지 않아 키가 어디로도 가지 않는다
    with _KEY_LOCK, filelock.exclusive(_config_lock()):
        previous = _read_config() or {}
        binding = {name: previous[name] for name in (KEY_SAVED_FOR, KEY_FINGERPRINT) if previous.get(name)}
        if drop:
            _drop_key()
            binding = {}
        elif raw_key:
            try:
                _put_key(raw_key)
            except credentials.CredentialError as exc:
                raise ValueError(str(exc)) from None
            # 키는 지금 적은 주소의 것이다 - 다른 주소로 옮기면 다시 넣어야 간다
            binding = {KEY_SAVED_FOR: _bare(base_url), KEY_FINGERPRINT: _fingerprint(raw_key)}
        atomic_io.write_text(_config_path(), json.dumps({**doc, **binding}, ensure_ascii=False, indent=2) + "\n")
    return load_settings()


#: 임베딩 전처리의 판 — 입력을 다르게 다듬게 되면 올린다. 지문이 바뀌어 옛 벡터와 섞이지 않는다
PREPROCESS = 1


def fingerprint(sel: Selection) -> str:
    """이 제공자의 지문 — 끝점 · 모델 · 전처리 판이 다르면 벡터를 비교하지 않는다(PRD §5.1). 키는 들어가지 않는다."""
    import hashlib

    return hashlib.sha256(f"{sel.provider}|{shown_url(sel.base_url) or ''}|{sel.model or ''}|{PREPROCESS}".encode("utf-8")).hexdigest()[:40]


def is_local(sel: Selection) -> bool:
    """돈이 나가지 않는 제공자인가 — Ollama · 루프백 주소의 호환 서버, 시험이 주입한 임베딩(주소가 없다). 분류는 `spend_gate.embedding_billing` 과 같은 쪽이다."""
    return sel.base_url is None or sel.provider == "ollama" or loopback(sel.base_url)


def configured() -> Optional[Embedder]:
    """설정으로 만든 임베딩, 꺼져 있거나 설정이 틀리면 None(의미 검색이 꺼진다)."""
    return selection().embedder


def opted_in() -> bool:
    return selection().opted_in
