"""로컬 모델 하나를 도구로 부른다(Studio 도구의 `model`). 글 하나를 보내고 글 하나를 받는다.

이 PC 의 루프백 모델 서버만 부른다. 키도 파일도 셸도 쓰지 않으므로 부른 만큼 드는 돈이 없고 남는 것이 없다. Labs 의 모델은 사람이 더한 다른 컴퓨터에서 돌
수 있다(D811) - 거기로 가는 글은 부른 에이전트가 고른 것뿐이다. 부를 때마다 그 모델이 지금 거기 있는지 다시 묻고(`local_models.find_model`), 없으면 까닭을 말할 뿐 다른 모델로 넘어가지 않는다."""
from __future__ import annotations

import re
import threading
from typing import Any, Optional

import httpx

from backend import local_models
from backend.local_models import LocalModelError

#: 비용 문의 입구 대장(`spend_gate.ENTRANCES`)이 읽는 칸. `find` 가 이 PC 밖의 주소를 막으므로 유료 제공자로 가는 길이 없다
COST_DOOR = True
#: 글을 받아 글을 내는 역할. 임베딩 · 음성 · 그림 모델은 이 도구가 되지 않는다
TEXT_ROLES = frozenset({local_models.ROLE_AGENT, local_models.ROLE_UTILITY_TEXT})
#: 모델을 메모리에 올리는 시간과 CPU 로 도는 모델까지 기다린다
CALL_TIMEOUT = 300.0
MAX_CALLS = 8
MAX_OUTPUT = 65_536
_THOUGHTS = re.compile(r"\s*<think>.*?</think>\s*", re.DOTALL)
_slots = threading.BoundedSemaphore(MAX_CALLS)


def find(ref: str, *, weights_digest: Optional[str] = None, transport: Optional[httpx.BaseTransport] = None) -> dict[str, Any]:
    """도구로 쓸 수 있는 모델인지까지 본다."""
    row = local_models.find_model(ref, weights_digest=weights_digest, transport=transport)
    if row.get("runs_elsewhere"):
        raise LocalModelError("This model runs on Ollama's servers, not on this computer. Choose another one.")
    if row["role"] not in TEXT_ROLES:
        raise LocalModelError("This model doesn't answer in text. Choose another one.")
    if not (COST_DOOR and local_models.is_loopback_url(row["base_url"])):
        raise LocalModelError("This model isn't on this computer. Choose another one.")
    return row


def _reason(response: httpx.Response) -> str:
    """서버가 말한 까닭 한 줄. 문맥 초과처럼 부른 쪽이 고칠 수 있는 것이 여기 담긴다."""
    try:
        error = response.json().get("error")
        text = error.get("message") if isinstance(error, dict) else error
    except (ValueError, AttributeError):
        text = None
    return " ".join(text.split())[:300] if isinstance(text, str) else ""


def run(ref: str, instructions: str, text: str, *, weights_digest: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None) -> str:
    """지시문과 글을 보내고 답을 돌려준다. 지시문은 도구를 만든 사람의 것이고 글은 부른 에이전트의 것이다."""
    from backend import loopback_peer

    row = find(ref, weights_digest=weights_digest, transport=transport)
    label = local_models.SERVER_LABELS[row["server_kind"]]
    body: dict[str, Any] = {
        "model": row["id"],
        "messages": [*([{"role": "system", "content": instructions}] if instructions.strip() else []), {"role": "user", "content": text}],
        "temperature": 0,           # 같은 글에는 같은 답
        "stream": False,
    }
    if row["supports_thinking"] and row["server_kind"] in ("labs", "ollama"):
        body["reasoning_effort"] = "none"
    if not _slots.acquire(blocking=False):
        raise LocalModelError("Local models are busy with other calls. Try again in a moment.")
    try:
        with httpx.Client(timeout=httpx.Timeout(CALL_TIMEOUT, connect=5.0), transport=transport, follow_redirects=False, trust_env=False,
                          verify=loopback_peer.verify_for_url(row["base_url"], trust_env=False)) as client:
            response = client.post(f"{row['base_url']}/chat/completions", json=body)
    except httpx.TimeoutException:
        raise LocalModelError("The model took too long to answer. Try a shorter text.") from None
    except httpx.HTTPError:
        raise LocalModelError(f"{label} stopped answering. Try again.") from None
    finally:
        _slots.release()
    if response.status_code == 429:
        raise LocalModelError("The model is busy with other calls. Try again in a moment.")
    if response.status_code != 200:
        why = _reason(response)
        raise LocalModelError(f"{label} could not run this model" + (f": {why}" if why else "."))
    try:
        choice = response.json()["choices"][0]
        answer = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LocalModelError(f"{label} sent an answer Nabla can't read.") from None
    answer = _THOUGHTS.sub("", answer, count=1).strip() if isinstance(answer, str) else ""
    if not answer:
        raise LocalModelError("The model gave no answer.")
    cut = choice.get("finish_reason") == "length" or len(answer) > MAX_OUTPUT
    return answer[:MAX_OUTPUT] + ("\n\n[The answer was cut off at the length limit.]" if cut else "")
