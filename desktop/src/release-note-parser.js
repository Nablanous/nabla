'use strict'
const Parser = require('parse5/lib/parser')
const OpenElementStack = require('parse5/lib/parser/open-element-stack')
const Tokenizer = require('parse5/lib/tokenizer')
const defaultTreeAdapter = require('parse5/lib/tree-adapters/default')

const HTML_NS = 'http://www.w3.org/1999/xhtml'
const SVG_NS = 'http://www.w3.org/2000/svg'
const MATH_NS = 'http://www.w3.org/1998/Math/MathML'
const NUMBERED_HEADERS = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6']
const TABLE_BODY_TAGS = ['tbody', 'thead', 'tfoot']
const HTML_SCOPING_TAGS = new Set(['applet', 'caption', 'html', 'marquee', 'object', 'table', 'td', 'template', 'th'])
const SVG_SCOPING_TAGS = new Set(['desc', 'foreignObject', 'title'])
const MATH_SCOPING_TAGS = new Set(['annotation-xml', 'mi', 'mn', 'mo', 'ms', 'mtext'])

function isGeneralScopeBarrier(tn, ns) {
  if (ns === HTML_NS) return HTML_SCOPING_TAGS.has(tn)
  if (ns === SVG_NS) return SVG_SCOPING_TAGS.has(tn)
  if (ns === MATH_NS) return MATH_SCOPING_TAGS.has(tn)
  return false
}

function isButtonScopeBarrier(tn, ns) {
  return (ns === HTML_NS && tn === 'button') || isGeneralScopeBarrier(tn, ns)
}

function isListItemScopeBarrier(tn, ns) {
  return (ns === HTML_NS && (tn === 'ul' || tn === 'ol')) || isGeneralScopeBarrier(tn, ns)
}

function isTableScopeBarrier(tn, ns) {
  return ns === HTML_NS && (tn === 'table' || tn === 'template' || tn === 'html')
}

function isTableBodyScopeBarrier(tn, ns) {
  return ns === HTML_NS && (tn === 'table' || tn === 'html')
}

function createScopeTracker(isBarrier, stats = null) {
  const frames = [{ barrierIdx: -1, barrierTn: null, barrierNs: null, counts: Object.create(null) }]
  return {
    reset() {
      frames.length = 1
      frames[0] = { barrierIdx: -1, barrierTn: null, barrierNs: null, counts: Object.create(null) }
    },
    push(idx, tn, ns) {
      if (isBarrier(tn, ns)) {
        frames.push({ barrierIdx: idx, barrierTn: tn, barrierNs: ns, counts: Object.create(null) })
      } else if (ns === HTML_NS) {
        const c = frames[frames.length - 1].counts
        c[tn] = (c[tn] || 0) + 1
      }
    },
    pop(tn, ns) {
      if (isBarrier(tn, ns)) {
        if (frames.length > 1) frames.pop()
      } else if (ns === HTML_NS) {
        frames[frames.length - 1].counts[tn]--
      }
    },
    canAdjustAboveTop(idx, tn, ns) {
      return !isBarrier(tn, ns) && idx > frames[frames.length - 1].barrierIdx
    },
    adjustTop(tn, ns, delta) {
      if (ns !== HTML_NS) return
      const c = frames[frames.length - 1].counts
      c[tn] = (c[tn] || 0) + delta
    },
    has(tagName) {
      const top = frames[frames.length - 1]
      if (top.counts[tagName] > 0) return true
      if (top.barrierTn === tagName && top.barrierNs === HTML_NS) return true
      return frames.length === 1
    },
    hasAny(tagNames) {
      const top = frames[frames.length - 1]
      for (let i = 0; i < tagNames.length; i++) {
        if (stats) stats.scopeLoopIters++
        const tn = tagNames[i]
        if (top.counts[tn] > 0 || (top.barrierTn === tn && top.barrierNs === HTML_NS)) return true
      }
      return frames.length === 1
    },
  }
}

