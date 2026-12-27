// 터미널이 내보낸 글 → 화면에 싣는 글(D639, 교차 검토 3 · 4차). 순수 ESM 이다 — React · 시계 · 네트워크 없음.
// Chat 턴의 접힌 줄(lib/cliTranscript.js 의 activityOf)과 펼친 칸의 줄(transcriptOf 가 원천 칸을 씻은 뒤 cliRows 가 짓는다)이 이 파일 하나를 지난다.
// tests/surface/test_cli_transcript_logic.py 가 node 로 불러 잰다(성질 시험 둘 — 덩이 가름에 무관 · ESC 없는 글은 보이는 글자를 잃지 않음).
//
// 제어 열은 정규식이 아니라 작은 상태 기계로 앞에서부터 한 번 읽는다. 읽는 열은 ESC(U+001B)로 시작하는 7비트 열뿐이다.
//   CSI(`ESC [`)                  매개변수(0x30~0x3F) · 중간(0x20~0x2F) 바이트를 지나 끝 바이트(0x40~0x7E)까지 버린다
//   문자열 제어 열                OSC(`ESC ]`) · DCS(`ESC P`) · SOS(`ESC X`) · PM(`ESC ^`) · APC(`ESC _`) — 내용까지 통째로 버린다.
//                                 끝은 ST(`ESC \` · U+009C), OSC 는 BEL 도. CAN · SUB 는 열을 끊고, 열 안의 ESC 는 새 열을 연다
//   그 밖의 ESC 열                `ESC` + 중간 바이트(0x20~0x2F)들 + 끝 바이트 한 글자(`ESC ( B` · `ESC 7` · 홀로 선 ST)
//   C0 제어                       버린다 — 줄바꿈 · 캐리지 리턴 · 탭 · 백스페이스는 남긴다(아래 줄 모형이 읽는다)
//   C1 글자(U+0080~U+009F)        **그 한 글자만** 버린다 — 열의 머리로 치지 않는다(교차 검토 4차). 이 글은 이미 유니코드로 풀린 문자열이고,
//                                 UTF-8 터미널은 8비트 C1 을 열 머리로 쓰지 않으며, 깨진 인코딩(Windows-1252 를 잘못 푼 글)에서 흔히 나온다 —
//                                 머리로 치면 홀로 선 글자 하나가 뒤의 보통 글을 통째로 삼켰다
//   양방향 서식 · 숨은 글자        버린다 — ALM · LRM · RLM · U+202A~202E · U+2066~2069 · ZWSP · WJ · U+2061~2064 · BOM.
//                                 ZWNJ · ZWJ 는 글자를 잇는 표기 문자라(가족 이모지 · 페르시아 글) 보이는 글자 바로 뒤에서만 남긴다
//   짝 없는 대리 문자             U+FFFD — 덩이 끝의 대리 쌍 앞쪽 반은 다음 덩이를 기다린다
// 끝나지 않는 열이 삼키는 글에는 한 호출 안에서도 상한이 있다 — 문자열 제어 열은 줄 끝(개행) 또는 STRING_LIMIT 글자, CSI · ESC 중간 바이트는
// SEQUENCE_LIMIT 글자에서 포기하고 보통 글로 돌아오며, 그 자리에 표지 한 글자를 남겨 버린 것이 있었음을 보인다(삼킨 내용은 내지 않는다 — 줄 모형이
// 표지를 말줄임 … 으로 바꾼다).
// 덩이로 나뉜 흐름은 상태 `{ mode, count, osc, prev, high }` 를 넘겨 이어 읽는다 — 덩이를 어떻게 갈라도 이어 붙인 흐름과 같은 글이 나온다.
//
// 씻은 글은 터미널 화면이 아니라 줄 모형으로 읽는다(D639 결정 12, 교차 검토 5차). 칸 · 열 · 커서를 세지 않는다.
//   줄바꿈                        그 줄을 맺는다
//   캐리지 리턴                   그 줄을 새로 시작한다 — 다음 글자가 올 때 비운다. 바로 뒤가 줄바꿈(CRLF)이거나 뒤에 아무것도 없으면 그 줄이 남는다
//   백스페이스                    앞 글자 묶음(결합 문자 · ZWJ 이모지 열 · 국기 · 넓은 글자 · 탭) 하나를 지운다 — 묶음 하나는 CLUSTER_MAX 단위까지다
//   커서 이동 · 지우기 CSI        다른 제어 열처럼 버린다 — 덮어쓰지 않으므로 `ESC [G` 로만 줄 머리로 가는 진행 표시는 이어 붙는다
//   포기 표지(…)                  씻기가 끝나지 않는 열을 포기한 자리 — 터미널이 찍은 글이 아니므로 줄을 새로 시작하지 않는다
// 지금 줄은 앞에서부터 읽은 씻은 글에만 달렸다 — 덩이 가름에 무관하다. 화면 그대로의 출력은 Runs → Trace 의 도구 상세와 실제 터미널에 있다.

