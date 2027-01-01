// 서버의 글 한 편을 판과 함께 고치는 칸 — Agent Hub 의 에이전트 시스템 프롬프트가 쓰고, 스킬 원문 · Del 의 지시문 · 스킬도 같은 칸이다.
// 상태는 textDraft.js 의 작은 모델 하나다. 글은 늘 전문이고 칸은 글만큼 자란다(`field-sizing-content`, 높이 상한 없음).
// 저장은 열 때의 판(`doc.version`)을 같이 보낸다. 그사이 다른 곳이 고쳤으면(409) 그 문장과 Reload(다시 읽기 - 고친 글은 버린다)가 선다.
// 고칠 수 없는 글(`editable: false`)은 전문을 읽기 전용으로 두고 서버의 까닭을 그대로 보인다.
// testid 는 접두 하나에서 나온다 — `<testId>-editor` · `-input` · `-save` · `-revert` · `-count` · `-status` · `-text` · `-reason`.
// 부르는 쪽이 글 한 편마다 `key` 를 주어 그린다(에이전트 · 스킬이 바뀌면 새로 읽는다). `load` · `save` 는 처음 받은 함수가 아니라 최신 렌더의 것을 부른다.
// `confirm(doc)` 을 주면 저장소 파일이다 - Save 는 바로 쓰지 않고 확인 창(RepositoryFileConfirm, `{body, note}`)을 거친다. Cancel 은 고친 글을 그대로 둔다.
// 그래서 떠남 보호(useDirtyGuard)는 그 칸에 Save 를 내지 않는다(Discard 만) - 셸의 Save 가 사람의 확인을 건너뛰면 안 된다.
import { useEffect, useReducer, useRef, useState } from 'react'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { Button } from '../../components/ui/index.js'
import { studioError } from '../../lib/studioError.js'
import { useDirtyGuard } from '../../lib/useDirtyGuard.js'
import RepositoryFileConfirm from './RepositoryFileConfirm.jsx'
import { draftReducer, initialDraft, isDirty } from './textDraft.js'

const number = (n) => n.toLocaleString('en-US')

// 서버의 답을 칸이 믿는 모양으로 읽는 문 - 글과 판이 없는 답(이 라우트를 모르는 서버 · 엉뚱한 응답)은 읽기 실패로 다룬다. 칸 안에서는 다시 재지 않는다
function parseDoc(doc) {
  if (!doc || typeof doc.text !== 'string' || typeof doc.version !== 'string') throw new Error('Its text is missing')
  return doc
}

export default function TextFileEditor({ load, save, testId, label, ariaLabel, placeholder = '', showCount = false,
                                         above = null, confirm = null, syncDoc = null, saveNote = null, showReload = true,
                                         onSaved = null, onDirty = null, onReady = null }) {
  const [state, dispatch] = useReducer(draftReducer, syncDoc ? { ...initialDraft, phase: 'ready', doc: parseDoc(syncDoc), draft: syncDoc.text } : initialDraft)
  const [reads, setReads] = useState(0)                   // Reload · Retry 가 올린다
  const [confirming, setConfirming] = useState(false)
  const latest = useRef({ load, onDirty, onReady })
  latest.current = { load, onDirty, onReady }
  useEffect(() => {
    if (syncDoc) {
      dispatch({ type: 'sync', doc: parseDoc(syncDoc) })
      return undefined
    }
    let stale = false
    latest.current.load()
      .then(parseDoc)
      .then((doc) => { if (!stale) dispatch({ type: 'loaded', doc }) })
      .catch((err) => { if (!stale) dispatch({ type: 'loadFailed', problem: studioError(err, { doing: 'read this file' }) }) })
    return () => { stale = true }
  }, [reads, syncDoc?.version, syncDoc?.text, syncDoc?.editable, syncDoc?.reason])
  const dirty = isDirty(state)
  useEffect(() => { latest.current.onDirty?.(dirty) }, [dirty])
  useEffect(() => () => latest.current.onDirty?.(false), [])
  useEffect(() => { if (state.phase !== 'loading') latest.current.onReady?.() }, [state.phase])

  const doc = state.doc
  const limit = doc?.limit || null
  const over = limit !== null && state.draft.length > limit
  const doSave = async () => {
    if (!doc || state.saving) return false
    const sent = state.draft
    dispatch({ type: 'saving' })
    try {
      const fresh = parseDoc(await save(sent, doc.version))
      dispatch({ type: 'saved', doc: fresh, sent })
      onSaved?.(fresh)
      return true
    } catch (err) {
      dispatch({ type: 'refused', problem: studioError(err, { doing: 'save the change' }) })
      return false
    }
  }
  useDirtyGuard({ label, dirty, save: confirm ? undefined : doSave, discard: () => dispatch({ type: 'revert' }) })

  if (state.phase === 'loading') return <ActivityIndicator label="Loading" className="text-xs text-dim py-1.5" />
  if (state.phase === 'failed') return <StudioError error={state.error} onRetry={() => setReads((n) => n + 1)} className="py-1.5" />
  return (
    <div className="py-1.5" data-testid={`${testId}-editor`}>
      {above?.(doc)}
      {/* 고칠 수 없는 까닭은 글 위에 둔다 - 긴 글(Del 의 지시문)의 끝에 두면 내려가야 보인다 */}
      {!doc.editable && doc.reason && <div className="text-xs text-dim mb-1.5" data-testid={`${testId}-reason`}>{doc.reason}</div>}
      {doc.editable ? (
        <textarea className="input w-full leading-relaxed field-sizing-content min-h-24 resize-none" value={state.draft}
          onChange={(e) => dispatch({ type: 'edit', text: e.target.value })} placeholder={placeholder} aria-label={ariaLabel}
          spellCheck={false} data-testid={`${testId}-input`} />
      ) : doc.text ? (
        <div className="text-sm leading-relaxed text-ink whitespace-pre-wrap break-words" data-testid={`${testId}-text`}>{doc.text}</div>
      ) : null}
      {doc.editable && (
        <div className="flex items-center justify-end gap-2 mt-1.5 flex-wrap">
          {dirty && saveNote && <span className="mr-auto text-xs text-mut" data-testid={`${testId}-save-note`}>{saveNote}</span>}
          {state.saved && !dirty && <span className="text-xs text-ok" role="status" data-testid={`${testId}-status`}>Saved</span>}
          {showCount && limit !== null && (
            <span className={`text-xs tabular-nums ${over ? 'text-err' : 'text-dim'}`} data-testid={`${testId}-count`}>
              {number(state.draft.length)} / {number(limit)}
            </span>
          )}
          {dirty && (
            <>
              <button type="button" className="btn-secondary btn-sm" onClick={() => dispatch({ type: 'revert' })} disabled={state.saving}
                data-testid={`${testId}-revert`}>Revert</button>
              <button type="button" className="btn-primary btn-sm" onClick={confirm ? () => setConfirming(true) : doSave} disabled={state.saving || over}
                data-testid={`${testId}-save`}>{state.saving ? 'Saving…' : 'Save'}</button>
            </>
          )}
        </div>
      )}
      {confirming && confirm && (
        <RepositoryFileConfirm {...confirm(doc)} onCancel={() => setConfirming(false)}
          onContinue={() => { setConfirming(false); doSave() }} />
      )}
      {state.error && (
        <div className="mt-1.5 flex items-start gap-2 flex-wrap">
          <StudioError error={state.error} />
          {showReload && state.error.kind === 'conflict' && <Button size="sm" onClick={() => setReads((n) => n + 1)}>Reload</Button>}
        </div>
      )}
    </div>
  )
}
