"""기억 항목의 값 검사(D175) — DB 없이. 표의 CHECK 와 같은 이름을 쓰는지, 본문 · 꼬리표 · 과제 열쇠의 규칙, 중복 판정의 정규화."""
from __future__ import annotations

import random
import unicodedata
from difflib import SequenceMatcher

import pytest

from backend import db
from backend.memory import models
from backend.memory.models import (MemoryInvalid, body_hash, check_body, check_importance, check_tags, check_task_id,
                                   echo_normalize, is_echo, normalize, write_request)


def test_the_names_are_the_table_check_values():
    """표의 CHECK 와 같은 값이어야 한다 — 한쪽만 고치면 쓰기가 DB 에서 거절된다."""
    assert models.SCOPES == db.MEMORY_SCOPES == ("personal", "task", "agent", "workspace", "org")
    assert models.CORE_SCOPES == ("personal", "task", "agent")
    assert models.STATUSES == ("inferred", "confirmed", "retired")
    assert models.KINDS == ("semantic", "episodic")
    assert models.ORIGINS == ("human", "agent_api", "run_promotion", "import")
    constraints = {c.name: str(c.sqltext) for c in db.memory_entries.constraints if c.name}
    assert "'workspace'" in constraints["ck_memory_entries_scope"] and "'org'" in constraints["ck_memory_entries_scope"]


def test_body_is_trimmed_capped_and_never_empty():
    assert check_body("  one fact  ") == "one fact"
    assert check_body("a\x00b") == "ab"
    for bad in ("", "   ", None, 3):
        with pytest.raises(MemoryInvalid):
            check_body(bad)
    with pytest.raises(MemoryInvalid, match="one fact or decision"):
        check_body("x" * (models.BODY_MAX + 1))


def test_tags_fold_case_drop_duplicates_and_refuse_spaces():
    assert check_tags(["Deploy", "deploy", " 배포 "]) == ["deploy", "배포"]
    assert check_tags("a,b,,a") == ["a", "b"]
    assert check_tags(None) == []
    for bad in (["has space"], [3], ["x" * 49], {"not": "a list"}):
        with pytest.raises(MemoryInvalid):
            check_tags(bad)
    with pytest.raises(MemoryInvalid, match="at most"):
        check_tags([f"t{i}" for i in range(17)])


def test_importance_is_a_number_from_zero_to_one():
    assert check_importance(None) == 0.5
    assert check_importance(1) == 1.0
    for bad in (-0.1, 1.5, True, "0.3"):
        with pytest.raises(MemoryInvalid):
            check_importance(bad)


@pytest.mark.parametrize("value", ["task_" + "a" * 32, "run:3f2a9c1b77aa", "chat:20261012-223000-ab12"])
def test_task_keys_are_inbox_tasks_or_implicit_run_and_chat_tasks(value):
    assert check_task_id(value) == value


@pytest.mark.parametrize("value", ["task_123", "run:", "chat:../x", "../task", "RUN:abc", "task_" + "A" * 32])
def test_other_task_keys_are_refused(value):
    with pytest.raises(MemoryInvalid):
        check_task_id(value)


def test_the_dedupe_hash_folds_only_what_cannot_change_the_meaning():
    """합치기의 비교 꼴은 NFC · 줄 끝 · 앞뒤 공백만 접는다 — 같은 글자의 다른 부호화와 보이지 않는 차이뿐이다."""
    assert body_hash("Deploy window is Thursday") == body_hash("  Deploy window is Thursday \n")
    assert body_hash("line one\r\nline two") == body_hash("line one\nline two") == body_hash("line one\rline two")
    assert body_hash("caf\u00e9") == body_hash("cafe\u0301")              # 합성 문자와 결합 부호 — 같은 글자다
    assert normalize("  x\r\ny  ") == "x\ny"


