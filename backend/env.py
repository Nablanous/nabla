"""NABLA_ROOT/.env 로더 — 의존성 없는 최소 구현.

API 키(DEEPSEEK_API_KEY, GEMINI_API_KEY 등)는 registry/models.json 에 넣지 않고
.env(gitignore)에 둔다. models.json 은 환경변수 **이름**(api_key_env)만 가리킨다.
이미 셸에 설정된 변수는 덮어쓰지 않는다.

**Nabla 가 올린 이름을 기억한다(D117).** `.env` 는 API 키만이 아니라 DB URL(비밀번호를 품는다)·MCP 토큰
(`GITHUB_TOKEN` 류)도 싣는데, 자식 프로세스 환경을 거르는 `cli_common.clean_env` 는 `*_API_KEY` 만 벗겨서
나머지가 `--dangerously-skip-permissions` 로 도는 에이전트의 환경에 그대로 실렸다(2026-09-25 감사:
`NABLA_DATABASE_URL`). 그래서 여기서 올린 이름(과 등록 폼이 올린 이름 — `mark_nabla`)을 모아 두고
`nabla_env_names()` 로 내준다. 사용자가 **셸에서 직접** 설정한 변수는 여기 들지 않는다 — 그것은 그 사람의
환경이다(상속 모드의 "자기 하네스 그대로", D111).
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Iterator, Mapping, MutableMapping, Optional

_loaded = False
_pending_secure_root: Path | None = None
_load_lock = threading.RLock()
_NABLA_NAMES: set[str] = set()
#: 이 프로세스 환경에 Nabla 가 올리는 값과 그 이름 기록(`_NABLA_NAMES`)을 함께 바꾸고 함께 읽는 잠금(#295 리뷰) — 키링이 올린 값의 출처
#: 기억(`provider_keys._PROCESS_LOCK`)도 이 잠금이다. 이름 목록과 환경을 따로 읽으면 그 사이에 처음 올라온 사용자 정의 키(`_API_KEY` 로 끝나지
#: 않는 이름)가 목록에는 없고 환경에는 있어, 자식 환경(`cli_common.clean_env`)과 PATH 펴기(`hostpath.read_persisted_path`)에 실린다. 짧게만 쥔다.
PRIVATE_LOCK = threading.RLock()
#: 누가 올렸든 언제나 Nabla 의 비밀인 이름 — DB URL 은 비밀번호를 품는다(D114·D117).
ALWAYS_PRIVATE = frozenset({"NABLA_DATABASE_URL", "NABLA_TEST_DATABASE_URL", "NABLA_API_TOKEN",
                            "NABLA_TERMINAL_HOOK_KEY", "NABLA_APPROVAL_KEY", "NABLA_SUPABASE_SERVICE_ROLE_KEY"})
#: 한 기능이 소유한 이름의 접두(D182) — 알림 채널의 웹훅 주소 · 비밀(`NOTIFY_<ID>_URL` · `NOTIFY_<ID>_SECRET`)은 그 라우트(사람 확인)만
#: 쓰고 보내는 자리만 읽는다. 일반 쓰기(키 화면 · 등록 폼 · 하네스 · 자격증명 라우트), 이름 선언(모델 · 로스터의 `api_key_env`, MCP 의
#: `env` · `secret_env`, 기억 임베딩의 키 변수 — D175)과 API 어댑터의 키 읽기는 이 이름을 받지 않는다 — 받으면 목적지를 사람 확인 밖에서
#: 바꾸거나 값이 다른 끝점 · 프로세스로 넘어간다. 개인 에이전트 깨우기의 서명 비밀(`WAKE_<ID>_SECRET` · `WAKE_<ID>_PREVIOUS`, D499 · OQ-W27)도
#: 같은 꼴이다 — 그 기능(`backend/pa_wake.py`)만 쓰고 지우고, 서명하는 자리만 읽는다.
OWNED_PREFIXES = ("NOTIFY_", "WAKE_")
#: 소유 접두 → 그 이름을 다루는 화면(사람이 읽는 문장에 쓴다)
OWNERS = {"NOTIFY_": "Settings › Notifications › Notification channels", "WAKE_": "Settings › Agent access › Personal agent wake"}
# owner 주소는 호스트 설정 전용이다. 키 슬롯의 쓰기·지우기와 모델 자격 읽기로 바뀌거나 노출되지 않는다.
OWNED_NAMES = {"NABLA_SUPABASE_SERVICE_ROLE_KEY": "Nabla host policy (unsupported setting)",
               "NABLA_OWNER_EMAIL": "the host's local configuration"}


def is_owned_name(name: object) -> bool:
    """한 기능이 소유한 비밀 이름인가(`OWNED_PREFIXES`). Windows 는 이름의 대소문자를 가리지 않으므로 대문자로 본다."""
    return isinstance(name, str) and (name.upper().startswith(OWNED_PREFIXES) or name.upper() in OWNED_NAMES)


def is_private_name(name: object) -> bool:
    """어느 모델 · 끝점도 키로 쓸 수 없는 이름인가 — 한 기능이 소유한 이름(`is_owned_name`)과 언제나 Nabla 의 비밀인 이름(`ALWAYS_PRIVATE`)."""
    return is_owned_name(name) or (isinstance(name, str) and name.upper() in ALWAYS_PRIVATE)


def owner_of(name: object) -> str:
    """소유 이름을 다루는 화면의 이름 — 소유 이름이 아니면 빈 글자."""
    upper = name.upper() if isinstance(name, str) else ""
    return OWNED_NAMES.get(upper) or next((label for prefix, label in OWNERS.items() if upper.startswith(prefix)), "")


def api_key(name: object) -> str:
    """API 어댑터가 선언된 키 이름(`api.api_key_env`)으로 읽는 값. 소유 이름과 Nabla 자신의 비밀은 키가 아니다 — 모델 · 로스터 항목이 `NOTIFY_*` 나
    `NABLA_API_TOKEN` 을 적어도 빈 값이다(그 값이 그 끝점의 Bearer 로 나가지 않게, D182)."""
    if not isinstance(name, str) or not name or is_private_name(name):
        return ""
    return os.environ.get(name, "")


def _norm(name: str) -> str:
    # Windows 의 환경변수 이름은 대소문자를 가리지 않는다(os.environ 이 대문자로 둔다)
    return name.upper() if os.name == "nt" else name


def mark_nabla(name: str) -> None:
    """Nabla 가 `os.environ` 에 올린 이름을 기록한다 — 자식 프로세스 환경에서 벗길 대상. 값을 올리기 **전에** 부른다(`set_private`)."""
    if name:
        with PRIVATE_LOCK:
            _NABLA_NAMES.add(_norm(name))


def nabla_env_names() -> frozenset[str]:
    """자식 프로세스에 넘기지 않을 Nabla 의 이름들(정규화된 형태). `is_nabla_env` 로 비교한다."""
    with PRIVATE_LOCK:
        return frozenset(_NABLA_NAMES) | frozenset(_norm(n) for n in ALWAYS_PRIVATE)


def set_private(name: str, value: str, *, environ: Optional[MutableMapping[str, str]] = None) -> None:
    """Nabla 의 값 하나를 이 프로세스 환경에 올린다 — 이름을 먼저 적고 값을 뒤에 둔다, 한 잠금 안에서(`private_view` 가 반쯤 올린 것을 보지
    않게). 자식 환경에서 벗길 값(키 저장 · 등록 폼 · 키링의 올리기 · 기억 임베딩의 키)은 이 길로 올린다."""
    target = os.environ if environ is None else environ
    with PRIVATE_LOCK:
        mark_nabla(name)
        target[name] = value


def private_view(environ: Optional[Mapping[str, str]] = None) -> tuple[dict[str, str], frozenset[str]]:
    """(이 프로세스 환경의 사본, Nabla 가 올린 이름의 사본) — 한 잠금 안에서 환경을 먼저, 이름을 뒤에 읽는다. 자식 환경을 거르는 쪽
    (`cli_common.clean_env`)과 저장된 PATH 를 펴는 쪽(`hostpath.read_persisted_path`)이 쓴다(#295 리뷰 — 이름 목록을 먼저 따로 읽으면 그 사이에
    처음 올라온 키가 목록에는 없고 환경에는 있어 그 값이 그대로 실렸다). 잠금을 쥐지 않고 값을 올리는 쪽(`api_keys.set_keys`)도 이름을 먼저
    적으므로, 환경 사본에 보인 값의 이름은 그 뒤에 읽은 이름 사본에 있다."""
    source = os.environ if environ is None else environ
    with PRIVATE_LOCK:
        snapshot = dict(source)
        names = nabla_env_names()
    return snapshot, names


def is_nabla_env(name: str, names: frozenset[str] | None = None) -> bool:
    return _norm(name) in (names if names is not None else nabla_env_names())


def iter_dotenv(text: str) -> Iterator[tuple[str, str]]:
    """`KEY=VALUE` 줄을 순서대로 풀어나간다(#주석·빈 줄·`=` 없는 줄 무시)."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if key:
            yield key, val


def parse_dotenv(text: str) -> dict[str, str]:
    """`load_env` 와 **같은 규칙**으로 해석 — 기동·설정 화면(`api_keys`)·자격증명(`credentials`)이 한 파서를 쓴다."""
    return dict(iter_dotenv(text))


def read_dotenv(path: Path) -> dict[str, str]:
    """dotenv 파일 하나를 읽어 `{KEY: VALUE}` 사전을 돌려준다. 없거나 못 읽으면 `{}`."""
    if not path.is_file():
        return {}
    try:
        return parse_dotenv(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return {}


def mask_secret(value: str) -> str:
    """꼬리 4자만 남긴다. 짧은 값은 길이도 흘리지 않게 통째로 가린다."""
    v = (value or "").strip()
    return "•" * 8 if len(v) <= 8 else "•" * 8 + v[-4:]


_parse = parse_dotenv
_read = read_dotenv
mask = mask_secret


def load_env(root: Path | None = None) -> None:
    """CLI에서 셸 > .env > 키링 순서로 환경을 한 번 준비한다."""
    load_dotenv(root)
    hydrate_secure_keys()


def load_dotenv(root: Path | None = None) -> None:
    """앱을 지을 때 필요한 .env만 먼저 읽는다."""
    global _loaded, _pending_secure_root
    with _load_lock:
        if _loaded:
            return
        if root is None:
            raw = os.environ.get("NABLA_ROOT")
            root = Path(raw) if raw is not None else Path(__file__).resolve().parents[1]
        root = Path(root)
        _load_dotenv(root / ".env")
        _pending_secure_root = root
        _loaded = True


def hydrate_secure_keys() -> None:
    """.env를 읽은 뿌리의 OS 키링을 한 번 준비한다."""
    global _pending_secure_root
    with _load_lock:
        root, _pending_secure_root = _pending_secure_root, None
        if root is not None:
            _load_secure_keys(root)


def _load_dotenv(p: Path) -> None:
    if not p.is_file():
        return
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    for key, val in iter_dotenv(text):
        with PRIVATE_LOCK:
            if key not in os.environ:
                set_private(key, val)


def _load_secure_keys(root: Path) -> None:
    """키링의 API 키를 올린다(`provider_keys.hydrate`). 무엇이 실패해도 서버 기동을 막지 않고, 값은 로그에 남기지 않는다."""
    try:
        from backend import provider_keys

        provider_keys.hydrate(root=root)
    except Exception as exc:  # noqa: BLE001 — 키링 없이도 `.env` · 셸의 키로 돈다
        import logging

        logging.getLogger("nabla.env").warning("could not read API keys from secure storage (%s)", type(exc).__name__)

