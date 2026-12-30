// Agent-assisted creation gate for cumbersome Studio setup flows
// (Routines, Agents, Agent Teams, Skills, Evals, Projects).
// Primary path prefills a fresh Chat draft and focuses the composer WITHOUT auto-sending,
// so the user can pick any model and effort level before pressing Enter.
// The button beside it opens the existing manual setup form. The window asks one question and says nothing else.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import {
  ASSISTED_CREATE_SPEC,
  isAssistedCreateAvailable,
  openAssistedCreateInChat,
  subscribeAssistedCreate,
} from '../features/chat/assistedCreateHandoff.js'
import { IconChat } from './icons.jsx'
import { Modal, ModalActions, ModalHeader, Notice } from './ui/index.js'

export function useAssistedCreateAvailable() {
  return useSyncExternalStore(subscribeAssistedCreate, isAssistedCreateAvailable, isAssistedCreateAvailable)
}

export default function CreateWithAgentDialog({
  kind,
  context = null,
  onClose,
  onManual,
  manualLimit = null,
  manualLabel = null,
  secondaryAction = null,
  portal = false,
}) {
  const spec = ASSISTED_CREATE_SPEC[kind]
  const [idea, setIdea] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)
  const inputRef = useRef(null)

  useEffect(() => {
    inputRef.current?.focus({ preventScroll: true })
  }, [])

  if (!spec) return null

  const setUpManually = () => {
    if (manualLimit && idea.length > manualLimit) {
      setProblem({ title: `Use ${manualLimit.toLocaleString('en-US')} characters or fewer` })
      inputRef.current?.focus()
      return
    }
    onClose()
    onManual(idea)
  }

  const continueInChat = async () => {
    if (busy) return
    setBusy(true)
    setProblem(null)
    try {
      const result = await openAssistedCreateInChat(kind, idea, context || {})
      if (result.ok) {
        onClose()
      } else {
        setProblem(result)
      }
    } finally {
      setBusy(false)
    }
  }

  const onKeyDown = (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && !busy) {
      e.preventDefault()
      void continueInChat()
    }
  }

  const pickExample = (example) => {
    setIdea(example)
    setProblem(null)
    inputRef.current?.focus({ preventScroll: true })
  }

  return (
    <Modal
      onClose={busy ? () => {} : onClose}
      closeOnBackdrop={!busy}
      label={spec.title}
      size="md"
      padded
      portal={portal}
      boxTestId="assisted-create-dialog"
    >
      <ModalHeader title={spec.title} onClose={onClose} closeDisabled={busy} />

      <div data-assisted-kind={kind}>
        <label htmlFor="assisted-create-idea" className="mb-2 block text-sm text-ink">{spec.ask}</label>
        <textarea
          ref={inputRef}
          id="assisted-create-idea"
          data-testid="assisted-create-idea"
          rows={3}
          value={idea}
          disabled={busy}
          onChange={(e) => { setIdea(e.target.value); if (problem) setProblem(null) }}
          onKeyDown={onKeyDown}
          className="inp w-full resize-none leading-relaxed"
          style={{ height: 'auto', minHeight: '4.75rem', paddingTop: '0.5rem', paddingBottom: '0.5rem' }}
        />

        <div id="assisted-create-examples" className="mt-3 text-xs text-mut">Examples</div>
        <div role="group" aria-labelledby="assisted-create-examples" className="-ml-2 mt-0.5 flex flex-col items-start" data-testid="assisted-create-examples">
          {spec.examples.map((example) => (
            <button key={example} type="button" disabled={busy} onClick={() => pickExample(example)} className="chip-button whitespace-normal text-left">
              {example}
            </button>
          ))}
        </div>

        {problem && (
          <Notice tone="err" surface="card" title={problem.title} detail={problem.detail} testId="assisted-create-error" className="mt-3" />
        )}

        <ModalActions>
          {secondaryAction && (
            <button type="button" disabled={busy} onClick={() => { onClose(); secondaryAction.onClick() }}
              data-testid={secondaryAction.testId || 'assisted-create-secondary'} className="btn-secondary mr-auto">
              {secondaryAction.label}
            </button>
          )}
          <button type="button" disabled={busy} onClick={setUpManually} data-testid="assisted-create-manual" className="btn-secondary">
            {manualLabel || spec.manualLabel}
          </button>
          <button type="button" disabled={busy} aria-busy={busy || undefined} onClick={continueInChat} data-testid="assisted-create-chat" className="btn-primary btn-lg">
            <IconChat size={14} /> Continue in Chat
          </button>
        </ModalActions>
      </div>
    </Modal>
  )
}
