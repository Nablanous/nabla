'use strict'
// 업데이트 코어(D148) — electron 을 import 하지 않는 순수 모듈이다. 상태 일곱의 전이 · 실패 분류 · backoff · 확인 시점 · 두 단계 설치의 지휘를
// 맡고, Electron 접착(`updater.js`)이 이벤트를 여기로 옮긴다. 한 번 눌러 받고 이어서 설치하는 요청(`restart`, D489)도 여기서 정한다.
// node 시험(`desktop/test/updater.test.mjs` · `classify.test.mjs`)이 가짜 의존성으로 잰다.
const STATES = Object.freeze(['idle', 'checking', 'available', 'not-available', 'downloading', 'downloaded', 'error'])

const CHECK_INTERVAL_MS = 4 * 60 * 60 * 1000       // 마스터 플랜 4-10 — 릴리스가 잦고 정적 피드라 확인 비용이 거의 없다
const MIN_FOCUS_INTERVAL_MS = 15 * 60 * 1000      // 창 포커스 · resume 의 최소 간격
const BACKOFF_BASE_MS = 60 * 1000
const BACKOFF_CAP_MS = 30 * 60 * 1000
const STOP_RUNS_WAIT_MS = 15_000                  // 되돌릴 수 있는 단계 — 서버 run 이 멈추기를 기다리는 상한
const BACKEND_GRACE_MS = 20_000                   // 되돌리지 않는 단계 — 수명 신호를 닫은 뒤 기다리는 상한(S15 와 같다)
const PORT_FREE_WAIT_MS = 5_000
const ENGINE_GONE_WAIT_MS = 5_000                 // 되돌리지 않는 단계 — 백엔드의 Job 이 거둔 채팅 엔진(D659)이 사라지기를 더 기다리는 상한
const ENGINE_END_WAIT_MS = 12_000                 // 그 상한을 넘긴 엔진을 셸이 끝내는 데 주는 상한(B08) — 끝나지 않는 종료 시도가 설치를 붙잡지 않게
const ENGINE_END_GONE_WAIT_MS = 3_000             // 끝낸 엔진이 사라졌는지 다시 보는 상한
const FLUSH_STATE_WAIT_MS = 3_000                 // 되돌리지 않는 단계 앞 — 셸이 지닌 것(웹 탭의 탭 파일 · 쿠키, D188)을 적는 상한
const REST_SECONDS = 90                           // 업데이트 앞에 도는 대화가 하던 걸음을 마치기를 기다리는 상한(D903 결정 4)
const REST_POLL_MS = 500                          // 그동안 상태를 다시 읽는 간격
const REST_OVERTIME_MS = 10_000                   // 엔진이 그 상한을 넘기고도 다 쉬었다고 하지 않을 때 더 기다리는 시간
const REST_MISSES = 3                             // 상태를 이만큼 이어서 읽지 못하면 더 기다리지 않는다

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const noop = () => {}
const quietLog = { info: noop, warn: noop, error: noop }

