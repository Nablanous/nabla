// 이 PC 의 모델로 도구 하나를 만들거나 고치는 창(D768) - 글을 받아 글을 내는 일 하나다(표 뽑기 · 분류 · 번역). 저장하기 전에 `Try it` 으로 그 모델에 그대로 물어본다.
// Labs 의 모델은 사람이 거기에 적은 이름 · 설명 · 지시문으로 칸이 차 있다. 손대지 않은 칸은 모델을 바꾸면 그 모델의 글로 바뀐다.
// `What it does` 는 다른 에이전트가 이 도구를 고르는 글이라 비울 수 없다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import { useAsk } from '../../../components/AskBox.jsx'
import Modal, { ModalActions, ModalHeader } from '../../../components/Modal.jsx'
import StudioError from '../../../components/studio/StudioError.jsx'
import { studioError } from '../../../lib/studioError.js'
import { useDirtyGuard } from '../../../lib/useDirtyGuard.js'
import LocalModelSelect from './LocalModelSelect.jsx'
import { TOOL_LIMITS, canBeTool, nameOfRef, toolBody, toolDefinition, toolId, toolProblem, wordsOf } from './localModels.js'

const FIELD = 'block text-xs font-medium text-mut mb-1'

/** `models` - 고를 수 있는 모델 · `tool` - 고칠 도구(없으면 새 도구) · `model` - 새 도구의 모델 · `taken` - 이미 있는 도구의 id · `onSaved(이름)` */
export default function LocalToolDialog({ models, tool = null, model = null, taken = [], onClose, onSaved }) {
  const [ref, setRef] = useState(tool?.model || model?.ref || '')
  const [typed, setTyped] = useState({})
  const [input, setInput] = useState('')
  const [answer, setAnswer] = useState(null)           // Try it 의 결과 - null | { running } | { text } | { error }
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(null)
  const { askConfirm, askEl } = useAsk()
  const asking = useRef(null)
  useEffect(() => () => asking.current?.abort(), [])
  const choices = models.filter(canBeTool)
  const picked = choices.find((entry) => entry.ref === ref) || null
  const start = tool ? { name: tool.name, description: tool.description, instructions: tool.expression } : wordsOf(picked, TOOL_LIMITS)
  const draft = { model: ref, ...start, ...typed }
  const problem = toolProblem(draft)
  const dirty = Object.keys(typed).some((key) => typed[key] !== start[key]) || Boolean(tool && ref !== tool.model)
  useDirtyGuard({ label: 'Agent Hub · Tool', dirty })

  const type = (key) => (event) => setTyped((cur) => ({ ...cur, [key]: event.target.value }))
  const close = async () => {
    if (busy || (dirty && !(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true })))) return
    onClose()
  }
  const run = async () => {
    const ask = new AbortController()
    asking.current = ask
    setAnswer({ running: true })
    const next = await api.studioTools.try({ ...toolDefinition(draft), arguments: { input } }, ask.signal)
      .then(({ output }) => ({ text: output || 'Empty answer' }), (e) => ({ error: studioError(e, { doing: 'run the tool' }) }))
    if (!ask.signal.aborted) setAnswer(next)
  }
  const stop = () => { asking.current.abort(); setAnswer(null) }
  const save = async () => {
    setBusy(true)
    setFailed(null)
    try {
      if (tool) await api.studioTools.update(tool.id, { ...toolBody(draft), baseVersion: tool.version })
      else await api.studioTools.create({ id: toolId(draft.name, picked, taken), ...toolBody(draft) })
      onSaved(draft.name.trim())
    } catch (e) {
      setFailed(studioError(e, { doing: 'save the tool' }))
      setBusy(false)
    }
  }

  return (
    <Modal portal onClose={close} label={tool ? 'Edit tool' : 'New tool'} size="md" padded boxTestId="local-tool-form">
      <ModalHeader title={tool ? 'Edit tool' : 'New tool'} onClose={close} />
      <div className="space-y-3">
        <label className="block">
          <span className={FIELD}>Model</span>
          <LocalModelSelect models={choices} value={ref} missing={nameOfRef(ref, models)} disabled={busy} onChange={setRef} data-testid="local-tool-model" />
        </label>
        <label className="block">
          <span className={FIELD}>Name</span>
          <input className="input w-full" value={draft.name} maxLength={TOOL_LIMITS.name} autoFocus onChange={type('name')} data-testid="local-tool-name" />
        </label>
        <label className="block">
          <span className={FIELD}>What it does</span>
          <input className="input w-full" value={draft.description} maxLength={TOOL_LIMITS.description} onChange={type('description')} data-testid="local-tool-description" />
        </label>
        <label className="block">
          <span className={FIELD}>Instructions (optional)</span>
          <textarea className="input w-full resize-y leading-relaxed" rows={4} value={draft.instructions} maxLength={TOOL_LIMITS.instructions} onChange={type('instructions')}
            data-testid="local-tool-instructions" />
        </label>
        <div>
          <label className="block">
            <span className={FIELD}>Try it</span>
            <textarea className="input w-full resize-y leading-relaxed" rows={2} value={input} onChange={(event) => setInput(event.target.value)} data-testid="local-tool-input" />
          </label>
          <div className="mt-1.5 flex items-center justify-end gap-2">
            {answer?.running && <ActivityIndicator label="Running" live className="text-sm text-dim" />}
            {answer?.running
              ? <button type="button" className="btn-danger btn-sm" onClick={stop} data-testid="local-tool-stop">Stop</button>
              : <button type="button" className="btn-secondary btn-sm" onClick={run} disabled={!ref || !input.trim()} data-testid="local-tool-run">Run</button>}
          </div>
          {answer?.text && <p className="mt-1.5 max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-sm text-ink" role="status" data-testid="local-tool-answer">{answer.text}</p>}
          <StudioError error={answer?.error} className="mt-1.5" testId="local-tool-run-error" />
        </div>
        <StudioError error={failed} testId="local-tool-error" />
      </div>
      <ModalActions>
        <button type="button" className="btn-secondary" onClick={close} disabled={busy}>Cancel</button>
        <button type="button" className="btn-primary btn-lg" onClick={save} disabled={Boolean(problem) || busy} title={problem || undefined} data-testid="local-tool-save">
          {busy ? 'Saving…' : tool ? 'Save' : 'Create'}
        </button>
      </ModalActions>
      {askEl}
    </Modal>
  )
}
