"""화면 스크랩은 **타이핑한 본문의 끝**이 되비친 자리 뒤에서만 답을 찾는다 (D116, R-1c).

실모델 run 82b3d2feaf65 에서 kimi 의 TUI 가 프롬프트를 되비쳤고, 스크랩은 메아리의 앞머리(첫 80자)를 한 행에서
못 찾아 화면 전체를 답으로 냈다 — 그 안의 출력 계약 절 스키마 JSON 이 판정으로 파싱됐다. 노드 프롬프트는 늘
`## 출력 형식 (Output Contract)` 절로 끝나므로 그 절의 마지막 메아리 행 뒤만 답이다. 메아리 뒤가 비었으면 답이 없다.
"""
from __future__ import annotations

import json

from backend.executor.output_parser import parse_output
from backend.executor.prompt_composer import compose_prompt
from backend.terminal import scrape

from _m2_helpers import REGISTRY

E = chr(27)
SCHEMA = {"verdict": "pass|fail", "failed_items": "list", "feedback": "str"}


def _at(row: int, col: int, text: str) -> str:
    return f"{E}[{row};{col}H{text}"


def _body() -> str:
    node = {"id": "verifier", "role_prompt": "세 풀이자의 답을 다시 계산해 대조하라.",
            "output_contract": "structured_json", "output_schema": SCHEMA}
    return compose_prompt(node, "[solver 의 출력]\n1591", registry_dir=REGISTRY, include_isolation_header=False,
                          task_context="### 원 질문(Query)\n37 × 43 = ?")


def _echo_rows(body: str) -> list[str]:
    """TUI 가 되비친 모양 — 테두리 레일(`│`)을 두르고, 굵은 글씨 별표를 먹고, 긴 줄은 70자에서 접는다."""
    out: list[str] = []
    for ln in body.splitlines():
        ln = ln.replace("**", "")
        while len(ln) > 70:
            out.append("│ " + ln[:70])
            ln = ln[70:]
        out.append("│ " + ln)
    return out


def _screen(rows: list[str]) -> str:
    return E + "[2J" + "".join(_at(i + 1, 1, r) for i, r in enumerate(rows))


def test_the_answer_is_taken_from_after_the_echoed_output_contract():
    body = _body()
    answer = {"verdict": "fail", "failed_items": ["solver_b q1"], "feedback": "37×43 is 1591"}
    rows = _echo_rows(body)[-14:] + ["", json.dumps(answer, ensure_ascii=False)]
    out = scrape.answer(_screen(rows), prompt=body, cols=100, rows=40)
    assert out["confidence"] == "high", out
    assert "pass|fail" not in out["text"], "되비친 스키마가 답에 섞였다"
    parsed = parse_output(out["text"], "structured_json", SCHEMA)
    assert parsed.ok and parsed.value["verdict"] == "fail"


def test_an_echo_with_nothing_after_it_is_no_answer_rather_than_the_prompt():
    """벤더가 턴을 오류로 닫으면 화면에는 되비친 프롬프트만 남는다 — 그것을 답인 척 주지 않는다."""
    body = _body()
    out = scrape.answer(_screen(_echo_rows(body)[-14:]), prompt=body, cols=100, rows=40)
    assert out["text"] == "" and out["confidence"] == "none"
    assert "pass|fail" in out["screen"], "화면 전체는 사람이 볼 수 있게 그대로 남는다"


def test_an_answer_quoting_a_line_of_the_upstream_input_is_not_cut():
    """메아리 판정은 본문의 **끝 절**만 쓴다 — 답이 입력 구역의 줄(상류 출력)을 인용해도 답 첫머리를 자르지 않는다."""
    body = _body()
    rows = _echo_rows(body)[-14:] + ["", "[solver 의 출력] 1591 을 다시 계산했다", "verdict pass"]
    out = scrape.answer(_screen(rows), prompt=body, cols=100, rows=40)
    assert out["text"].startswith("[solver 의 출력] 1591"), out["text"]


# ── 배선: send 가 스크랩에 **타이핑한 본문 그대로**를 넘기는가(2차 감사 테스트 품질) ─────────────
def test_send_hands_the_scrape_the_typed_body_with_preamble_and_turn_mark(tmp_path, monkeypatch):
    """메아리 끝은 타이핑한 본문(정체성 프리앰블 + 프롬프트 + 턴 표지)으로 찾는다 — 노드 프롬프트만 넘기면 짧은 본문에서
    프리앰블 메아리를 못 가리고, 표지 줄이 답 첫머리에 남는다. 실 TUI 는 안 띄운다."""
    import asyncio

    from backend import answer_source
    from backend.executor.sessions import PtySession
    from backend.terminal import idle

    class _T:
        id = "t"
        cols, rows = 120, 32
        alive = True
        exit_note = None
        turn = turn_at = None
        typed = ""

        def buffer(self):
            return E + "[1;1H" + "done"

        def write(self, data):
            self.typed += data

        def subscribe(self):
            return None

        def unsubscribe(self, q):
            return None

    seen = {}
    real = scrape.answer

    def spy(stream, *, prompt=None, **kw):
        seen["prompt"] = prompt
        return real(stream, prompt=prompt, **kw)

    async def wait_idle(session, **kw):
        return "idle"

    monkeypatch.setattr(scrape, "answer", spy)
    monkeypatch.setattr(idle, "wait_idle", wait_idle)
    monkeypatch.setattr(answer_source, "read", lambda *a, **k: None)
    monkeypatch.setattr(PtySession, "READER_GRACE_S", 0.0)
    row = {"id": "kimi", "detect": "kimi", "launch": ["kimi"], "inject": "stdin-after-start"}
    sess = PtySession(row, api_base=None)
    sess.session = term = _T()
    asyncio.run(sess.send(_body(), {"id": "verifier"}, tmp_path, system_prompt="IDENTITY", context_md="ROLE"))
    typed = term.typed.removeprefix("\x1b[200~").removesuffix("\r").removesuffix("\x1b[201~")
    assert seen["prompt"] == typed, "스크랩이 타이핑한 본문이 아닌 것을 받았다"
    assert typed.startswith("IDENTITY\n\nROLE\n\n") and answer_source.TURN_MARK_RE.search(typed.splitlines()[-1])