const str = (v) => (typeof v === 'string' ? v : v == null ? '' : String(v))

/** ESC 문자열 제어 열이 끝 표지 없이 이어질 수 있는 길이(글자) — 넘거나 줄이 끝나면 포기하고 보통 글로 돌아온다. */
export const STRING_LIMIT = 4096
/** CSI 의 매개변수 · 중간 바이트, ESC 의 중간 바이트가 이어질 수 있는 길이. */
export const SEQUENCE_LIMIT = 128
const MODES = new Set(['text', 'esc', 'escint', 'csi', 'str', 'stresc'])

const ESC = 0x1b
const BEL = 0x07
const CAN = 0x18
const SUB = 0x1a
const ST1 = 0x9c                                     // 문자열 제어 열 안에서만 끝 표지로 받는다(머리로는 치지 않는다)
// `ESC` 뒤 문자열 제어 열의 머리 — `]` OSC · `P` DCS · `X` SOS · `^` PM · `_` APC
const STRING7 = new Set([0x5d, 0x50, 0x58, 0x5e, 0x5f])
const REPLACEMENT = String.fromCharCode(0xfffd)     // 짝 없는 대리 문자 자리
const GAVE_UP = String.fromCharCode(0x2026)         // 끝나지 않는 열을 포기한 자리
const ZWNJ = 0x200c
const ZWJ = 0x200d

// 버리는 서식 문자 — ALM · ZWSP · LRM · RLM · U+202A~202E(끼워 넣기 · 덮어쓰기) · U+2060~2064(WJ · 보이지 않는 연산자) · U+2066~2069(고립) · BOM
const hidden = (c) => c === 0x061c || c === 0x200b || c === 0x200e || c === 0x200f || (c >= 0x202a && c <= 0x202e)
  || (c >= 0x2060 && c <= 0x2064) || (c >= 0x2066 && c <= 0x2069) || c === 0xfeff
// 공백 글자(코드 단위 하나) — ZWNJ · ZWJ 를 남길지 정할 때 앞 글자를 잰다
const isSpace = (c) => c === 0x20 || (c >= 0x09 && c <= 0x0d) || c === 0x85 || c === 0xa0 || c === 0x1680 || (c >= 0x2000 && c <= 0x200a)
  || c === 0x2028 || c === 0x2029 || c === 0x202f || c === 0x205f || c === 0x3000
// 따로 보아야 하는 글자 — ALM · U+200B~200F(폭 없는 글자 · 잇기 · 방향 표지) · U+202A~202E · U+2060~2069 · 대리 문자 · BOM
const special = (c) => c === 0x061c || (c >= 0x200b && c <= 0x200f) || (c >= 0x202a && c <= 0x202e) || (c >= 0x2060 && c <= 0x2069)
  || (c >= 0xd800 && c <= 0xdfff) || c === 0xfeff
// 늘 남기는 글자인가(빠른 길) — 인쇄 가능한 ASCII, 줄바꿈 · 캐리지 리턴 · 탭 · 백스페이스, 그리고 따로 볼 글자가 아닌 0xA0 위의 글자
const plain = (c) => (c >= 0x20 && c < 0x7f) || c === 0x0a || c === 0x0d || c === 0x09 || c === 0x08 || (c >= 0xa0 && !special(c))
const isHigh = (c) => c >= 0xd800 && c <= 0xdbff
const isLow = (c) => c >= 0xdc00 && c <= 0xdfff

