"""발신되는 실행 이벤트에는 반드시 소비처가 있어야 한다.

`branch`(D33)와 `model_fallback`(D38)이 발신만 되고 CLI·프런트 어디서도 안 읽히는
상태로 몇 주간 출하돼 있었다 — 조건 분기와 실행 중 모델 전환은 **결과 해석에 직접
영향을 주는데** 사후에 알 방법이 없었다는 뜻이다.

이 테스트는 엔진의 `_emit("...")` 리터럴을 긁어 각 이벤트가 최소 한 곳에서 소비되는지
확인한다. 새 이벤트를 추가하고 아무도 안 보면 여기서 깨진다.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from _optional import withheld
from _paths import REPO_ROOT


ROOT = REPO_ROOT
SWARM = ROOT / "backend" / "executor" / "swarm_engine.py"            # 공개판에는 없다(D807)
ENGINES = [ROOT / "backend" / "executor" / "team_runner.py", *([] if withheld("backend/executor/swarm_engine.py") else [SWARM])]
# Nabla 의 Chat 화면이 그리던 채팅 이벤트 로그(`components/chat/AssistantMessage.jsx` 의 eventLine)는 그 화면과 함께 걷었다(D654) -
# 웹에서 run 의 이벤트는 Runs 의 그래프(ExecutionView)가 읽는다.
CONSUMERS = [
    ROOT / "backend" / "cli.py",                    # 터미널 진행 표시
    ROOT / "frontend" / "src" / "components" / "ExecutionView.jsx",  # 그래프 하이라이트
    ROOT / "backend" / "runs_api.py",               # WS 스트림/결과 처리·/runs/active(main.py 에서 분리)
    ROOT / "backend" / "run_manager.py",            # 이벤트 접기(ActivityFold)·run_error
]

# 스트림 프로토콜의 뼈대라 별도 표시가 필요 없는 것들 — 소비처는 이벤트 이름이 아니라
# 스트림 자체를 다룬다(run_start/run_end 는 useRun 이 생명주기로 처리).
LIFECYCLE = {"run_start", "run_end"}


def _emitted_events() -> set[str]:
    src = "\n".join(p.read_text(encoding="utf-8") for p in ENGINES)
    return set(re.findall(r'_emit\(\s*["\']([a-z_]+)["\']', src))


def _consumer_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in CONSUMERS if p.is_file())


def test_engine_emits_events():
    """정규식이 헛돌지 않는지 — 이벤트를 하나도 못 찾으면 이 테스트 전체가 무의미해진다."""
    assert len(_emitted_events()) >= 10
    assert ("swarm" in _emitted_events()) == (SWARM in ENGINES)


@pytest.mark.parametrize("event", sorted(_emitted_events() - LIFECYCLE))
def test_every_event_has_a_consumer(event: str):
    text = _consumer_text()
    assert f'"{event}"' in text or f"'{event}'" in text, (
        f"이벤트 '{event}' 를 읽는 곳이 없다 — 발신만 되고 아무도 안 보는 상태다. "
        f"cli.py 의 _print_event 나 프런트 eventLine 에 추가하거나, "
        f"의도적으로 내부용이면 이 테스트의 LIFECYCLE 에 넣고 이유를 적을 것."
    )


def test_branch_and_model_fallback_are_consumed():
    """회귀 방지 — 이 둘이 정확히 이 테스트가 잡아낸 사례다."""
    text = _consumer_text()
    for event in ("branch", "model_fallback"):
        assert f'"{event}"' in text or f"'{event}'" in text


@pytest.mark.parametrize("consumer", CONSUMERS)
def test_permission_events_have_all_surface_consumers(consumer):
    text = consumer.read_text(encoding="utf-8")
    for event in ("permission_required", "permission_resolved"):
        assert event in text, (event, consumer)


def test_cli_progress_glyphs_unchanged():
    """rocket-designer 가 stderr 를 정규식 파싱한다 — 기존 마커를 바꾸면 외부 앱이 깨진다.

    새 이벤트는 **새 글리프로 추가**해야 하고 기존 줄 형식은 건드리면 안 된다.
    """
    src = (ROOT / "backend" / "cli.py").read_text(encoding="utf-8")
    for glyph in ("▸", "✓", "✗", "↺", "⑃", "❖"):
        assert glyph in src, f"기존 진행 표시 글리프 {glyph} 가 사라졌다"