// 시험 전용 실작업 계측기: openElements.items 배열의 실제 원소 읽기/쓰기(선형 스캔 · splice 등)를 센다.
function wrapStackItems(items, stats) {
  const isIndex = (prop) => {
    if (typeof prop !== 'string' || prop.length === 0) return false
    const c = prop.charCodeAt(0)
    return c >= 48 && c <= 57
  }
  return new Proxy(items, {
    get(target, prop, receiver) {
      if (isIndex(prop)) stats.stackItemReads++
      return Reflect.get(target, prop, receiver)
    },
    set(target, prop, value, receiver) {
      if (isIndex(prop)) stats.stackItemWrites++
      return Reflect.set(target, prop, value, receiver)
    },
  })
}

// 시험 전용 실작업 계측기: parse5 treeAdapter 호출(getTagName · getNamespaceURI · 트리 조작 등)을 실제 호출 지점에서 센다.
function wrapTreeAdapter(adapter, stats) {
  const wrapped = Object.create(null)
  for (const key of Object.keys(adapter)) {
    const value = adapter[key]
    wrapped[key] = typeof value === 'function'
      ? (...args) => { stats.treeAdapterOps++; return value.apply(adapter, args) }
      : value
  }
  return wrapped
}

// parse5 OpenElementStack 의 스코프 조회를 O(1)로 가속해 깊은 중첩(`<div>` 반복)에서도 전체 파싱을 O(n)으로 유지한다.
class FastOpenElementStack extends OpenElementStack {
  constructor(document, treeAdapter, stats = null) {
    super(document, treeAdapter)
    this._stats = stats
    this._generalScope = createScopeTracker(isGeneralScopeBarrier, stats)
    this._buttonScope = createScopeTracker(isButtonScopeBarrier, stats)
    this._listScope = createScopeTracker(isListItemScopeBarrier, stats)
    this._tableScope = createScopeTracker(isTableScopeBarrier, stats)
    this._tableBodyScope = createScopeTracker(isTableBodyScopeBarrier, stats)
    this._scopes = [this._generalScope, this._buttonScope, this._listScope, this._tableScope, this._tableBodyScope]
    this.svgCount = 0
  }

  _rebuildScopes() {
    if (this._stats) this._stats.scopeRebuilds++
    for (let s = 0; s < this._scopes.length; s++) this._scopes[s].reset()
    this.svgCount = 0
    for (let i = 0; i <= this.stackTop; i++) {
      if (this._stats) this._stats.scopeLoopIters++
      const el = this.items[i]
      const tn = this.treeAdapter.getTagName(el)
      const ns = this.treeAdapter.getNamespaceURI(el)
      if (ns === SVG_NS) this.svgCount++
      for (let s = 0; s < this._scopes.length; s++) this._scopes[s].push(i, tn, ns)
    }
  }

  push(element) {
    super.push(element)
    const tn = this.treeAdapter.getTagName(element)
    const ns = this.treeAdapter.getNamespaceURI(element)
    if (ns === SVG_NS) this.svgCount++
    for (let s = 0; s < this._scopes.length; s++) this._scopes[s].push(this.stackTop, tn, ns)
  }

  pop() {
    const el = this.items[this.stackTop]
    super.pop()
    if (!el) return
    const tn = this.treeAdapter.getTagName(el)
    const ns = this.treeAdapter.getNamespaceURI(el)
    if (ns === SVG_NS) this.svgCount--
    for (let s = 0; s < this._scopes.length; s++) this._scopes[s].pop(tn, ns)
  }

  replace(oldElement, newElement) {
    const oldTn = this.treeAdapter.getTagName(oldElement)
    const oldNs = this.treeAdapter.getNamespaceURI(oldElement)
    const newTn = this.treeAdapter.getTagName(newElement)
    const newNs = this.treeAdapter.getNamespaceURI(newElement)
    super.replace(oldElement, newElement)
    if (oldTn !== newTn || oldNs !== newNs) this._rebuildScopes()
  }