const SEGMENTER = typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function' ? new Intl.Segmenter(undefined, { granularity: 'grapheme' }) : null

// 끝나지 않는 열을 포기한 자리의 표지 — 씻은 글에만 서는 글자다(입력의 C0 는 씻기가 버리므로 섞이지 않는다). 줄 모형이 말줄임(…)으로 바꾸고,
// 터미널이 찍은 글이 아니므로 캐리지 리턴 뒤에 와도 그 줄을 새로 시작하지 않는다(교차 검토 6차)
const MARK = '\x1f'
const MARK_CODE = 0x1f
const LOOK = 1024            // 글자 묶음을 한 번에 나눠 보는 길이
const CLUSTER_MAX = 256      // 글자 묶음 하나의 상한 — 넘는 묶음은 이 길이마다 가른다(끝없는 결합 문자 열도 줄 길이에 비례해 읽는다)

/**
 * 줄 모형의 지금 줄 — 글은 조각들(parts)과 그 길이(length)로 든다. 긴 줄에서 글자를 붙이고 지울 때마다 줄 전체를 다시 잇지 않게 끝쪽 조각만
 * 다룬다(교차 검토 7차). starts 는 센 글자 묶음의 머리들(오름차순 — 마지막 머리 뒤는 아직 세지 않았을 수 있다, settle), settled 는 어디까지
 * 셌는가(그 뒤로 글이 붙지 않았으면 다시 세지 않는다), cr 은 캐리지 리턴을 받아 다음 글자가 오면 줄을 새로 시작한다.
 */
export const newLine = () => ({ parts: [], length: 0, starts: [], settled: 0, cr: false })

/** 지금 줄의 글 — 조각을 잇고 그 글을 한 조각으로 둔다. */
export function lineText(line) {
  if (line.parts.length > 1) line.parts = [line.parts.join('')]
  return line.parts[0] ?? ''
}

// 지금 줄의 [from, 끝) 글 — 끝쪽 조각만 잇는다
function tailFrom(line, from) {
  if (from >= line.length) return ''
  let k = line.parts.length
  let at = line.length
  while (at > from) at -= line.parts[--k].length
  return line.parts[k].slice(from - at) + line.parts.slice(k + 1).join('')
}

function append(line, s) {
  line.parts.push(s)
  line.length += s.length
}

// 지금 줄을 앞쪽 n 단위로 줄인다 — 끝쪽 조각만 버리거나 자른다
function truncate(line, n) {
  while (line.length > n) {
    const last = line.parts.pop()
    line.length -= last.length
    if (line.length < n) {
      line.parts.push(last.slice(0, n - line.length))
      line.length = n
    }
  }
}

/**
 * 씻은 글 한 덩이를 줄 모형으로 읽는다(위 머리 주석) — 맺은 줄마다 onLine(글)을 부르고 지금 줄(line)을 고쳐 돌려준다.
 * cap — 지금 줄의 상한(UTF-16 단위). 2·cap 을 넘는 순간마다 끝쪽 cap 을 남긴다. 글자 하나씩 읽은 것과 같은 자리에서 자르므로 덩이 가름에 무관하다.
 */
export function feedLine(line, clean, onLine = null, cap = Infinity) {
  let run = 0
  for (let i = 0; i < clean.length; i++) {
    const c = clean.charCodeAt(i)
    if (c !== 0x0a && c !== 0x0d && c !== 0x08 && c !== MARK_CODE) continue
    putText(line, clean.slice(run, i), cap)
    run = i + 1
    if (c === 0x0a) {
      onLine?.(lineText(line))
      Object.assign(line, newLine())
    } else if (c === 0x0d) line.cr = true
    else if (c === MARK_CODE) {
      const { cr } = line
      line.cr = false
      putText(line, GAVE_UP, cap)
      line.cr = cr
    } else {
      if (line.cr) Object.assign(line, newLine())
      settle(line)
      truncate(line, line.starts.pop() ?? 0)
      line.settled = line.length
    }
  }
  putText(line, clean.slice(run), cap)
  return line
}

