import { memo, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkCjkFriendly from 'remark-cjk-friendly/parseOnly'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import remarkPandocDollarMath from '../lib/pandocDollarMath.js'
import { outsideHost } from '../lib/outsidePicture.js'
import { IconCheck, IconCopy } from './icons.jsx'

// 플러그인 목록은 모듈 상수 — 렌더마다 새 배열이면 react-markdown 이 처리기를 새로 짠다.
// `$` 한 개짜리 수식은 remark-math 가 아니라 Pandoc 규칙의 pandocDollarMath 가 읽는다 — remark-math 는 `$` 두 개 사이를 무조건 수식으로 그려
// 가격이 두 번 든 문단("$20 … $1.5")이 통째로 수식이 됐다. `$$…$$` 와 블록 수식은 remark-math 가 그대로 맡는다.
const REMARK_PLUGINS = [remarkGfm, remarkCjkFriendly, [remarkMath, { singleDollarTextMath: false }], remarkPandocDollarMath]
const NO_REHYPE_PLUGINS = []

// KaTeX(JS 와 CSS)는 수식이 있을 수 있는 글(`$` 또는 ```math 울타리)이 처음 그려질 때 받는다. 받는 동안 수식 자리에는 자리표가 서고(원문 코드가 번쩍이지 않는다),
// 받지 못하면 원문 그대로 코드로 보인다.
const MAY_HOLD_MATH = /\$|(?:`{3}|~{3})[ \t]*math\b/
let katexPlugins = null
let katexLoad = null
function loadKatex() {
  katexLoad ||= Promise.all([import('rehype-katex'), import('katex/dist/katex.min.css')])
    .then(([plugin]) => { katexPlugins = [plugin.default] })
    .catch(() => { katexLoad = null })     // 다음에 수식 글이 새로 붙을 때 다시 받는다
  return katexLoad
}

// remark-math 와 ```math 울타리가 남기는 수식 원소(`code.language-math`, 블록은 `pre` 안)를 자리표로 바꾼다
const isMath = (node) => node?.type === 'element' && [].concat(node.properties?.className || []).includes('language-math')
const mathPending = (block) => ({
  type: 'element', tagName: block ? 'div' : 'span',
  properties: { className: ['math-pending', 'text-dim'], role: 'img', ariaLabel: 'Loading formula' },
  children: [{ type: 'text', value: '…' }],
})
function holdMath(node) {
  if (!node.children) return
  node.children = node.children.map((child) => {
    const fenced = child.tagName === 'pre' ? child.children?.find(isMath) : null
    if (fenced) return mathPending(true)
    if (isMath(child)) return mathPending(child.properties.className.includes('math-display'))
    holdMath(child)
    return child
  })
}
const PENDING_REHYPE_PLUGINS = [() => holdMath]

function useRehypePlugins(text) {
  const needed = MAY_HOLD_MATH.test(text)
  const [failed, setFailed] = useState(false)
  const [, setReady] = useState(() => katexPlugins !== null)
  useEffect(() => {
    if (!needed) return undefined
    let live = true
    loadKatex().then(() => {
      if (!live) return
      setReady(katexPlugins !== null)
      setFailed(katexPlugins === null)
    })
    return () => { live = false }
  }, [needed])
  if (!needed) return NO_REHYPE_PLUGINS
  return katexPlugins || (failed ? NO_REHYPE_PLUGINS : PENDING_REHYPE_PLUGINS)
}

// 코드 블록 — `pre` 를 상대 위치 틀로 감싸고 오른쪽 위에 복사 단추를 둔다. 단추는 `pre` 의 **형제**다: `pre` 안에 두면 코드 글(`textContent`)이
// 단추 글만큼 변해 코드 글을 단언하는 시험·복사 결과가 오염된다. 단추 이름은 `Copy code` — 답 꼬리의 `Copy`(답 전체 복사)와 이름이 겹치지 않는다.
// 마우스를 올리거나 포커스가 안에 오면 보이지만 DOM 에는 늘 있다(opacity — 키보드로 닿는다). 누르면 코드 글을 클립보드로 보내고 1.5초 `Copied`,
// 클립보드를 못 쓰면 `Copy failed`.
function CodeBlock({ node: _node, children, ...props }) {
  const preRef = useRef(null)
  const timer = useRef(0)
  const [flash, setFlash] = useState('')
  useEffect(() => () => clearTimeout(timer.current), [])
  const copy = () => {
    const done = (msg) => {
      setFlash(msg)
      clearTimeout(timer.current)
      timer.current = setTimeout(() => setFlash(''), 1500)
    }
    const code = preRef.current?.textContent ?? ''
    if (!navigator.clipboard?.writeText) { done('Copy failed'); return }
    navigator.clipboard.writeText(code).then(() => done('Copied')).catch(() => done('Copy failed'))
  }
  return (
    <div className="group relative">
      <pre ref={preRef} {...props}>{children}</pre>
      <button type="button" onClick={copy} aria-label="Copy code" title="Copy code"
        className="btn-secondary btn-sm absolute top-1.5 right-1.5 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100">
        {flash ? <span role="status">{flash}</span> : null}
        {flash === 'Copied' ? <IconCheck size={12} /> : <IconCopy size={12} />}
      </button>
    </div>
  )
}

// 링크 - 웹 주소는 새 창으로 연다. 이 창에서 열면 Nabla 가 그 페이지로 바뀐다. 파일을 가리키는 링크는 글로만 남긴다: 에이전트는 답에 파일 링크를 자주 적는데
// react-markdown 이 `file:` 과 `C:` 주소를 비우고, 빈 링크나 상대 경로를 누르면 앱이 통째로 다시 열려 보던 자리를 잃는다. `#` 은 각주가 제자리로 가는 링크다.
const ADDRESS = /^(?:#|[a-z][a-z\d+.-]*:)/i
const WEB = /^https?:/i
const NEW_WINDOW = { target: '_blank', rel: 'noopener noreferrer' }
function Link({ node: _node, href, children, ...props }) {
  if (!ADDRESS.test(href || '')) return <span>{children}</span>
  return <a {...props} href={href} {...(WEB.test(href) ? NEW_WINDOW : null)}>{children}</a>
}

// 그림 - 바깥의 것은 눌러야 불러온다(D876). 고른 주소는 이 창이 기억해 다시 그려도 묻지 않는다
const chosenPictures = new Set()
function Picture({ node: _node, src, alt, ...props }) {
  const [loaded, setLoaded] = useState(() => chosenPictures.has(src))
  const host = loaded ? null : outsideHost(src, window.location.origin)
  if (host === null) return <img {...props} src={src} alt={alt || ''} />
  const load = (event) => { event.preventDefault(); chosenPictures.add(src); setLoaded(true) }     // 링크 안의 그림이면 이번 누름은 그림만 부른다
  return <button type="button" className="btn-secondary btn-sm" title={alt || undefined} onClick={load}>Load picture from {host}</button>
}

const COMPONENTS = { pre: CodeBlock, a: Link, img: Picture }

// memo — 같은 글이면 다시 파싱하지 않는다(D118 감사 F-6). 채팅은 run 이벤트마다 대화 전체를 다시 그리는데, 옛 판은 그때마다
// 지난 답변 전부를 markdown + KaTeX 로 다시 파싱해 긴 세션에서 스트리밍이 끊겨 보였다.
function Markdown({ children, skipHtml = false }) {
  const text = children || ''
  const rehypePlugins = useRehypePlugins(String(text))
  return (
    <div className="markdown text-base leading-relaxed">
      <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={rehypePlugins} components={COMPONENTS} skipHtml={skipHtml}>
        {text}
      </ReactMarkdown>
    </div>
  )
}

export default memo(Markdown)