  insertAfter(referenceElement, newElement) {
    const insertionIdx = this._indexOf(referenceElement) + 1
    super.insertAfter(referenceElement, newElement)
    const tn = this.treeAdapter.getTagName(newElement)
    const ns = this.treeAdapter.getNamespaceURI(newElement)
    if (ns === SVG_NS) this.svgCount++
    let fast = true
    for (let s = 0; s < this._scopes.length; s++) {
      if (!this._scopes[s].canAdjustAboveTop(insertionIdx, tn, ns)) {
        fast = false
        break
      }
    }
    if (fast) {
      for (let s = 0; s < this._scopes.length; s++) this._scopes[s].adjustTop(tn, ns, 1)
    } else {
      this._rebuildScopes()
    }
  }

  popAllUpToHtmlElement() {
    super.popAllUpToHtmlElement()
    this._rebuildScopes()
  }

  remove(element) {
    const idx = this._indexOf(element)
    if (idx === -1) return
    const tn = this.treeAdapter.getTagName(element)
    const ns = this.treeAdapter.getNamespaceURI(element)
    super.remove(element)
    if (ns === SVG_NS) this.svgCount--
    let fast = true
    for (let s = 0; s < this._scopes.length; s++) {
      if (!this._scopes[s].canAdjustAboveTop(idx, tn, ns)) {
        fast = false
        break
      }
    }
    if (fast) {
      for (let s = 0; s < this._scopes.length; s++) this._scopes[s].adjustTop(tn, ns, -1)
    } else {
      this._rebuildScopes()
    }
  }

  hasInScope(tagName) {
    if (this._stats) this._stats.scopeLookups++
    return this._generalScope.has(tagName)
  }

  hasNumberedHeaderInScope() {
    if (this._stats) this._stats.scopeLookups++
    return this._generalScope.hasAny(NUMBERED_HEADERS)
  }

  hasInListItemScope(tagName) {
    if (this._stats) this._stats.scopeLookups++
    return this._listScope.has(tagName)
  }

  hasInButtonScope(tagName) {
    if (this._stats) this._stats.scopeLookups++
    return this._buttonScope.has(tagName)
  }

  hasInTableScope(tagName) {
    if (this._stats) this._stats.scopeLookups++
    return this._tableScope.has(tagName)
  }

  hasTableBodyContextInTableScope() {
    if (this._stats) this._stats.scopeLookups++
    return this._tableBodyScope.hasAny(TABLE_BODY_TAGS)
  }
}

class LinearHtmlParser extends Parser {
  constructor(options, stats = null) {
    super(options)
    this._stats = stats
  }

  _bootstrap(document, fragmentContext) {
    super._bootstrap(document, fragmentContext)
    this.openElements = new FastOpenElementStack(this.document, this.treeAdapter, this._stats)
    // 스코프 조회나 스택 조작이 원소를 선형 탐색하면 items Proxy 의 실제 원소 접근 횟수가 O(n^2)로 증가한다.
    if (this._stats) this.openElements.items = wrapStackItems(this.openElements.items, this._stats)
  }

  _processInputToken(token) {
    if (this._stats) {
      // tokens · attrs 는 입력 단위 카운트다(parse5 토크나이저 내부 문자 전이 횟수 자체는 계측하지 않는다).
      this._stats.tokens++
      if (token && Array.isArray(token.attrs)) this._stats.attrs += token.attrs.length
    }
    return super._processInputToken(token)
  }
}

function parseFragmentLinear(html, stats = null) {
  if (stats) stats.parseCalls++
  let eofStartOffset = -1
  const parserOptions = {
    sourceCodeLocationInfo: true,
    onParseError(err) {
      if (err && err.code === 'eof-in-tag' && parser.openElements && parser.openElements.svgCount === 0 && parser.openElements.tmplCount === 0) {
        const tok = parser.tokenizer && parser.tokenizer.currentToken
        if (tok && tok.type === Tokenizer.START_TAG_TOKEN && tok.location && typeof tok.location.startOffset === 'number') {
          eofStartOffset = tok.location.startOffset
        }
      }
    },
  }
  if (stats) parserOptions.treeAdapter = wrapTreeAdapter(defaultTreeAdapter, stats)
  const parser = new LinearHtmlParser(parserOptions, stats)
  const fragment = parser.parseFragment(html, null)
  return { fragment, eofStartOffset }
}

module.exports = { parseFragmentLinear }
