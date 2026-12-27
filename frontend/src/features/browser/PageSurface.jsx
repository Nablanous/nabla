// 칸의 그림(D554) — 엔진이 보낸 프레임을 캔버스에 그리고, 그 위의 입력을 엔진으로 돌려보낸다. 셸의 WebContentsView 자리를 HTML 안에서 대신한다.
// 페이지는 서버 쪽 Chromium 에 사니 이 요소는 다시 만들어져도 페이지가 다시 실리지 않는다 — pane 을 쪼개거나 옮겨도 된다. 그림은 HTML 이라 메뉴 · 창이 그대로 위에 뜬다.
//
// 키는 보이지 않는 글 칸(`field`)이 받는다. 캔버스에는 IME 조합이 없고 붙여넣기 사건도 오지 않아서다 — 한글은 조합 중인 글을 `ime` 로, 끝난 글을 `text` 로 보낸다.
import { useCallback, useEffect, useRef } from 'react'
import { engineSurface, requestAddressFocus, browserCall } from './browserBridge.js'
import { appKeyAction, clipboardKey, keyEvent, modifiersOf, mouseButton, nextClick, pagePoint } from './pageInput.js'

const FIRST_FRAME_MS = 1500

export default function PageSurface({ tabId, label }) {
  const canvas = useRef(null)
  const field = useRef(null)
  const size = useRef(null)            // 마지막 프레임의 크기(CSS px) — 좌표를 맞추는 데 쓴다
  const composing = useRef(false)
  const pressed = useRef(0)
  const click = useRef(null)
  const moved = useRef(null)
  const wheel = useRef({ x: 0, y: 0, at: null })
  const raf = useRef(0)
  const surface = engineSurface()

  useEffect(() => {
    let alive = true
    let drawing = false
    let waiting = null
    let drawn = false
    // 움직이지 않는 페이지는 프레임을 시작할 때 한 장만 낸다 — 그 한 장이 이 그림이 붙기 전에 지나갔으면 다시 청한다
    const nudge = setTimeout(() => { if (alive && !drawn) surface.repaint(tabId) }, FIRST_FRAME_MS)
    const paint = async (frame) => {
      drawing = true
      const bitmap = await window.createImageBitmap(frame.image).catch(() => null)
      await new Promise((resolve) => { requestAnimationFrame(resolve) })
      const target = canvas.current
      if (alive && bitmap && target) {
        if (target.width !== bitmap.width) target.width = bitmap.width
        if (target.height !== bitmap.height) target.height = bitmap.height
        target.getContext('2d').drawImage(bitmap, 0, 0)
        size.current = { w: frame.w, h: frame.h }
        drawn = true
        target.dataset.frames = String(Number(target.dataset.frames || 0) + 1)
      }
      bitmap?.close()
      drawing = false
      surface.ackFrame(tabId, frame.ack)
      if (waiting && alive) { const next = waiting; waiting = null; paint(next) }
    }
    const off = surface.onFrame(tabId, (frame) => {
      if (!alive) return
      if (drawing) {
        // 앞선 그림이 도는 동안 온 프레임은 최신 것만 둔다 — 건너뛴 것도 확인해 스트림을 세우지 않는다
        if (waiting) surface.ackFrame(tabId, waiting.ack)
        waiting = frame
        return
      }
      paint(frame)
    })
    return () => { alive = false; clearTimeout(nudge); off() }
  }, [tabId, surface])

  const send = useCallback((event) => surface.sendInput(tabId, event), [tabId, surface])

  const point = (event) => pagePoint(event, canvas.current.getBoundingClientRect(), size.current)
  const flush = useCallback(() => {
    raf.current = 0
    if (moved.current) { send(moved.current); moved.current = null }
    const { x, y, at } = wheel.current
    if (at && (x || y)) send({ kind: 'mouse', type: 'mouseWheel', ...at, deltaX: x, deltaY: y })
    wheel.current = { x: 0, y: 0, at: null }
  }, [send])
  const queue = () => { if (!raf.current) raf.current = requestAnimationFrame(flush) }
  useEffect(() => () => { if (raf.current) cancelAnimationFrame(raf.current) }, [])

  const mouse = (type, event, extra = {}) => ({
    kind: 'mouse', type, ...point(event), button: mouseButton(event.button), buttons: event.buttons, modifiers: modifiersOf(event), ...extra,
  })

  const onPointerDown = (event) => {
    event.preventDefault()
    field.current?.focus({ preventScroll: true })
    event.currentTarget.setPointerCapture?.(event.pointerId)
    pressed.current += 1
    flush()
    click.current = nextClick(click.current, point(event), event.button, event.timeStamp)
    send(mouse('mousePressed', event, { clickCount: click.current.count }))
  }
  const onPointerUp = (event) => {
    if (!pressed.current) return
    pressed.current -= 1
    flush()
    send(mouse('mouseReleased', event, { clickCount: click.current?.count || 1 }))
  }
  const onPointerMove = (event) => { moved.current = mouse('mouseMoved', event, { button: pressed.current ? 'left' : 'none' }); queue() }

  // React 의 wheel 은 수동(passive)이라 페이지 스크롤을 막지 못한다
  useEffect(() => {
    const el = canvas.current
    const onWheel = (event) => {
      event.preventDefault()
      const scale = event.deltaMode === 1 ? 16 : 1
      wheel.current.x += event.deltaX * scale
      wheel.current.y += event.deltaY * scale
      wheel.current.at = { ...pagePoint(event, el.getBoundingClientRect(), size.current), modifiers: modifiersOf(event) }
      queue()
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [flush])  // eslint-disable-line react-hooks/exhaustive-deps

  const copySelection = async () => {
    const result = await surface.selection(tabId)
    if (result?.text) await navigator.clipboard?.writeText(result.text).catch(() => {})
  }

  const onKeyDown = (event) => {
    if (composing.current || event.key === 'Process' || event.isComposing) return
    event.stopPropagation()
    const action = appKeyAction(event)
    if (action) {
      event.preventDefault()
      if (action === 'focus-address') requestAddressFocus(tabId)
      else browserCall(action, tabId)
      return
    }
    const clip = clipboardKey(event)
    if (clip === 'v') return                                // 기본 동작이 `paste` 사건을 낸다
    if (clip) copySelection()
    event.preventDefault()
    send(keyEvent(event, 'down'))
  }
  const onKeyUp = (event) => {
    if (composing.current || event.key === 'Process') return
    event.stopPropagation()
    if (clipboardKey(event) === 'v' || appKeyAction(event)) return
    send(keyEvent(event, 'up'))
  }
  const clearField = () => { if (field.current) field.current.value = '' }
  const onPaste = (event) => {
    event.preventDefault()
    const text = event.clipboardData.getData('text')
    if (text) send({ kind: 'text', text })
  }
  // 조합이 끝난 글은 `compositionend` 가, 조합 없이 들어온 글(모바일 키보드 · 받아쓰기)은 `input` 이 보낸다
  const onInput = (event) => {
    if (composing.current) return
    const text = event.target.value
    clearField()
    if (text) send({ kind: 'text', text })
  }

  return (
    <div className="absolute inset-0 bg-white overflow-hidden" data-testid="page-surface" data-tab={tabId}>
      <canvas ref={canvas} data-testid="page-canvas" aria-label={label} role="img" className="block w-full h-full touch-none"
        onPointerDown={onPointerDown} onPointerUp={onPointerUp} onPointerMove={onPointerMove} onPointerCancel={onPointerUp}
        onContextMenu={(event) => event.preventDefault()} />
      <input ref={field} data-testid="page-keys" aria-label={`Type in ${label}`} autoComplete="off" autoCorrect="off" spellCheck={false}
        className="absolute left-0 top-0 w-px h-px opacity-0 pointer-events-none"
        onKeyDown={onKeyDown} onKeyUp={onKeyUp} onPaste={onPaste} onInput={onInput}
        onCompositionStart={() => { composing.current = true }}
        onCompositionUpdate={(event) => send({ kind: 'ime', text: event.data, at: event.data.length })}
        onCompositionEnd={(event) => {
          composing.current = false
          clearField()
          if (event.data) send({ kind: 'text', text: event.data })
          else send({ kind: 'ime', text: '', at: 0 })
        }} />
    </div>
  )
}
