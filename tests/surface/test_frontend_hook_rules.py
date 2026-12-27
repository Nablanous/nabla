"""React Rules of Hooks 정적 검사 — 조기 return 뒤에 훅이 오는 배치를 막는다.

2026-07-31 회귀: Chat.jsx 의 AssistantMessage 가 `if (msg.pending) return …` 조기 반환
아래에 useMemo 2개를 갖고 있었다. 같은 인스턴스가 pending → run 부착으로 전이할 때
훅 개수가 6→8 로 늘어 React 가 "Rendered more hooks than during the previous render" 로
**트리를 통째 언마운트**했다 — 사용자에겐 그냥 화면이 검게 꺼지는 것으로 보였다.

이 저장소엔 eslint(react-hooks/rules-of-hooks)가 없어서 이 클래스를 잡는 그물이 하나도
없었다. 새 의존성 없이 pytest 그물 안에서 같은 것을 잡는다.

들여쓰기 2칸 = 컴포넌트 본문 최상위라는 이 코드베이스의 규약에 기댄다. 중첩 블록 안의
return(4칸 이상)이나 컴포넌트 안에 정의된 헬퍼 함수의 return 은 대상이 아니다.
"""
from __future__ import annotations

import re
from pathlib import Path

from _paths import REPO_ROOT


SRC = REPO_ROOT / "frontend" / "src"

# 컴포넌트 본문 최상위(2칸) 의 조기 return — `  return …` 또는 `  if (…) return …`
_TOP_RETURN = re.compile(r"^ {2}(if\s*\(.*\)\s*)?return\b")
# 컴포넌트 본문 최상위(2칸) 의 훅 호출 — `  const x = useMemo(` / `  useEffect(` 등
_TOP_HOOK = re.compile(r"^ {2}(const\s+[^=]+=\s*)?use[A-Z]\w*\s*\(")
# 컴포넌트·커스텀 훅 선언(0칸) — function Foo( / export function Foo( / const Foo = (…) => / const Foo = memo((…) => / memo(function Foo( / forwardRef((…) =>
# / function useFoo( / const useFoo = (…) =>. 커스텀 훅도 한 단위다(2026-09-27): 예전엔 대문자 선언만 경계로 봐서, 파일 중간의
# `function useX()` 본문이 바로 위 컴포넌트에 붙어 그 컴포넌트의 return 뒤 훅으로 잘못 걸렸다. 훅 안의 조기 return 도 같은 병이라
# 한 단위로 재는 것이 맞다.
_COMPONENT = re.compile(
    r"^(?:export\s+)?(?:default\s+)?function\s+([A-Z]\w*|use[A-Z]\w*)\s*\("
    r"|^(?:export\s+)?const\s+([A-Z]\w*|use[A-Z]\w*)\s*=\s*(?:(?:memo|forwardRef)\s*\(\s*)?(?:function\b[^(]*)?[({]")


def _violations(text: str, label: str) -> list[str]:
    """조기 return **뒤**에 최상위 훅이 오는 컴포넌트를 찾는다."""
    out: list[str] = []
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if _COMPONENT.match(ln)]
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        body = lines[start:end]
        name = (_COMPONENT.match(lines[start]).group(1)
                or _COMPONENT.match(lines[start]).group(2))
        first_return = next((i for i, ln in enumerate(body) if _TOP_RETURN.match(ln)), None)
        if first_return is None:
            continue
        for i in range(first_return + 1, len(body)):
            if _TOP_HOOK.match(body[i]):
                out.append(f"{label}:{start + i + 1} {name}() — "
                           f"{start + first_return + 1}행 조기 return 뒤의 훅: {body[i].strip()}")
                break
    return out


def test_detector_catches_the_known_regression():
    """그물이 실제로 작동하는지 자기검증 — 안 터지는 검사는 없느니만 못하다."""
    bad = """
function AssistantMessage({ msg, run }) {
  const [view, setView] = useState(null)
  useEffect(() => {}, [])
  if (msg.pending) return <div>pending</div>
  const selIds = useMemo(() => [], [])
  return <div>{selIds}</div>
}
"""
    hits = _violations(bad, "synthetic")
    assert len(hits) == 1 and "AssistantMessage" in hits[0], hits

    good = """
function AssistantMessage({ msg, run }) {
  const [view, setView] = useState(null)
  useEffect(() => {}, [])
  const selIds = useMemo(() => [], [])
  if (msg.pending) return <div>pending</div>
  return <div>{selIds}</div>
}
"""
    assert _violations(good, "synthetic") == []

    # 커스텀 훅은 자기 단위다 — 위 컴포넌트의 return 뒤에 선언됐다고 그 컴포넌트의 위반이 아니고, 훅 안의 조기 return 은 잡힌다
    after = """
function Warnings({ warnings }) {
  if (!warnings.length) return null
  return <ul />
}

function useReview() {
  const [x, setX] = useState(null)
  return { x, setX }
}

function useBroken(on) {
  if (!on) return null
  const [y] = useState(0)
  return y
}
"""
    hits = _violations(after, "synthetic")
    assert len(hits) == 1 and "useBroken" in hits[0], hits

    # 이름을 단 함수를 memo 로 싼 컴포넌트도 자기 단위다 — 위 컴포넌트의 위반으로 잘못 세지 않고, 제 안의 위반은 제 이름으로 잡힌다
    wrapped = """
function Merge({ data }) {
  return <div />
}

const Seat = memo(function Seat({ data }) {
  const now = useNow()
  return <div>{now}</div>
})

const Broken = memo(function Broken({ on }) {
  if (!on) return null
  const now = useNow()
  return <div>{now}</div>
})
"""
    hits = _violations(wrapped, "synthetic")
    assert len(hits) == 1 and "Broken()" in hits[0], hits


def test_no_hooks_after_early_return():
    """훅이 조기 return 뒤에 있으면 그 컴포넌트는 렌더 경로에 따라 훅 개수가 달라진다.

    React 는 이를 복구 불가로 보고 트리 전체를 언마운트한다 — 화면이 통째로 빈다.
    """
    bad: list[str] = []
    for p in sorted(SRC.rglob("*.jsx")):
        bad += _violations(p.read_text(encoding="utf-8"), str(p.relative_to(SRC.parent.parent)))
    assert not bad, (
        "조기 return 뒤에 훅이 있습니다 — 훅을 전부 첫 return 위로 올리세요:\n" + "\n".join(bad))