def test_anything_that_can_carry_meaning_keeps_two_texts_apart():
    """대소문자 · 너비 · 구두점 · 기호 · 이모지는 뜻이다 — 낱말만 비교하던 판은 아래 쌍을 합쳐 정정을 버렸다(교차 검토 2차 P0-1),
    근접 판정은 부정을 합쳤다(1차 P0-1)."""
    different = [("Allow access when x < 0.", "Allow access when x > 0."),
                 ("Use C++ for the driver.", "Use C# for the driver."),
                 ("Approval: \u2705", "Approval: \u274c"),
                 ("배포 승인: \u2705", "배포 승인: \u274c"),
                 ("发布审批: \u2705", "发布审批: \u274c"),
                 ("Customer data may be shared with vendors", "Customer data may not be shared with vendors"),
                 ("Budget limit is 1.2 million", "Budget limit is 12 million"),
                 ("Deploy on Friday.", "Deploy on Friday?"),
                 ("Use pnpm, not npm", "use pnpm, not npm"),                     # 대소문자
                 ("GET /api/Users returns 200", "GET /api/users returns 200"),   # URL 경로의 대소문자
                 ("Call MyClient.Init()", "Call myclient.init()"),             # 코드 식별자
                 ("x\u00b2 grows", "x2 grows"),                                  # NFKC 라면 같아졌다
                 ("\uff21\uff22\uff23 is the code", "ABC is the code"),          # 전각 · 반각
                 ("배포 일정은 목요일 오후 두시", "배포 일정은 목요일 오후 두 시")]
    for a, b in different:
        assert body_hash(a) != body_hash(b), (a, b)


def test_echo_guard_catches_normalized_and_near_duplicate_echoes_without_merging_corrections():
    """메아리 막이는 꾸러미 말머리 · 문장 첫 글자 대소문자 · 공백 · 끝 마침표 · 관사(a/an/the) · 단복수 차이는 같은 기억으로 알아보고,
    연산자 · 기호 · 부정 · 숫자 · 물음표 · 한정어 · 논리 연산자(and/or) · 경로/식별자 대소문자가 바뀐 정정은 절대로 메아리로 보지 않는다."""
    base = "The staging database lives on host db-stage-02 in the Seoul region."
    assert echo_normalize(base) == echo_normalize("the staging database lives on host db-stage-02 in the Seoul region!")
    assert echo_normalize(base) == echo_normalize("- [inferred · personal · claude]  The staging database   lives on host db-stage-02 in the Seoul region")
    assert echo_normalize(base) == echo_normalize('"The staging database lives on host db-stage-02 in the Seoul region."')
    assert is_echo("Staging database lives on host db-stage-02 in Seoul region", base)
    assert is_echo("The staging databases live on host db-stage-02 in the Seoul region.", base)
    for old, fix in [("Allow access when x < 0.", "Allow access when x > 0."),
                     ("Use C++ for the driver.", "Use C# for the driver."),
                     ("Approval: \u2705", "Approval: \u274c"),
                     ("Customer data may be shared with vendors", "Customer data may not be shared with vendors"),
                     ("Customer data may only be shared with approved vendors", "Customer data may be shared with vendors"),
                     ("Require approval from Alice or Bob", "Require approval from Alice and Bob"),
                     ("Use /api/Admin for billing requests", "Use /api/admin for billing requests"),
                     ("Call MyClient.Init() before connect", "Call myclient.init() before connect"),
                     ("Use pnpm, not npm", "Use PNPM, not npm"),
                     ("권한은 관리자만 변경한다", "권한은 관리자가 변경한다"),
                     ("권한은 관리자도 변경한다", "권한은 관리자가 변경한다"),
                     ("Budget limit is 1.2 million", "Budget limit is 12 million"),
                     ("The billing API listens on port 8001, not 8000.", "The billing API listens on port 8000, not 8001."),
                     ("Deploy on Friday.", "Deploy on Friday?"),
                     ("The staging database lives on host db-stage-02 in the Tokyo region.", base)]:
        assert echo_normalize(old) != echo_normalize(fix), (old, fix)
        assert not is_echo(fix, old), (old, fix)
        assert not is_echo(old, fix), (old, fix)