function putText(line, s, cap) {
  if (!s) return
  if (line.cr) Object.assign(line, newLine())
  while (line.length + s.length > 2 * cap) {
    const take = 2 * cap + 1 - line.length
    append(line, s.slice(0, take))
    keepTail(line, cap)
    s = s.slice(take)
  }
  append(line, s)
}

// 글 → 글자 묶음이 시작하는 자리들. segmenter 가 없으면 코드 포인트
function clusterOffsets(s, segmenter = SEGMENTER) {
  if (segmenter) return Array.from(segmenter.segment(s), (x) => x.index)
  const offs = []
  for (let i = 0; i < s.length; i += isHigh(s.charCodeAt(i)) && isLow(s.charCodeAt(i + 1)) ? 2 : 1) offs.push(i)
  return offs
}

// 묶음의 머리를 줄 끝까지 센다 — 백스페이스와 줄 상한이 부를 때만(백스페이스 없는 글은 나누지 않는다). 뒤에 글이 붙어도 마지막으로 센 머리 앞의
// 경계는 그대로라(국기의 짝 · ZWJ 이모지 · 결합 문자 모두 마지막 묶음에만 붙는다) 그 머리부터만 다시 나눈다 — 글이 붙을 때마다 센 것과 같다.
// 센 뒤로 글이 붙지 않았으면 다시 나누지 않는다 — 줄 상한이 묶음 한가운데를 잘라 남긴 조각은 글이 붙기 전까지 한 묶음이다(교차 검토 8차).
// 한 번에 LOOK 만큼 나눠 보고, 끝까지 닿지 않은 조각의 마지막 묶음은 다음 조각에서 다시 본다. 조각의 끝은 대리 쌍을 가르지 않는다 — 가르면 앞쪽
// 반이 홀로 선 글자로 읽혀 그 앞 경계가 잘못 굳는다(교차 검토 7차). 줄 끝에 홀로 선 앞쪽 반(줄 상한이 쌍 한가운데서 자를 때만 생긴다)은
// 뒤쪽 반이 올 때까지 세지 않는다
function settle(line) {
  if (line.settled === line.length) return
  const base = line.starts.length ? line.starts.pop() : 0
  const text = tailFrom(line, base)
  const stop = isHigh(text.charCodeAt(text.length - 1)) ? text.length - 1 : text.length
  let from = 0
  while (from < stop) {
    let end = Math.min(stop, from + LOOK)
    if (end < stop && isHigh(text.charCodeAt(end - 1))) end -= 1
    const offs = clusterOffsets(text.slice(from, end))
    let next = stop
    for (let k = 0; k < offs.length; k++) {
      const at = from + offs[k]
      const until = k + 1 < offs.length ? from + offs[k + 1] : end
      if (until - at > CLUSTER_MAX) {
        line.starts.push(base + at)
        next = at + CLUSTER_MAX + (isLow(text.charCodeAt(at + CLUSTER_MAX)) ? 1 : 0)
        break
      }
      if (k === offs.length - 1 && end < stop) {
        next = at
        break
      }
      line.starts.push(base + at)
    }
    from = next
  }
  line.settled = base + stop
}

// 지금 줄의 끝쪽 keep 단위만 남긴다 — 남은 첫 자리는 묶음의 머리로 치고, 짝을 잃은 대리 문자 뒤쪽 반은 버린다
function keepTail(line, keep) {
  settle(line)
  let cut = line.length - keep
  let text = tailFrom(line, cut)
  if (isLow(text.charCodeAt(0))) {
    cut += 1
    text = text.slice(1)
  }
  line.parts = text ? [text] : []
  line.length = text.length
  line.starts = text ? [0, ...line.starts.filter((k) => k > cut).map((k) => k - cut)] : []
  line.settled = Math.max(0, line.settled - cut)
}

