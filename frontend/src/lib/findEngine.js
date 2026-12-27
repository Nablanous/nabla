// 상류 고지 — Traycer (https://github.com/traycerai/traycer), MIT License, Copyright (c) 2026 Traycer AI.
// 가져온 상류 파일 · 커밋 · 라이선스 전문은 THIRD_PARTY_LICENSES.md 의 Traycer 절에 있고, 이 파일은 NOTICE 에도 적혀 있다.
//
// 글자 그대로 찾기 — 글 한 덩이 안의 일치 자리를 돌려준다. 터미널 찾기(`lib/termFind.js`)가 버퍼 줄마다 부른다.
//
// Traycer(MIT)의 `clients/gui-app/src/lib/find-engine/find-text.ts` 를 JS 로 옮겼다(고지: THIRD_PARTY_LICENSES.md 의 Traycer 절,
// ux12-traycer-extras 줄). 바꾼 것: 타입을 걷었고, 주석을 한국어로 다시 썼다. 일치는 글자 그대로(정규식 아님)·비중첩이다.
// 함께 옮겼던 화면 안 찾기 엔진(`range-highlighter.ts` · `find-engine.ts` 의 `RangeHighlighter` · `getHighlights` · `FindEngine` ·
// `isFindEngineSupported`)과 그 칠하기(`index.css` 의 `::highlight(nabla-find*)`)는 쓰던 대화 안 찾기가 Nabla 의 Chat 화면과 함께
// 사라져(D654) 걷었다.

/** 소문자화가 글자 수를 늘리는 글자(예: İ → i + 결합 점)가 있을 때만 쓰는 오프셋 지도 — 원문 기준 시작 · 끝. */
function lowercaseOffsets(text) {
  const starts = []
  const ends = []
  let offset = 0
  for (const character of text) {
    const foldedLength = character.toLowerCase().length
    for (let index = 0; index < foldedLength; index += 1) {
      starts.push(offset + Math.min(index, character.length - 1))
      ends.push(offset + Math.min(index + 1, character.length))
    }
    offset += character.length
  }
  return { starts, ends }
}

/** 글자 그대로 · 비중첩 일치 — `[{ offset, length }]`, 오프셋은 **원문** 기준이다. `matchCase` 가 거짓이면 대소문자를 가리지 않는다. */
export function findTextMatches(text, query, matchCase) {
  if (typeof text !== 'string' || typeof query !== 'string' || query.length === 0) return []
  const haystack = matchCase ? text : text.toLowerCase()
  const needle = matchCase ? query : query.toLowerCase()
  // 소문자화가 글자를 늘린 경우에만 오프셋 지도를 만든다(보통의 검색은 배열이 더 필요 없다)
  const offsets = haystack.length === text.length ? null : lowercaseOffsets(text)
  const matches = []
  let hit = haystack.indexOf(needle)
  while (hit !== -1) {
    const offset = offsets === null ? hit : offsets.starts[hit]
    const end = offsets === null ? hit + needle.length : offsets.ends[hit + needle.length - 1]
    matches.push({ offset, length: end - offset })
    hit = haystack.indexOf(needle, hit + needle.length)
  }
  return matches
}
