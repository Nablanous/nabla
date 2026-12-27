"""요청 본문에 싣는 그림(D585) — 파일 도구가 없는 API 에이전트의 Chat 첨부.

CLI 에이전트는 첨부를 작업 폴더에 복사하고 자기 도구로 연다(`TeamRunner._prepare_workspace`). API 어댑터(`openai_compat` · `anthropic`)에는 그 길이
없으므로, 그 호출의 모델이 그림을 읽는다고 카탈로그가 적었으면(`images`) 첨부 가운데 그림을 벤더의 그림 칸으로 요청에 싣는다. 이 모듈이 정하는 것:

- **어느 호출이 싣는가** — 어댑터가 그림 칸을 짓고(`Adapter.inline_images`) 그 호출의 모델이 그림을 읽는다(`catalog.combos[모델].images is True`).
  러너는 실제로 도는 어댑터 인스턴스로(`call_takes_images`), Chat 라우트는 엔트리의 어댑터 클래스로(`takes_images`) 같은 규칙을 잰다.
- **무엇을 싣는가** — 파일 머리 바이트로 가린 PNG · JPEG 만(`media_type`). 다섯 벤더가 모두 받는 형식이다: xAI 는 jpg · png 만, Gemini 는 GIF 를
  받지 않고, Claude · OpenAI · DeepSeek 는 둘 다 받는다(2026-11-05 각 벤더의 그림 입력 문서). 확장자는 믿지 않는다.
- **얼마나 싣는가** — 장당 5MB · 합계 10MB · 10장. Claude API 의 장당 한도(base64 10MB)와 Gemini 의 요청 한도(인라인 포함 20MB) 안에 든다.
- **비용 문이 한 장을 몇 토큰으로 예약하는가** — 끝점이 밝힌 장당 최댓값(`tokens_per_image`), 없으면 `TOKEN_CEILING`. 본문의 base64 바이트 수로 재면 1MB 그림
  하나가 130만 토큰이 되어 하루 상한에 걸린다.
"""
from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any, NamedTuple, Optional

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 10
#: 그림 한 장이 쓸 수 있는 입력 토큰의 위 끝 — 벤더 문서의 최댓값(Claude 4,784 · DeepSeek 1,024 · OpenAI 의 기본 detail 은 30,000 패치 × 모델 배수
#: 1.2 = 36,000)보다 넉넉하게 잡는다. 배수를 밝히지 않은 모델이 이보다 더 쓰면 비용 문은 정산에서 초과분을 적는다(`spend_guard.Guard.overrun`).
TOKEN_CEILING = 64_000
#: 사람이 읽는 형식 이름 — 거절 문구와 화면의 안내가 같은 말을 쓴다
FORMATS = "PNG or JPEG"
_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))
#: 업로드가 붙이는 앞머리(`files_api.upload_file` 의 `<8자 hex>_`) — 거절 문구는 사람이 고른 이름으로 말한다
_UPLOAD_PREFIX = re.compile(r"^[0-9a-f]{8}_")


class InlineImage(NamedTuple):
    """요청에 실을 그림 한 장 — 어댑터가 벤더의 칸(`image_url` 의 data URL · `image` 의 base64 source)으로 옮긴다."""
    name: str
    media_type: str
    data: str


def tokens_per_image(entry: Optional[dict[str, Any]]) -> int:
    """비용 문이 그림 한 장을 예약하는 토큰 — 그 행의 끝점이 밝힌 장당 최댓값(`catalog.image_tokens`: Claude API 4,784 · DeepSeek 1,024), 없으면 `TOKEN_CEILING`.
    공용 상한 하나로만 재면 장당 1천 토큰 남짓을 쓰는 모델의 턴이 그림 몇 장에 승인액을 넘어 거절된다."""
    value = ((entry or {}).get("catalog") or {}).get("image_tokens")
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else TOKEN_CEILING


def media_type(path: Path) -> Optional[str]:
    """파일 머리 바이트로 읽은 형식(`image/png` · `image/jpeg`), 그 밖이거나 못 읽으면 None."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    return next((mime for magic, mime in _MAGIC if head.startswith(magic)), None)


def call_model(entry: dict[str, Any], node_model: Optional[dict[str, Any]] = None) -> str:
    """그 호출이 부를 모델 이름 — 노드의 `submodel`, 없으면 행의 `api.model`, 그것도 없으면 행 id. 두 API 어댑터의 규칙과 같다."""
    return str((node_model or {}).get("submodel") or (entry.get("api") or {}).get("model") or entry.get("id") or "")


def model_takes_images(entry: Optional[dict[str, Any]], model: str) -> bool:
    """카탈로그가 그 모델이 그림을 읽는다고 적었는가(`images` 가 true). 모르는 모델(null · 칸 없음)은 받지 않는 것으로 다룬다."""
    combos = ((entry or {}).get("catalog") or {}).get("combos") or {}
    return isinstance(combos.get(model), dict) and combos[model].get("images") is True


def takes_images(entry: Optional[dict[str, Any]], node_model: Optional[dict[str, Any]] = None) -> bool:
    """이 엔트리 · 노드 모델로 도는 호출이 그림을 요청에 싣는가 — 엔트리의 어댑터 클래스로 잰다(어댑터를 만들지 않는다)."""
    if not isinstance(entry, dict):
        return False
    from backend.executor import adapters

    return adapters.inline_images(entry) and model_takes_images(entry, call_model(entry, node_model))


def call_takes_images(adapter: Any, entry: Optional[dict[str, Any]], node_model: Optional[dict[str, Any]] = None) -> bool:
    """러너의 판정 — 실제로 그 호출을 받을 어댑터 인스턴스가 그림 칸을 짓는가(mock · 시험 대역은 짓지 않는다)와 그 모델이 그림을 읽는가."""
    return bool(getattr(adapter, "inline_images", False)) and isinstance(entry, dict) and model_takes_images(entry, call_model(entry, node_model))


def refusal(paths: list[Path], name: str = "This agent") -> Optional[str]:
    """그림만 받는 상대에게 이 첨부를 보낼 수 없는 까닭 — 없으면 None. 화면의 막힘(`lib/chatComposer.js` 의 `inlineProblem`)과 같은 규칙 · 같은 문장을 서버가 다시 잰다."""
    total = 0
    if len(paths) > MAX_IMAGES:
        return f"{name} takes at most {MAX_IMAGES} images in one message."
    for p in paths:
        shown = _UPLOAD_PREFIX.sub("", p.name)
        if media_type(p) is None:
            return f"{name} can only read {FORMATS} images. Remove {shown} to send."
        size = p.stat().st_size
        if size > MAX_IMAGE_BYTES:
            return f"{shown} is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB. Send a smaller image."
        total += size
    if total > MAX_TOTAL_BYTES:
        return f"These images add up to more than {MAX_TOTAL_BYTES // (1024 * 1024)} MB. Send fewer or smaller images."
    return None


def load(paths: list[Path]) -> list[InlineImage]:
    """실을 그림 — 형식을 가린 PNG · JPEG 만, 한도 안에서 앞에서부터. 한도를 넘는 것은 싣지 않는다(라우트가 먼저 거절하므로 여기 오는 일은 노드 단 첨부뿐이다)."""
    out: list[InlineImage] = []
    total = 0
    for p in paths:
        mime = media_type(p)
        if mime is None or len(out) >= MAX_IMAGES:
            continue
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        if len(raw) > MAX_IMAGE_BYTES or total + len(raw) > MAX_TOTAL_BYTES:
            continue
        total += len(raw)
        out.append(InlineImage(p.name, mime, base64.b64encode(raw).decode("ascii")))
    return out