const MAX_RELEASE_NOTES = 12
const MAX_RELEASE_NOTE_CHARS = 240
const MAX_RELEASE_NOTES_INPUT_CHARS = 64_000
const MAX_RELEASE_NOTE_RAW_LINE_CHARS = 2_048
const NAMED_ENTITIES = Object.freeze({ amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' })

function decodeEntities(text) {
  return String(text || '').replace(/&(?:#x([0-9a-fA-F]{1,6})|#(\d{1,7})|(amp|lt|gt|quot|apos|nbsp));/g, (match, hex, dec, named) => {
    if (named) return NAMED_ENTITIES[named]
    const code = hex ? parseInt(hex, 16) : parseInt(dec, 10)
    if (!Number.isInteger(code) || code < 0x20 || code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff)) return ' '
    try {
      return String.fromCodePoint(code)
    } catch {
      return match
    }
  })
}

function isAsciiAlpha(code) {
  return (code >= 65 && code <= 90) || (code >= 97 && code <= 122)
}

function isAsciiTagChar(code) {
  return isAsciiAlpha(code) || (code >= 48 && code <= 57) || code === 45
}

function isAsciiSpace(code) {
  return code === 32 || code === 9 || code === 10 || code === 13 || code === 12
}

function asciiLower(text) {
  return text.replace(/[A-Z]+/g, (s) => s.toLowerCase())
}

const HTML_NS = 'http://www.w3.org/1999/xhtml'
const SVG_NS = 'http://www.w3.org/2000/svg'
const BLOCK_OPEN = new Set(['li', 'p', 'div', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr'])
const BLOCK_CLOSE = new Set(['p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'pre', 'ul', 'ol', 'section', 'article', 'hr'])
const HTML_VOID_TAGS = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'])
const HTML_TAGS = new Set([
  'a', 'abbr', 'address', 'area', 'article', 'aside', 'audio', 'b', 'base', 'bdi', 'bdo', 'blockquote', 'body', 'br',
  'button', 'canvas', 'caption', 'cite', 'code', 'col', 'colgroup', 'data', 'datalist', 'dd', 'del', 'details', 'dfn',
  'dialog', 'div', 'dl', 'dt', 'em', 'embed', 'fieldset', 'figcaption', 'figure', 'footer', 'form', 'h1', 'h2', 'h3',
  'h4', 'h5', 'h6', 'head', 'header', 'hgroup', 'hr', 'html', 'i', 'iframe', 'img', 'input', 'ins', 'kbd', 'label',
  'legend', 'li', 'link', 'main', 'map', 'mark', 'math', 'menu', 'meta', 'meter', 'nav', 'noscript', 'object', 'ol',
  'optgroup', 'option', 'output', 'p', 'param', 'picture', 'pre', 'progress', 'q', 'rp', 'rt', 'ruby', 's', 'samp',
  'script', 'search', 'section', 'select', 'slot', 'small', 'source', 'span', 'strong', 'style', 'sub', 'summary',
  'sup', 'table', 'tbody', 'td', 'template', 'textarea', 'tfoot', 'th', 'thead', 'time', 'title', 'tr', 'track', 'u',
  'ul', 'var', 'video', 'wbr',
  // SVG 2 elements (standalone tags outside <svg> are also treated as markup rather than prose)
  'animate', 'animatemotion', 'animatetransform', 'circle', 'clippath', 'defs', 'desc', 'discard', 'ellipse',
  'feblend', 'fecolormatrix', 'fecomponenttransfer', 'fecomposite', 'feconvolvematrix', 'fediffuselighting',
  'fedisplacementmap', 'fedistantlight', 'fedropshadow', 'feflood', 'fefunca', 'fefuncb', 'fefuncg', 'fefuncr',
  'fegaussianblur', 'feimage', 'femerge', 'femergenode', 'femorphology', 'feoffset', 'fepointlight',
  'fespecularlighting', 'fespotlight', 'fetile', 'feturbulence', 'filter', 'foreignobject', 'g', 'image', 'line',
  'lineargradient', 'marker', 'mask', 'metadata', 'mpath', 'path', 'pattern', 'polygon', 'polyline', 'radialgradient',
  'rect', 'set', 'stop', 'svg', 'switch', 'symbol', 'text', 'textpath', 'tspan', 'use', 'view',
])

function isAttrNameStart(code) {
  return isAsciiAlpha(code) || code === 95 || code === 58
}

function isAttrNameChar(code) {
  return isAsciiTagChar(code) || code === 95 || code === 58 || code === 46
}

// 엄격한 단일 HTML 시작 태그 조각(`<name attr="val">`)인지 검사한다. 비HTML 평문(`<max and there's a wait >`, `<time when label=it's >`)을 구별한다.
function parseStrictKnownStartTag(raw, stats = null) {
  let j = 1
  try {
    if (raw.length < 3 || raw.charCodeAt(0) !== 60 || raw.charCodeAt(raw.length - 1) !== 62) return null
    if (!isAsciiAlpha(raw.charCodeAt(j))) return null
    const nameStart = j
    j++
    while (j < raw.length && isAsciiTagChar(raw.charCodeAt(j))) j++
    const name = asciiLower(raw.slice(nameStart, j))
    if (!HTML_TAGS.has(name)) return null
    if (j < raw.length) {
      const delim = raw.charCodeAt(j)
      if (!isAsciiSpace(delim) && delim !== 62 && delim !== 47) return null
    }
    while (j < raw.length) {
      while (j < raw.length && isAsciiSpace(raw.charCodeAt(j))) j++
      if (j >= raw.length) return null
      const c = raw.charCodeAt(j)
      if (c === 62) return j === raw.length - 1 ? name : null
      if (c === 47) {
        j++
        while (j < raw.length && isAsciiSpace(raw.charCodeAt(j))) j++
        return j === raw.length - 1 && raw.charCodeAt(j) === 62 ? name : null
      }
      if (!isAttrNameStart(c)) return null
      j++
      while (j < raw.length && isAttrNameChar(raw.charCodeAt(j))) j++
      const afterName = j
      while (j < raw.length && isAsciiSpace(raw.charCodeAt(j))) j++
      if (j < raw.length && raw.charCodeAt(j) === 61) {
        j++
        while (j < raw.length && isAsciiSpace(raw.charCodeAt(j))) j++
        if (j >= raw.length) return null
        const q = raw.charCodeAt(j)
        if (q === 34 || q === 39) {
          j++
          while (j < raw.length && raw.charCodeAt(j) !== q) j++
          if (j >= raw.length) return null
          j++
        } else {
          const valStart = j
          while (j < raw.length) {
            const vc = raw.charCodeAt(j)
            if (isAsciiSpace(vc) || vc === 62) break
            if (vc === 60 || vc === 34 || vc === 39 || vc === 61 || vc === 96) return null
            j++
          }
          if (j === valStart) return null
        }
      } else if (j === afterName && j < raw.length) {
        const next = raw.charCodeAt(j)
        if (next !== 62 && next !== 47) return null
      }
    }
    return null
  } finally {
    if (stats) stats.tagScanChars += j
  }
}

function startsHtmlMarkup(raw, at, stats = null) {
  let pos = at + 1
  try {
    if (raw.startsWith('<!--', at)) return true
    if (pos < raw.length && raw.charCodeAt(pos) === 47) pos++
    if (pos >= raw.length || !isAsciiAlpha(raw.charCodeAt(pos))) return false
    const start = pos
    pos++
    while (pos < raw.length && isAsciiTagChar(raw.charCodeAt(pos))) pos++
    if (pos < raw.length) {
      const delim = raw.charCodeAt(pos)
      if (!isAsciiSpace(delim) && delim !== 62 && delim !== 47) return false
    }
    return HTML_TAGS.has(asciiLower(raw.slice(start, pos)))
  } finally {
    if (stats) stats.tagScanChars += pos - at
  }
}

function isStrictKnownEndTag(raw, stats = null) {
  let j = 2
  try {
    if (raw.length < 4 || raw.charCodeAt(0) !== 60 || raw.charCodeAt(1) !== 47 || raw.charCodeAt(raw.length - 1) !== 62) return false
    if (!isAsciiAlpha(raw.charCodeAt(j))) return false
    const start = j
    j++
    while (j < raw.length && isAsciiTagChar(raw.charCodeAt(j))) j++
    const name = asciiLower(raw.slice(start, j))
    if (!HTML_TAGS.has(name) || HTML_VOID_TAGS.has(name)) return false
    while (j < raw.length - 1 && isAsciiSpace(raw.charCodeAt(j))) j++
    return j === raw.length - 1
  } finally {
    if (stats) stats.tagScanChars += j
  }
}

// 시험 전용 연산 통계 뼈대 — 생산 경로(stats=null)에서는 카운터를 갱신하지 않으며 결과와 점근 복잡도에 영향을 주지 않는다.
// 배열 입력(`[{ note }, ...]`)에서는 청크별로 누적되므로 passes(<=4)/parseCalls(<=5) 상한은 단일 청크(문자열 입력) 기준이다.
// `tokens` · `attrs` · `scopeLookups` 는 입력/호출 단위 카운트이며, 실제 원소 방문 작업량은 `stackItemReads` · `stackItemWrites` ·
// `treeAdapterOps` · `scopeLoopIters` · `astNodes` · `innerScans` · `tagScanChars` · `walkNodes` 로 잰다.
function _createReleaseNotesStats() {
  return {
    passes: 0,
    reparsePasses: 0,
    parseCalls: 0,
    tokens: 0,
    attrs: 0,
    stackItemReads: 0,
    stackItemWrites: 0,
    treeAdapterOps: 0,
    scopeLookups: 0,
    scopeRebuilds: 0,
    scopeLoopIters: 0,
    astNodes: 0,
    innerScans: 0,
    escapedAngles: 0,
    tagScanChars: 0,
    walkNodes: 0,
  }
}

// WHATWG HTML5 파서(`parse5`)로 HTML · SVG · 주석 · <script>/<style>을 정확히 분해하고 평문과 줄바꿈으로 추출한다.
// 닫는 태그가 없고 유효한 HTML 시작 태그 문법에 맞지 않는 평문 조각(`<max ... >`, `<time when label=it's >`, EOF 미완성 `<max`)은 원문을 보존한다.
function stripHtmlToText(input, stats = null) {
  const { parseFragmentLinear } = require('./release-note-parser')
  let src = String(input || '').replace(/\r\n?/g, '\n')
  let parsed = parseFragmentLinear(src, stats)
  for (let pass = 0; pass < 4; pass++) {
    if (stats) stats.passes++
    const escapeAt = []
    const scanStack = [...(parsed.fragment.childNodes || [])]
    while (scanStack.length > 0) {
      const node = scanStack.pop()
      if (stats) stats.astNodes++
      if (!node || !node.tagName) continue
      if (node.namespaceURI === SVG_NS || node.tagName === 'script' || node.tagName === 'style') continue
      const loc = node.sourceCodeLocation
      const startTag = loc && loc.startTag
      if (node.namespaceURI === HTML_NS && startTag && !loc.endTag) {
        const raw = src.slice(startTag.startOffset, startTag.endOffset)
        if (!parseStrictKnownStartTag(raw, stats)) {
          let inner = raw.indexOf('<', 1)
          if (inner !== -1) {
            escapeAt.push(startTag.startOffset)
            while (inner !== -1) {
              if (stats) stats.innerScans++
              if (startsHtmlMarkup(raw, inner, stats)) {
                const tail = raw.slice(inner)
                const next = raw.indexOf('<', inner + 1)
                const seg = raw.slice(inner, next === -1 ? raw.length : next)
                if (stats) stats.tagScanChars += seg.length
                const isClosing = raw.charCodeAt(inner + 1) === 47
                if (raw.startsWith('<!--', inner) || (isClosing ? isStrictKnownEndTag(tail, stats) : (parseStrictKnownStartTag(tail, stats) || seg.includes('"') || seg.includes("'")))) {
                  break
                }
              }
              escapeAt.push(startTag.startOffset + inner)
              inner = raw.indexOf('<', inner + 1)
            }
          }
        }
      }
      if (Array.isArray(node.childNodes)) {
        for (let idx = 0; idx < node.childNodes.length; idx++) scanStack.push(node.childNodes[idx])
      }
    }
    if (escapeAt.length === 0) break
    if (stats) {
      stats.reparsePasses++
      stats.escapedAngles += escapeAt.length
    }
    escapeAt.sort((a, b) => a - b)
    const parts = []
    let prev = 0
    for (const pos of escapeAt) {
      if (pos < prev) continue
      parts.push(src.slice(prev, pos), '&lt;')
      prev = pos + 1
    }
    parts.push(src.slice(prev))
    src = parts.join('')
    // src 를 고친 뒤에는 반드시 새 AST 를 다시 파싱해 sourceCodeLocation 오프셋이 src 와 늘 일치하도록 한다.
    parsed = parseFragmentLinear(src, stats)
  }
  const { fragment, eofStartOffset } = parsed
  const out = []
  const stack = []
  const pushChildren = (children) => {
    if (!Array.isArray(children)) return
    for (let idx = children.length - 1; idx >= 0; idx--) {
      stack.push({ type: 'enter', node: children[idx] })
    }
  }
  pushChildren(fragment.childNodes)
  while (stack.length > 0) {
    const frame = stack.pop()
    if (stats) stats.walkNodes++
    const node = frame.node
    if (frame.type === 'exit') {
      if (BLOCK_CLOSE.has(node.tagName)) out.push('\n')
      continue
    }
    if (node.nodeName === '#text') {
      out.push(node.value)
      continue
    }
    if (node.nodeName === '#comment') {
      out.push('\n')
      continue
    }
    if (!node.tagName) {
      pushChildren(node.childNodes)
      continue
    }
    if (node.namespaceURI === SVG_NS) {
      out.push(' ')
      continue
    }
    const tag = node.tagName
    if (tag === 'script' || tag === 'style') {
      out.push('\n')
      continue
    }
    const loc = node.sourceCodeLocation
    const startTag = loc && loc.startTag
    if (node.namespaceURI === HTML_NS && startTag && !loc.endTag) {
      const raw = src.slice(startTag.startOffset, startTag.endOffset)
      if (!parseStrictKnownStartTag(raw, stats)) {
        out.push(decodeEntities(raw))
        pushChildren(node.childNodes)
        continue
      }
    }
    if (tag === 'br' || BLOCK_OPEN.has(tag)) out.push('\n')
    if (BLOCK_CLOSE.has(tag)) stack.push({ type: 'exit', node })
    pushChildren(node.childNodes)
  }
  if (eofStartOffset !== -1 && eofStartOffset < src.length) {
    out.push(decodeEntities(src.slice(eofStartOffset)))
  }
  return out.join('')
}

const SKIP_NOTE_PATTERNS = [
  /^the chat engine'?s pdf viewer ships liberation sans\b/i,
  /fonts-liberation_[\d.]+\.orig\.tar\.gz/i,
  /^\(additional v?\d+\.\d+\.\d+ release notes were truncated\b/i,
  /^\[?v?\d+\.\d+\.\d+\]?(?:\s*[-–—(].*)?$/i,
  /^(?:added|changed|changes|fixed|removed|deprecated|security|unreleased|changelog|release notes|what'?s new|highlights):?$/i,
]

function normalizeNoteLength(text) {
  const clean = String(text || '').replace(/[\u0000-\u001f\u007f]+/g, ' ').replace(/\s+/g, ' ').trim()
  if (!clean) return ''
  if (clean.length > MAX_RELEASE_NOTE_CHARS) return clean.slice(0, MAX_RELEASE_NOTE_CHARS - 1).trimEnd() + '…'
  return clean
}

// 이미 평문으로 정리돼 저장된 노트 배열 검증(HTML · 엔티티 · 마크다운을 다시 해석하지 않는다).
function sanitizePlainNotes(raw) {
  if (!Array.isArray(raw)) return []
  const items = []
  const seen = new Set()
  for (const entry of raw) {
    if (typeof entry !== 'string') continue
    const clean = normalizeNoteLength(entry.slice(0, MAX_RELEASE_NOTE_RAW_LINE_CHARS))
    if (!clean || seen.has(clean)) continue
    seen.add(clean)
    items.push(clean)
    if (items.length >= MAX_RELEASE_NOTES) break
  }
  return items
}

function cleanNoteLine(raw) {
  let line = String(raw || '').slice(0, MAX_RELEASE_NOTE_RAW_LINE_CHARS).trim()
  if (!line || /^[-*_]{3,}$/.test(line)) return ''
  line = line.replace(/^#{1,6}\s+/, '').replace(/^>\s+/, '').replace(/^(?:[-*•+]|\d+[.)])\s+/, '')
  line = line.replace(/\[([^[\]]+)\]\(([^()]+)\)/g, '$1')
  line = line.replace(/`([^`]+)`/g, '$1')
  line = line.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/__([^_]+)__/g, '$1')
  line = line.replace(/(^|\s)\*([^*\s][^*\n]{0,240}?)\*(?=\s|[.,;:!?)]|$)/g, '$1$2')
  line = normalizeNoteLength(line)
  if (!line || SKIP_NOTE_PATTERNS.some((rx) => rx.test(line))) return ''
  return line
}

// GitHub Releases / electron-updater 릴리스 노트를 안전한 평문 항목 목록으로 정리한다(HTML · 주석 · 스크립트 · 릴리스 꼬리표 제거).
function parseReleaseNotes(raw, options) {
  const stats = options && typeof options === 'object' ? options.stats || null : null
  const chunks = []
  let budget = MAX_RELEASE_NOTES_INPUT_CHARS
  const pushChunk = (value) => {
    if (typeof value !== 'string' || !value || budget <= 0) return
    const piece = value.length > budget ? value.slice(0, budget) : value
    budget -= piece.length
    chunks.push(piece)
  }
  if (typeof raw === 'string') {
    pushChunk(raw)
  } else if (Array.isArray(raw)) {
    for (const entry of raw) {
      if (budget <= 0) break
      if (typeof entry === 'string') pushChunk(entry)
      else if (entry && typeof entry === 'object' && typeof entry.note === 'string') pushChunk(entry.note)
    }
  }
  const items = []
  const seen = new Set()
  for (const chunk of chunks) {
    const plain = stripHtmlToText(chunk, stats)
    for (const rawLine of plain.split(/\r?\n/)) {
      const cleaned = cleanNoteLine(rawLine)
      if (!cleaned || seen.has(cleaned)) continue
      seen.add(cleaned)
      items.push(cleaned)
      if (items.length >= MAX_RELEASE_NOTES) return items
    }
  }
  return items
}

// failedAt — 마지막 조용한 확인 실패의 시각(피드에 닿지 못함). 상태는 바꾸지 않고 Settings 의 한 줄만 그것을 말한다.
// restart — 사람이 `Update and restart` 를 눌렀다(D489): 받는 중이면 받은 뒤 이어서 설치하고, 받아 둔 판이면 지금 설치를 시도하는 중이다.
//           상태가 아니라 요청이다 — 상태는 일곱 그대로이고, 늘 `downloading` 이나 `downloaded` 에서만 참이다.
// held — 설치를 시도했더니 도는 일이 있어 보류됐다: {runs, terminals, engine, unchecked}(센 개수 - engine 은 채팅 엔진에서 도는 차례, unchecked 는 엔진이 확인하지
//        못한 차례(Chat 탭에서 직접 연 대화 등), D659 7). 사람이 목록을 보고 `Stop and update` 로 확인해야 넘어간다.
//        `restart` 와 함께 참일 수 없다(보류는 시도의 끝이고, 다시 누르면 새 시도가 이 칸을 비운다).
// resting — 설치 앞에 도는 대화가 하던 걸음을 마치기를 기다리는 동안만 있다(D903 결정 4): {waiting}(아직 마치지 않은 대화의 수, 1 이상)
// releaseNotes — 새 판의 변경 사항 평문 목록(HTML · 릴리스 꼬리표 제거, 최대 12줄).
// justUpdated — 직전 업데이트가 방금 설치된 첫 기동에만 채워진다: {from, to, notes}. 사람이 닫으면 null.
// before · beforeError — 확인 전의 상태와 사유(조용한 실패가 되돌릴 자리, 창에는 보내지 않는다).
function initialStatus(current, { disabled = false } = {}) {
  return { status: 'idle', current, offered: null, progress: null, error: null, checkedAt: null, failedAt: null, disabled,
    restart: false, held: null, resting: null, releaseNotes: [], justUpdated: null, before: null, beforeError: null }
}

const countOf = (list) => (Array.isArray(list) ? list.length : 0)

function clampPercent(p) {
  const n = Number(p)
  if (!Number.isFinite(n)) return 0
  return Math.max(0, Math.min(100, Math.round(n)))
}

// 사건 하나로 다음 스냅숏을 만든다. 받지 않는 사건이면 그대로 돌려준다(같은 객체 — 바뀌지 않았다는 뜻).
//   check            확인을 시작한다(받아 두었거나 받는 중이면 덮지 않는다)
//   available        새 판이 있다            not-available  없다
//   download         다운로드를 시작한다(`restart: true` 면 받은 뒤 이어서 설치하겠다는 요청을 함께)      progress       진행률
//   restart          `Update and restart` — 받는 중이면 받은 뒤 이어서 설치하라는 요청, 받아 둔 판이면 지금 설치를 시도하는 중이라는 표시
//   downloaded       받았다(설치될 때까지 머문다)
//   failure          {phase: check|download|install, kind: benign|fatal|expired, message, manual}
//   lost             받아 둔 설치 파일이 사라졌다 — 오류로, 받을 판은 남겨 다시 받게
//   install          설치를 시작한다(앞 시도의 사유와 보류 표시를 지운다)
//   resting          {waiting} — 도는 대화가 걸음을 마치기를 기다린다(0 이면 다 기다렸다)
//   install-held     도는 일이 있어 보류됐다 — 받은 판은 그대로, 센 개수만 남기고 요청은 거둔다(사람이 목록을 보고 확인해야 한다)
//   install-cancelled  되돌릴 수 있는 단계에서 취소됐다 — 받은 판은 그대로, 사유 한 줄(quiet: true 면 사람의 취소라 오류가 아니다)
// 불변식: `restart` 는 `downloading` · `downloaded` 에서만 참이고, `held` 는 `downloaded` 에서만 있으며 `restart` · `resting` 과 함께 있지 않다.
//         `resting` 도 `downloaded` 에서만 있다.
function transition(s, ev) {
  switch (ev && ev.type) {
    case 'check':
      if (['checking', 'downloading', 'downloaded'].includes(s.status)) return s
      return { ...s, status: 'checking', before: s.status, beforeError: s.error, error: null }
    case 'available':
      if (['downloading', 'downloaded'].includes(s.status)) return s
      return { ...s, status: 'available', offered: ev.version || null, releaseNotes: parseReleaseNotes(ev.releaseNotes),
        checkedAt: ev.at ?? s.checkedAt, failedAt: null, error: null,
        restart: false, held: null, resting: null, before: null, beforeError: null }
    case 'not-available':
      if (['downloading', 'downloaded'].includes(s.status)) return s
      return { ...s, status: 'not-available', offered: null, releaseNotes: [], checkedAt: ev.at ?? s.checkedAt, failedAt: null, error: null,
        restart: false, held: null, resting: null, before: null, beforeError: null }
    case 'download':
      if (!(s.status === 'available' || (s.status === 'error' && s.offered))) return s
      return { ...s, status: 'downloading', progress: 0, error: null, restart: ev.restart === true, held: null, resting: null }
    case 'restart':
      // 받을 것도 설치할 것도 없는 상태에서는 요청이 설 자리가 없다 — 몰래 남았다가 다음 판에 걸리지 않게 받지 않는다
      if (s.status !== 'downloading' && s.status !== 'downloaded') return s
      if (s.restart && s.held === null) return s
      return { ...s, restart: true, held: null }
    case 'progress': {
      if (s.status !== 'downloading') return s
      const progress = clampPercent(ev.percent)
      return progress === s.progress ? s : { ...s, progress }     // 같은 값이면 창에 다시 알리지 않는다
    }
    case 'downloaded': {
      const notes = ev.releaseNotes !== undefined ? parseReleaseNotes(ev.releaseNotes) : null
      return { ...s, status: 'downloaded', offered: ev.version || s.offered,
        releaseNotes: notes && notes.length ? notes : s.releaseNotes,
        progress: 100, error: null, held: null, resting: null, before: null }
    }
    case 'failure':
      // 시간 초과로 업데이터를 교체하면 이전 제안은 받을 수 없다. 자동 확인은 조용히 비우고 수동 확인은 사유를 보인다.
      if (ev.phase === 'check' && ev.kind === 'expired') {
        if (s.status !== 'checking') return s
        return { ...s, status: ev.manual ? 'error' : 'idle', error: ev.manual ? ev.message : null,
          offered: null, releaseNotes: [], progress: null, restart: false, held: null, resting: null,
          before: null, beforeError: null, failedAt: ev.at ?? s.failedAt }
      }
      // 확인 단계의 조용한 실패는 확인 전 상태와 사유로 되돌린다(뒤에 backoff 로 다시 확인한다) — 그 밖은 보이는 오류다. 사람이 누른
      // 확인이면 상태는 그대로 되돌리되 사유 한 줄을 남긴다(눌렀는데 아무 일도 없어 보이지 않게).
      if (ev.phase === 'check' && ev.kind === 'benign') {
        if (s.status !== 'checking') return s
        return { ...s, status: s.before || 'idle', before: null, beforeError: null, failedAt: ev.at ?? s.failedAt,
          error: ev.manual ? (ev.message || 'Could not check for updates.') : (s.beforeError ?? null) }
      }
      if (s.status === 'downloaded') {
        // 받아 둔 판은 설치될 때까지 머문다 — 받은 뒤의 정리(blockmap 복사 등)가 실패해도 그 판을 지우지 않는다
        if (ev.phase === 'install') return { ...s, error: ev.message || 'The update could not be installed.', restart: false, held: null, resting: null }
        if (ev.phase === 'download') return s
      }
      // 확인이 실패하면 앞에서 본 판을 받지 않는다 — 피드가 더는 내지 않는 판일 수 있다. 실패한 요청은 거둔다(다시 눌러야 한다).
      return { ...s, status: 'error', error: ev.message || 'The update failed.', progress: null, before: null, beforeError: null,
        restart: false, held: null, resting: null, offered: ev.phase === 'check' ? null : s.offered,
        releaseNotes: ev.phase === 'check' ? [] : s.releaseNotes }
    case 'lost':
      if (s.status !== 'downloaded') return s
      return { ...s, status: 'error', error: ev.message || 'The downloaded update is missing. Download it again.', progress: null,
        restart: false, held: null, resting: null }
    case 'install':
      if (s.status !== 'downloaded' || (s.error === null && s.held === null && s.resting === null)) return s
      return { ...s, error: null, held: null, resting: null }
    case 'resting': {
      const waiting = s.status === 'downloaded' && ev.waiting > 0 ? ev.waiting : 0
      if (waiting === (s.resting ? s.resting.waiting : 0)) return s
      return waiting ? { ...s, resting: { waiting }, held: null, error: null } : { ...s, resting: null }
    }
    case 'install-held':
      if (s.status !== 'downloaded') return s
      return { ...s, error: null, restart: false, resting: null,
        held: { runs: countOf(ev.work && ev.work.serverRuns), terminals: countOf(ev.work && ev.work.terminalIds),
          engine: countOf(ev.work && ev.work.engineTurns), unchecked: uncheckedOf(ev.work) } }
    case 'install-cancelled':
      if (s.status !== 'downloaded') return s
      return { ...s, error: ev.quiet === true ? null : (ev.message || 'The update was cancelled.'), restart: false, held: null, resting: null }
    case 'just-updated': {
      const to = String(ev.to || '').trim().slice(0, 40)
      if (!to) return s
      const from = String(ev.from || '').trim().slice(0, 40)
      const notes = sanitizePlainNotes(ev.notes)
      return { ...s, justUpdated: { from, to, notes } }
    }
    case 'dismiss-just-updated':
      if (s.justUpdated === null) return s
      return { ...s, justUpdated: null }
    default:
      return s
  }
}

// 받기가 끝난 직후 이어서 설치할지 — {confirmed} | null. 이 함수가 아니면 받기가 설치로 이어지는 길은 없다(종료 때의 자동 설치도 꺼져 있다).
//   · 시험 손잡이(무인 업데이트)는 사람 없이 끝까지 간다 — 모두 멈춰도 된다고 본다(`confirmed: true`, 셸 안의 호출만 쓴다).
//   · 사람이 `Update and restart` 를 눌렀으면(`restart`) 아무것도 본 적 없는 사람으로 시도한다(`confirmed: false`) — 서버 run 이나
//     터미널이 하나라도 돌면 코어가 보류하고(`install-held`), 셀 수 없으면 취소한다. 멈추는 일은 목록을 본 사람의 확인 뒤에만 있다.
function installAfterDownload(s, { unattended = false } = {}) {
  if (!s || s.status !== 'downloaded') return null
  if (unattended) return { confirmed: true }
  return s.restart ? { confirmed: false } : null
}

// 실패 분류 — 조용히 다시 시도할 것(benign)과 사람에게 보일 것(fatal). 모르는 실패는 보인다(조용히 삼키지 않는다).
const BENIGN_STATUS = new Set([404, 502, 503, 504])
const NETWORK = /\b(ENOTFOUND|ECONNREFUSED|ECONNRESET|ETIMEDOUT|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH|ENETDOWN|ESOCKETTIMEDOUT)\b|net::ERR_/
const MISSING_ASSET = /Cannot find latest\.yml|Cannot find [^\s]+\.yml in the latest release|No published versions|Unable to find latest version/i
const HTTP_STATUS = /\bHttpError:\s*(\d{3})\b|\bstatus(?:Code)?[ =:]+(\d{3})\b|"(\d{3}) [A-Z][a-z]+(?: [A-Z][a-z]+)*"/
const FATAL = /sha512 checksum mismatch|ERR_UPDATER_INVALID_SIGNATURE|not signed by the application owner|ERR_UPDATER_INVALID_UPDATE_INFO/i
// 인증서 · TLS 실패는 오프라인이 아니다 — 가로채기나 틀린 시계일 수 있어 조용히 넘기지 않는다
const TLS = /net::ERR_CERT_|net::ERR_SSL_|ERR_TLS_|CERT_HAS_EXPIRED|CERT_NOT_YET_VALID|UNABLE_TO_VERIFY_LEAF_SIGNATURE|SELF_SIGNED_CERT|DEPTH_ZERO_SELF_SIGNED_CERT|UNABLE_TO_GET_ISSUER_CERT/

function firstLine(text) {
  return String(text || '').split('\n').map((l) => l.trim()).find(Boolean) || 'unknown error'
}

function classify(err) {
  const message = err && (err.message || String(err))
  const text = [err && err.code, message].filter(Boolean).join(' ')
  const reason = firstLine(message || text).slice(0, 200)
  if (FATAL.test(text) || TLS.test(text)) return { kind: 'fatal', reason }
  const status = Number(err && (err.statusCode ?? err.status)) || Number((HTTP_STATUS.exec(text) || []).slice(1).find(Boolean))
  if (BENIGN_STATUS.has(status)) return { kind: 'benign', reason }
  if (NETWORK.test(text) || MISSING_ASSET.test(text)) return { kind: 'benign', reason }
  return { kind: 'fatal', reason }
}

function backoffMs(attempt) {
  const n = Math.max(0, Math.floor(Number(attempt) || 0))
  return Math.min(BACKOFF_BASE_MS * 2 ** Math.min(n, 20), BACKOFF_CAP_MS)
}

// 지금 확인할까. 시작 · 4시간 주기 · 사람의 요청은 늘, 창 포커스 · resume 은 앞 확인에서 최소 간격이 지났을 때만. 확인 · 다운로드
// 중이거나 받아 둔 판이 있으면 건너뛴다(받아 둔 판은 설치될 때까지 머문다).
function dueCheck({ reason, now, lastCheckAt, status }) {
  if (['checking', 'downloading', 'downloaded'].includes(status)) return false
  if (reason === 'focus' || reason === 'resume') return lastCheckAt == null || now - lastCheckAt >= MIN_FOCUS_INTERVAL_MS
  return true
}

// 엔진이 확인하지 못한 차례의 수(D659 7) — 셈(`backend.js` 의 countWork)이 준 0 이상의 정수, 그 밖은 0
function uncheckedOf(work) {
  const n = work && work.engineUnchecked
  return Number.isInteger(n) && n > 0 ? n : 0
}

function workIsBusy(work) {
  return Boolean(work && ((work.serverRuns && work.serverRuns.length) || (work.terminalIds && work.terminalIds.length) ||
    (work.engineTurns && work.engineTurns.length) || uncheckedOf(work)))
}

// 사람이 본 목록이 지금 도는 일을 다 덮는가. true 는 셸 안의 호출만 쓴다(무인 시험 손잡이 · 멈출 백엔드가 없는 설치).
function approves(confirmed, work) {
  if (confirmed === true) return true
  if (!confirmed || typeof confirmed !== 'object') return false
  const runs = new Set(Array.isArray(confirmed.runs) ? confirmed.runs : [])
  const terminals = new Set(Array.isArray(confirmed.terminals) ? confirmed.terminals : [])
  const engine = new Set(Array.isArray(confirmed.engine) ? confirmed.engine : [])
  const unchecked = Number.isInteger(confirmed.unchecked) ? confirmed.unchecked : 0
  return (work.serverRuns || []).every((id) => runs.has(id)) && (work.terminalIds || []).every((id) => terminals.has(id)) &&
    (work.engineTurns || []).every((key) => engine.has(key)) && uncheckedOf(work) <= unchecked
}

// 창에서 온 확인 — 사람이 본 목록(문자열 id 의 배열 셋과, 사람이 본 "확인하지 못한 채팅 엔진의 차례" 수)만 받는다. 셸 안의 호출만 쓰는 `true`(모두 멈춰도
// 된다)는 창에서 받지 않는다. 엔진의 차례 열쇠는 `<스레드 id>#<run id>` 이고 엔진의 run id 는 512자까지라 그 칸만 상한이 길다.
function seenList(raw) {
  if (!raw || typeof raw !== 'object') return false
  const ids = (v, most = 200) => (Array.isArray(v) ? v.filter((x) => typeof x === 'string' && x.length <= most).slice(0, 500) : [])
  const unchecked = Number.isInteger(raw.unchecked) && raw.unchecked > 0 ? Math.min(raw.unchecked, 10_000) : 0
  return { runs: ids(raw.runs), terminals: ids(raw.terminals), engine: ids(raw.engine, 600), unchecked }
}

const COUNT_FAILED = 'Nabla could not check what is running, so the update was not installed. Try again.'
const INSTALLER_MISSING = 'The downloaded update is missing, so it was not installed. Download it again.'
const UNSAVED_UNKNOWN = 'Nabla could not check for unsaved work, so the update was not installed. Try again.'

// 대화가 쉬기를 기다리는 동안 사람이 고른 것 하나(`now` = Restart now, `cancel` = Cancel) — 먼저 누른 것만 듣는다
function createRestChoice() {
  let made = null
  let wake = null
  const pressed = new Promise((resolve) => { wake = resolve })
  return { pressed, get made() { return made }, choose: (what) => { made = made || what; wake() } }
}

// 도는 대화를 걸음 사이에서 쉬게 하고, 하던 걸음(명령 · 도구)이 끝나기를 REST_SECONDS 까지 기다린다(D903 결정 4). 쉬게 하지 못하거나 상태를 읽지 못하면 적고
// 이어 간다: 업데이트가 이것 때문에 막히지 않고, 끊긴 걸음은 다시 뜬 엔진이 대화에 알린다. 요청마다 제 시간 상한이 있다(`backend.js`).
// 사람이 Cancel 을 골랐을 때만 거짓이다
async function restChats(deps, { choice, log, now, sleep }) {
  const show = deps.onResting || noop
  const ask = async (send) => {
    let why
    try {
      const { status, json } = await send()
      if (status === 200 && json && ['off', 'resting', 'rested'].includes(json.state)) return json
      why = `status ${status}`
    } catch (err) {
      why = String((err && err.message) || err)
    }
    log.warn('could not read whether the chats rest before the update', why)
    return null
  }
  const deadline = now() + REST_SECONDS * 1000 + REST_OVERTIME_MS
  let reply = await ask(() => deps.restStart(REST_SECONDS))
  let misses = 0
  while (reply && reply.state === 'resting' && misses < REST_MISSES && !choice.made) {
    if (now() >= deadline) {
      log.warn('the chats took too long to rest; updating anyway')
      break
    }
    show(reply.waiting)
    await Promise.race([sleep(REST_POLL_MS), choice.pressed])
    if (choice.made) break
    const next = await ask(() => deps.restStatus())
    misses = next ? 0 : misses + 1
    reply = next || reply
  }
  show(0)
  return choice.made !== 'cancel'
}

// 쉬던 대화를 다시 잇는다. 이것마저 닿지 않으면 엔진이 제 시한 뒤에 스스로 잇는다(`restartPause.ts`)
async function wakeChats(deps, log) {
  try {
    await deps.restCancel()
  } catch (err) {
    log.warn('could not let the chats go on after the update was put off', String((err && err.message) || err))
  }
}

// 두 단계 설치. 의존성은 접착층이 주입한다(시험은 가짜로):
//   busyWork() → {serverRuns: [id], cliRuns: n, terminalIds: [id], engineTurns: [열쇠], engineUnchecked: n, unknown: ['runs'|'terminals'|'engine']}
//               engineTurns 는 채팅 엔진에서 도는 차례(D659) — 셸은 그 차례를 멈추지 않고, 백엔드가 끝나면 감독이 엔진을 끝내 끊긴다. 그래서 사람이 본 목록에 든
//               차례만 끊는다. 다시 뜬 뒤 스스로 이어지는 대화(`enginePauses`, D903)는 여기 없고 설치를 붙잡지 않는다. 엔진이 답하지 않으면 `unknown` 의
//               'engine' 이고 설치하지 않는다. engineUnchecked 는 엔진이 확인하지 못한 차례 수(Chat 탭에서
//               직접 연 대화 등, D659 7) — 사람이 그 수 이상을 본 목록(`confirmed.unchecked`)이어야 끊는다
//   backendAlive() → bool        installerReady() → bool(받아 둔 설치 파일이 아직 있나)
//   stopRuns(ids, waitMs) → bool(목록이 비었나)
//   confirmUnsaved() → 약속 {proceed, reason?, finish?}(선택, D492) — 화면에 저장하지 않은 작업이 있으면 Save / Discard / Cancel 로 사람에게 묻는다.
//               proceed 가 아니면 설치를 미룬다(아무것도 멈추지 않았고 받아 둔 판은 그대로다). finish 는 되돌리지 않는 단계 앞에서 부른다(Discard 의 정리).
//   flushState() → 약속(선택) — 되돌리지 않는 단계 바로 앞에 셸이 지닌 것을 디스크에 적는다(웹 탭의 탭 파일 · 쿠키, D188). 상한 안에
//               끝나지 않거나 실패해도 설치는 간다
//   beginQuit()  되돌리지 않는 단계에 들어선다(창을 숨기고 끝내는 중으로)
//   stopBackend(graceMs) → 종료 정보 | null(시간 초과)            killTree() → 트리 강제 종료
//   portFree() → bool                                          quitAndInstall()
//   engineGone() → bool(선택, D659) — 백엔드가 감독하던 채팅 엔진의 프로세스가 사라졌나. 백엔드의 Job 이 엔진을 거두지만 엔진 층의 node.exe ·
//               node-pty 의 DLL 을 쥔 채면 설치 프로그램이 그 파일을 바꾸지 못한다 — 상한까지 기다리고, 넘으면 endEngine 으로 끝낸다
//   endEngine() → {ended: [pid], …} | null(선택, B08) — 상한을 넘겨도 살아 있는 엔진을 끝낸다. 셸은 감독이 띄운 그 프로세스임이 확인된 것만(층의 node ·
//               시작 시각) 끝낸다(`engine-end.js` — 그 번호는 다른 프로세스가 다시 받았을 수 있다). 끝낸 것이 있으면 사라졌는지 짧게 다시 본다. 끝낸 것이 없거나
//               그래도 남아 있어도 설치 프로그램에 넘긴다 — 되돌리지 않는 단계라 여기서 멈추면 숨은 앱만 남고, 쓰이는 파일 위에 새 판이 풀리는 것은
//               설치 프로그램이 막는다(`assets/installer.nsh` — 옮기지 못하면 다시 해 보다 옛 판을 그대로 둔 채 멈춘다)
// confirmed: {runs: [id], terminals: [id], engine: [열쇠], unchecked: n}(사람이 본 목록) · true(셸 안의 호출만) · false
// 되돌리지 않는 단계 바로 앞에서 한 번 더 센다 — 확인 · 저장 물음 · run 정지 사이에 새로 돈 일(엔진의 새 차례가 흔하다)은 본 목록 밖이라 보류하고, 셀 수 없으면 취소한다
// 돌려주는 것: {held, work}(본 목록 밖의 일이 돈다 — 화면이 목록을 다시 보이고 그 목록으로 다시 부른다) ·
// {ok: false, reason, work}(셀 수 없거나 · 서버 run 이 시간 안에 멈추지 않아 취소 — 창 · 백엔드는 그대로) ·
// {ok: false, reason, work, deferred: true}(저장하지 않은 작업을 사람이 남겨 두었거나 · 저장하지 못했거나 · 화면이 답하지 않아 미룸 — 창 · 백엔드 · 도는 일은 그대로) ·
// {ok: false, reason, missing: true}(설치 파일이 사라졌다 — 다시 받아야 한다) · {ok: true}
async function installUpdate(deps, { confirmed = false, choice = createRestChoice() } = {}) {
  const log = deps.log || quietLog
  const sleep = deps.sleep || delay
  const now = deps.now || Date.now
  const alive = deps.backendAlive ? deps.backendAlive() : Boolean(deps.busyWork)
  let work = { serverRuns: [], cliRuns: 0, terminalIds: [], unknown: [] }
  if (alive) {
    let counted = null
    try {
      counted = await deps.busyWork()
    } catch (err) {
      log.warn('could not count running work before the update', String((err && err.message) || err))
    }
    // 창 닫기(D146)와 달리 셀 수 없으면 설치하지 않는다 — 업데이트는 미룰 수 있고, 모르는 일을 끊으면 쓰다 만 작업 폴더가 남는다
    if (!counted || (counted.unknown && counted.unknown.length)) return { ok: false, reason: COUNT_FAILED, work: counted }
    work = counted
  }
  if (deps.installerReady && !deps.installerReady()) {
    log.warn('the downloaded installer is missing; not installing')
    return { ok: false, reason: INSTALLER_MISSING, missing: true, work }
  }
  if (workIsBusy(work) && !approves(confirmed, work)) return { held: true, work }
  // 저장하지 않은 작업(D492) — 도는 일을 멈추기로 한 확인 뒤, 무엇이든 멈추기 전에 묻는다. 보류(held)가 먼저인 까닭: 카드의 첫 시도는 사람이 아무것도 본 적
  // 없는 시도라 도는 일이 있으면 여기까지 오지 않고, 사람이 목록을 보고 확인한 시도에서 딱 한 번 묻는다. 미루면 아무것도 멈추지 않는다.
  let unsaved = null
  if (deps.confirmUnsaved) {
    try {
      unsaved = await deps.confirmUnsaved()
    } catch (err) {
      log.warn('could not check for unsaved work before the update', String((err && err.message) || err))
      return { ok: false, reason: UNSAVED_UNKNOWN, work, deferred: true }
    }
    if (!unsaved || unsaved.proceed !== true) {
      return { ok: false, reason: (unsaved && unsaved.reason) || UNSAVED_UNKNOWN, work, deferred: true }
    }
  }
  if (work.serverRuns && work.serverRuns.length) {
    const stopped = await deps.stopRuns(work.serverRuns, STOP_RUNS_WAIT_MS)
    if (!stopped) {
      log.warn('runs did not stop in time; update cancelled', { runs: work.serverRuns })
      return { ok: false, reason: `The running work did not stop within ${STOP_RUNS_WAIT_MS / 1000} seconds, so the update was cancelled. Try again.`, work }
    }
  }
  if (deps.flushState) {
    try {
      await Promise.race([Promise.resolve().then(() => deps.flushState()), sleep(FLUSH_STATE_WAIT_MS)])
    } catch (err) {
      log.warn('could not save the shell state before the update', String((err && err.message) || err))
    }
  }
  // 도는 대화를 쉬게 하고(D903 결정 4) 그 뒤에 다시 센다 — 그래야 기다리는 사이에 생긴 일을 본다. 설치로 가지 않는 모든 길은 쉬던 대화를 다시 잇게 한다:
  // 앱은 떠 있는데 대화만 서 있으면 안 된다
  const rests = Boolean(alive && deps.restStart)
  let going = false
  try {
    if (rests && !await restChats(deps, { choice, log, now, sleep })) return { ok: false, cancelled: true, work }
    // 다시 세기 — 정리와 되돌리지 않는 단계 바로 앞이다. 첫 셈 뒤(사람이 목록을 보고 · 저장 물음에 답하고 · run 이 멈추고 · 셸이 상태를 적고 · 대화가 쉬는 동안)에
    // 시작된 일을 본 목록과 맞댄다. 엔진의 차례는 셸이 멈추지 않으므로 본 목록 밖의 차례가 보이면 아무것도 끝내지 않고 보류한다(앞에서 멈춘 서버 run 은 `stopped`
    // 라 다음에 재개된다). 셀 수 없으면 취소한다. Discard 의 정리는 이 셈 뒤라, 보류 · 취소되면 아무것도 버려지지 않는다(D492 5).
    // 남는 틈은 셈 자체, 정리(FLUSH_STATE_WAIT_MS 까지), 백엔드가 멈추는 동안(BACKEND_GRACE_MS)에 엔진이 받아들인 차례다(D659 7)
    if (alive) {
      let again = null
      try {
        again = await deps.busyWork()
      } catch (err) {
        log.warn('could not count running work again before the update', String((err && err.message) || err))
      }
      if (!again || (again.unknown && again.unknown.length)) return { ok: false, reason: COUNT_FAILED, work: again }
      if (workIsBusy(again) && !approves(confirmed, again)) return { held: true, work: again }
    }
    // Discard 를 고른 작업의 정리는 마지막 셈과 되돌리지 않는 단계 사이다 — 앞의 단계(run 정지 · 다시 세기)가 취소 · 보류되면 아무것도 버려지지 않아야 한다. 오래 걸리면 그냥 간다.
    if (unsaved && unsaved.finish) {
      try {
        await Promise.race([Promise.resolve().then(() => unsaved.finish()), sleep(FLUSH_STATE_WAIT_MS)])
      } catch (err) {
        log.warn('could not finish discarding the unsaved work before the update', String((err && err.message) || err))
      }
    }
    going = true
  } finally {
    if (rests && !going) await wakeChats(deps, log)
  }
  // 되돌리지 않는 단계
  if (deps.beginQuit) deps.beginQuit()
  let exited = null
  try {
    exited = await deps.stopBackend(BACKEND_GRACE_MS)
  } catch (err) {
    log.warn('backend stop failed before the update', String((err && err.message) || err))
  }
  if (!exited) {
    log.warn('backend did not stop in time; ending its process tree', { graceMs: BACKEND_GRACE_MS })
    await deps.killTree()
  }
  // 포트는 파일이 아니다 — 백엔드는 위에서 끝났거나 트리째 끝냈고, 그래도 포트가 잡혀 있으면 남이 잡았거나 백엔드가 끝나지 않은 것이다. 뒤쪽이면 그
  // 프로세스가 쥔 파일은 설치 프로그램이 막는다(아래 엔진과 같다). 그래서 상한을 넘으면 그대로 넘긴다.
  const deadline = now() + PORT_FREE_WAIT_MS
  while (deps.portFree && !(await deps.portFree())) {
    if (now() >= deadline) {
      log.warn('the backend port is still in use; installing anyway')
      break
    }
    await sleep(200)
  }
  // 채팅 엔진(D659) — 백엔드가 끝났으니 Job 이 엔진도 거두는 중이다. 묻기가 던지면 아직 도는 것으로 보고 상한까지 기다린다.
  let unchecked = false
  const engineRunning = async () => {
    try {
      return !(await deps.engineGone())
    } catch (err) {
      if (!unchecked) log.warn('could not check the chat engine before the update', String((err && err.message) || err))
      unchecked = true
      return true
    }
  }
  // 엔진이 사라지기를 그 상한까지 기다린다 → 아직 도는가
  const engineLeft = async (waitMs) => {
    const until = now() + waitMs
    while (await engineRunning()) {
      if (now() >= until) return true
      await sleep(200)
    }
    return false
  }
  if (deps.engineGone && (await engineLeft(ENGINE_GONE_WAIT_MS))) {
    // 상한을 넘겼다(B08) — 엔진이 층의 파일을 쥔 채 넘어가면 설치 프로그램이 그 파일을 바꾸지 못한다. 조용히 넘기지 않고 끝낸다. 끝내기가 던지거나
    // 상한(ENGINE_END_WAIT_MS) 안에 돌아오지 않아도 설치는 간다 — 여기는 되돌리지 않는 단계라 멈추면 숨은 앱만 남는다.
    let ended = null
    if (deps.endEngine) {
      log.warn('the chat engine is still running; ending it')
      const late = Symbol('late')
      try {
        // 끝내기를 먼저 시작하고 상한을 잰다(동기로 던져도 약속의 거절로 받는다)
        const attempt = (async () => deps.endEngine())()
        ended = await Promise.race([attempt, sleep(ENGINE_END_WAIT_MS).then(() => late)])
      } catch (err) {
        log.warn('could not end the chat engine before the update', String((err && err.message) || err))
      }
      if (ended === late) {
        log.warn('ending the chat engine took too long', { waitMs: ENGINE_END_WAIT_MS })
        ended = null
      }
    }
    // 끝낸 것이 있으면 사라졌는지 짧게 다시 본다. 끝낸 것이 없으면(남의 PID · 경로를 물을 수 없음 · 도구 실패) 더 기다려도 달라지지 않는다.
    const killed = Boolean(ended && Array.isArray(ended.ended) && ended.ended.length)
    if (killed && !(await engineLeft(ENGINE_END_GONE_WAIT_MS))) {
      log.info('the chat engine was ended before the update', ended)
    } else {
      // 쓰이는 파일 위에 새 판이 풀리지는 않는다 — 옛 제거기는 옮기지 못한 파일을 되돌리고 멈추고, 제거기가 돌지 못한 갱신은 `assets/installer.nsh` 가
      // resources 를 옮기지 못하면 다시 해 보다 멈춘다(사람이 있으면 Retry / Cancel 로 묻는다). 옛 판이 그대로 남아 다음 기동이 설치되지 않았다고 알린다.
      log.warn('the chat engine was not seen to exit; the installer stops rather than install over files that are in use', ended)
    }
  }
  deps.quitAndInstall()
  return { ok: true }
}

module.exports = {
  STATES,
  CHECK_INTERVAL_MS,
  MIN_FOCUS_INTERVAL_MS,
  BACKOFF_BASE_MS,
  BACKOFF_CAP_MS,
  STOP_RUNS_WAIT_MS,
  BACKEND_GRACE_MS,
  ENGINE_GONE_WAIT_MS,
  ENGINE_END_WAIT_MS,
  ENGINE_END_GONE_WAIT_MS,
  FLUSH_STATE_WAIT_MS,
  REST_SECONDS,
  REST_POLL_MS,
  REST_OVERTIME_MS,
  REST_MISSES,
  MAX_RELEASE_NOTES,
  MAX_RELEASE_NOTE_CHARS,
  MAX_RELEASE_NOTES_INPUT_CHARS,
  UNSAVED_UNKNOWN,
  parseReleaseNotes,
  _createReleaseNotesStats,
  sanitizePlainNotes,
  createRestChoice,
  initialStatus,
  transition,
  installAfterDownload,
  classify,
  backoffMs,
  dueCheck,
  seenList,
  installUpdate,
}