// 씻은 글 전체 → 줄 모형으로 읽은 글(줄바꿈은 그대로)
function readLines(clean) {
  if (!clean.includes('\b') && !clean.includes('\r') && !clean.includes(MARK)) return clean
  const lines = []
  const line = feedLine(newLine(), clean, (text) => lines.push(text))
  lines.push(lineText(line))
  return lines.join('\n')
}

/**
 * 터미널 글 한 덩이를 씻는다 — `{ text, state }`. state 는 흐름의 이음(덜 끝난 열 · 앞 글자 · 대리 쌍 앞쪽 반)이고 같은 흐름의 다음 덩이에 넘긴다.
 * 줄바꿈 · 캐리지 리턴 · 탭 · 백스페이스는 그대로 남긴다(줄 모형 feedLine 이 읽는다).
 */
export function scrubTerminal(text, state = null) {
  const s = str(text)
  let mode = state && MODES.has(state.mode) ? state.mode : 'text'
  let count = state && Number.isInteger(state.count) && state.count >= 0 ? state.count : 0
  let osc = !!state?.osc
  let prev = state && Number.isInteger(state.prev) ? state.prev : -1
  let high = state && Number.isInteger(state.high) && isHigh(state.high) ? state.high : 0
  const out = []
  let run = 0
  let i = 0
  // 앞 덩이 끝에 남은 대리 쌍 앞쪽 반 — 이 덩이의 첫 글자가 뒤쪽 반이면 잇는다
  if (high && s.length) {
    const d = s.charCodeAt(0)
    if (isLow(d)) {
      out.push(String.fromCharCode(high, d))
      prev = d
      i = 1
      run = 1
    } else {
      out.push(REPLACEMENT)
      prev = 0xfffd
    }
    high = 0
  }
  const flush = (end) => {
    if (end > run) {
      out.push(s.slice(run, end))
      prev = s.charCodeAt(end - 1)
    }
  }
  const giveUp = () => {
    out.push(MARK)
    prev = 0x2026
    mode = 'text'
  }
  for (; i < s.length; i++) {
    const c = s.charCodeAt(i)
    if (mode === 'text') {
      if (plain(c)) continue
      // 짝이 맞는 대리 문자(이모지 · 보충 한자)와 보이는 글자 바로 뒤의 ZWNJ · ZWJ 는 지금 모으는 평문에 그대로 둔다(빠른 길)
      if (isHigh(c) && isLow(s.charCodeAt(i + 1))) {
        i += 1
        continue
      }
      if ((c === ZWNJ || c === ZWJ) && i > run) {
        const b = s.charCodeAt(i - 1)
        if (b !== ZWNJ && b !== ZWJ && !isSpace(b)) continue
      }
      flush(i)
      run = i + 1
      if (c === ESC) {
        mode = 'esc'
        count = 0
      } else if (isHigh(c) && i === s.length - 1) high = c   // 덩이 끝의 앞쪽 반 — 다음 덩이를 기다린다
      else if (isHigh(c) || isLow(c)) {
        out.push(REPLACEMENT)
        prev = 0xfffd
      } else if (c === ZWNJ || c === ZWJ) {
        if (prev >= 0 && prev !== ZWNJ && prev !== ZWJ && !isSpace(prev)) {
          out.push(s[i])
          prev = c
        }
      } else if (c < 0x20 || (c >= 0x7f && c <= 0x9f) || hidden(c)) {
        // C0 · DEL · C1 · 서식 문자 — 그 한 글자만 버린다
      } else run = i                                        // 서식 구역의 보통 글자 — 다음 덩이에 넣는다
      continue
    }
    if (mode === 'esc') {
      if (c === 0x5b) {
        mode = 'csi'
        count = 0
      } else if (STRING7.has(c)) {
        mode = 'str'
        osc = c === 0x5d
        count = 0
      } else if (c === ESC) mode = 'esc'
      else if (c >= 0x20 && c <= 0x2f) {
        mode = 'escint'
        count = 1
      } else if (c >= 0x30 && c <= 0x7e) mode = 'text'
      else {
        mode = 'text'                                       // 열이 아니다 — ESC 만 버리고 그 글자는 다시 읽는다
        i -= 1
      }
    } else if (mode === 'escint') {
      if (c >= 0x30 && c <= 0x7e) mode = 'text'
      else if (c >= 0x20 && c <= 0x2f) {
        count += 1
        if (count > SEQUENCE_LIMIT) {
          giveUp()
          i -= 1
        }
      } else {
        mode = 'text'
        i -= 1
      }
    } else if (mode === 'csi') {
      if (c >= 0x40 && c <= 0x7e) mode = 'text'
      else if (c === ESC) mode = 'esc'
      else if (c === CAN || c === SUB) mode = 'text'
      else if (c >= 0x20 && c <= 0x3f) {
        count += 1
        if (count > SEQUENCE_LIMIT) {
          giveUp()                                          // 끝나지 않는 CSI — 포기하고 이 글자부터 보통 글로
          i -= 1
        }
      } else if (c === 0x0a || c === 0x0d || c > 0x7e) {
        mode = 'text'                                       // 줄바꿈 · 글자가 끼었다 — 열을 끊고 그 글자는 다시 읽는다
        i -= 1
      }
    } else if (mode === 'str') {
      if ((c === BEL && osc) || c === ST1 || c === CAN || c === SUB) mode = 'text'
      else if (c === ESC) mode = 'stresc'
      else if (c === 0x0a) {
        giveUp()                                            // 끝 표지 없이 줄이 끝났다 — 포기하고 줄바꿈은 보통 글로
        i -= 1
      } else {
        count += 1
        if (count > STRING_LIMIT) {
          giveUp()                                          // 끝나지 않는 문자열 열 — 포기하고 이 글자부터 보통 글로
          i -= 1
        }
      }
    } else if (mode === 'stresc') {
      if (c === 0x5c) mode = 'text'
      else {
        mode = 'esc'                                        // 열 안의 ESC 는 열을 끊고 새 열을 연다
        i -= 1
      }
    }
    run = i + 1
  }
  if (mode === 'text') flush(s.length)
  const open = mode !== 'text' || high
  return { text: out.join(''), state: open || prev >= 0 ? { mode, count, osc, prev, high } : null }
}