def _is_echo_in_the_first_order(new_body: str, existing_body: str) -> bool:
    """`is_echo` 의 규칙을 적힌 순서대로 하나씩 재는 기준 — 글자마다 갈래를 묻고, 견줄 때마다 두 글을 처음부터 잰다."""
    na, nb = echo_normalize(new_body), echo_normalize(existing_body)
    if not na or not nb:
        return False
    if na == nb:
        return True

    def symbols(text: str) -> tuple[str, ...]:
        return tuple(ch for ch in text if ch in "<>=+#?/\\%$&|^~@,;:!()[]{}" or unicodedata.category(ch).startswith("S")
                     or unicodedata.category(ch) == "No" or 0xFF01 <= ord(ch) <= 0xFF5E)

    if (symbols(na) != symbols(nb) or models._numbers(na) != models._numbers(nb)
            or models._tech_tokens(na) != models._tech_tokens(nb) or models._negations(na) != models._negations(nb)):
        return False
    if models._has_opposite({w.lower() for w in models._WORD_RE.findall(na)}, {w.lower() for w in models._WORD_RE.findall(nb)}):
        return False
    wa, wb = models._content_words(na), models._content_words(nb)
    if not wa or len(wa) != len(wb) or not all(models._word_equiv(x, y) for x, y in zip(wa, wb)):
        return False
    return SequenceMatcher(None, na, nb).ratio() >= 0.78


@pytest.mark.parametrize("seed", range(12))
def test_the_cheaper_order_gives_the_same_answer(seed):
    """견주는 순서와 한 번만 재기(`Echo`)는 답을 바꾸지 않는다 — 낱말 하나 · 기호 하나 · 굴절 하나만 다른 짝을 많이 만들어 기준과 견준다."""
    rng = random.Random(seed)
    words = ("the staging database databases box boxes is are not never enabled disabled on off open close port 8443 v1.2 v1.3 /api/Admin /api/admin "
             "MyClient.Init() myclient x<0 x>0 C++ C# ✅ ❌ x² ＡＢＣ 권한은 관리자만 관리자가 안 못 (see below) and or a an city cities").split(" ")
    swaps = {"database": "databases", "box": "boxes", "city": "cities", "enabled": "disabled", "✅": "❌", "v1.2": "v1.3", "the": "a", "관리자만": "관리자가", "x<0": "x>0"}
    seen = {True: 0, False: 0}
    for _ in range(400):
        old = [rng.choice(words) for _ in range(rng.randint(1, 14))]
        new = list(old)
        for _ in range(rng.randint(0, 2)):
            at = rng.randrange(len(new))
            change = rng.random()
            if change < 0.5:
                new[at] = swaps.get(new[at], new[at])
            elif change < 0.7:
                new[at] = rng.choice(words)
            elif change < 0.85:
                new.insert(at, rng.choice(("the", "a", "an", "not", "only")))
            elif len(new) > 1:
                del new[at]
        a, b = " ".join(new) + rng.choice(("", ".", "?", "!")), rng.choice(("", "- ", "[inferred · personal · x] ")) + " ".join(old) + rng.choice(("", "."))
        want = _is_echo_in_the_first_order(a, b)
        assert is_echo(a, b) == want, (a, b)
        assert is_echo(b, a) == _is_echo_in_the_first_order(b, a), (b, a)
        seen[want] += 1
    assert min(seen.values()) > 20, seen


def test_a_write_takes_no_provenance_from_the_caller():
    """출처는 서버가 찍는다(#37 §8.3) — 본문에 agent · person · session 을 실으면 거절한다."""
    req = write_request({"scope": "task", "body": "fact", "task_id": "run:abc", "tags": ["X"], "importance": 0.9})
    assert (req.scope, req.body, req.task_id, req.tags, req.importance, req.kind) == ("task", "fact", "run:abc", ["x"], 0.9, "semantic")
    for field in ("agent", "person", "by_agent", "session_id", "origin", "status", "created_at"):
        with pytest.raises(MemoryInvalid, match="provenance is set by Nabla"):
            write_request({"body": "fact", field: "spoofed"})
    assert write_request({"body": "fact"}).scope == "personal"
    with pytest.raises(MemoryInvalid):
        write_request({"body": "fact", "scope": "project"})
    with pytest.raises(MemoryInvalid):
        write_request(["not", "an", "object"])