/**
 * 화면에 싣는 글 — 한 번에 온 글 하나를 씻고(scrubTerminal) 백스페이스 · 캐리지 리턴을 줄 모형으로 읽는다(feedLine).
 * 끝까지 닫히지 않은 문자열 제어 열이 무언가를 삼켰으면 말줄임(…)을 둔다 — 열 안의 ESC 뒤에서 끝나도(`stresc`) 같다(교차 검토 5차).
 * 끝에 남은 대리 쌍 앞쪽 반은 U+FFFD 를 둔다. 줄바꿈 · 들여쓰기 · 한글 · 한자 · 이모지는 그대로다.
 */
export function printable(text) {
  const { text: clean, state } = scrubTerminal(text)
  const open = (state?.mode === 'str' || state?.mode === 'stresc') && state.count > 0
  return readLines(clean + (open ? MARK : '') + (state?.high ? REPLACEMENT : ''))
}

/**
 * max(UTF-16 단위) 안으로 자른다 — 넘치면 `…` 을 붙여 max 를 넘지 않는다. 자르는 자리는 글자 묶음(결합 문자 · ZWJ 이모지 열) 경계이고,
 * Intl.Segmenter 가 없으면(segmenter null) 코드 포인트 경계다 — 대리 문자 짝을 가르지 않는다.
 */
export function clipText(text, max, segmenter = SEGMENTER) {
  const s = str(text)
  if (s.length <= max) return s
  const room = Math.max(0, max - 1)
  let cut = 0
  if (segmenter) {
    for (const { index, segment } of segmenter.segment(s.slice(0, room + 64))) {
      if (index + segment.length > room) break
      cut = index + segment.length
    }
  } else {
    cut = room
    if (isHigh(s.charCodeAt(cut - 1))) cut -= 1
  }
  return `${s.slice(0, cut).trimEnd()}…`
}
