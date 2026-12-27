// Post-key-save next step inside a provider row in Providers / Settings › API keys.
// Checks the saved key on the backend, loads the provider's agent-capable models (or handles
// providers without a live model list), lets the user pick a model via the shared ModelCombobox,
// and hands off { provider, providerLabel, model } to Studio's single isolated entry point.
// Never sees, stores, or passes the key value itself.
// A key that also runs a coding agent in Chat (D880) offers that first through `onUseInChat`.
import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from 'react'
import { api } from '../../../api.js'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import ModelCombobox from '../../../components/ModelCombobox.jsx'
import { Button, Notice } from '../../../components/ui/index.js'
import {
  canSubmitModel,
  classifyCheckResult,
  fallbackNoListState,
  hasLiveModelEndpoint,
  isProviderNotRunnable,
  notRunnableState,
  providerIdForHandoff,
} from './keyNextStepModel.js'
import * as studioHandoff from './studioAgentHandoff.js'

const noopSubscribe = () => () => {}
const subscribeStudio = typeof studioHandoff.subscribeStudioAgentBuilder === 'function'
  ? studioHandoff.subscribeStudioAgentBuilder
  : noopSubscribe
const getStudioAvailable = () => studioHandoff.isStudioAgentBuilderAvailable()

export default function ApiKeyNextStep({
  row,
  registryModels = [],
  justSaved = true,
  oldCopyWarning = null,
  onUseInChat = null,
  onReplace,
  onClose,
}) {
  const [check, setCheck] = useState({
    status: 'checking',
    keyVerified: false,
    models: [],
    defaultModel: '',
    allowCustomModel: false,
    title: 'Key saved',
    detail: null,
  })
  const [model, setModel] = useState('')
  const [handingOff, setHandingOff] = useState(false)
  const [handoffNotice, setHandoffNotice] = useState(null)
  const seqRef = useRef(0)
  const mountedRef = useRef(true)
  const modelsRef = useRef(registryModels)
  modelsRef.current = registryModels
  const modelInputId = useId()
  const studioAvailable = useSyncExternalStore(
    subscribeStudio,
    getStudioAvailable,
    getStudioAvailable,
  )

  useEffect(() => {
    mountedRef.current = true
    return () => { mountedRef.current = false }
  }, [])

  const runCheck = useCallback(async () => {
    const seq = ++seqRef.current
    setHandoffNotice(null)
    const knownModels = modelsRef.current

    if (isProviderNotRunnable(row, knownModels)) {
      const next = notRunnableState(row, { justSaved })
      setCheck(next)
      setModel('')
      return
    }
    if (!hasLiveModelEndpoint(row)) {
      const next = fallbackNoListState(row, knownModels, { justSaved })
      setCheck(next)
      setModel(next.defaultModel)
      return
    }

    setCheck({
      status: 'checking',
      keyVerified: false,
      models: [],
      defaultModel: '',
      allowCustomModel: false,
      title: justSaved ? 'Key saved' : 'Checking key',
      detail: null,
    })
    try {
      const res = await api.providerModels(row.provider, { role: 'agent', verify_key: true })
      if (!mountedRef.current || seqRef.current !== seq) return
      const next = classifyCheckResult(row, res, modelsRef.current, { justSaved })
      setCheck(next)
      setModel(next.defaultModel)
    } catch (err) {
      if (!mountedRef.current || seqRef.current !== seq) return
      const next = classifyCheckResult(row, err, modelsRef.current, { justSaved })
      setCheck(next)
      setModel(next.defaultModel)
    }
  }, [row, justSaved])

  useEffect(() => {
    runCheck()
    return () => { seqRef.current += 1 }
  }, [runCheck])

  const submitReady = studioAvailable && canSubmitModel(check, model)
  const useInChat = onUseInChat && (
    <Button variant="primary" size="sm" disabled={handingOff} onClick={onUseInChat} data-testid="key-use-in-chat">Use in Chat</Button>
  )

  const handleMakeAgent = async () => {
    if (!submitReady || handingOff) return
    setHandingOff(true)
    setHandoffNotice(null)
    try {
      const outcome = await studioHandoff.handOffToStudioAgentBuilder({
        provider: providerIdForHandoff(row),
        providerLabel: row.label,
        model: model.trim(),
      }, { justSaved })
      if (!mountedRef.current) return
      if (outcome.ok) {
        onClose?.()
        return
      }
      setHandoffNotice({ title: outcome.title, detail: outcome.detail })
    } finally {
      if (mountedRef.current) setHandingOff(false)
    }
  }

  const renderModelAndActions = (allowCustom) => (
    <>
      <div className="space-y-1">
        <label htmlFor={modelInputId} className="block text-xs font-medium text-mut">Model</label>
        <ModelCombobox
          inputId={modelInputId}
          value={model}
          options={check.models}
          allowCustom={allowCustom}
          showToggle={false}
          mono={false}
          disabled={handingOff}
          placeholder={check.models.length > 0 ? 'Choose a model' : 'Enter a model name'}
          testId="key-model-input"
          onChange={(next) => { setModel(next); setHandoffNotice(null) }}
        />
      </div>
      {studioAvailable ? (
        <>
          <div className="flex items-center gap-2 flex-wrap">
            {useInChat}
            <Button
              variant={useInChat ? 'secondary' : 'primary'}
              size="sm"
              busy={handingOff}
              disabled={!submitReady}
              onClick={handleMakeAgent}
              data-testid="key-make-agent"
            >
              Make agent
            </Button>
            <Button variant="ghost" size="sm" disabled={handingOff} onClick={onClose} data-testid="key-done">Done</Button>
          </div>
          {handoffNotice && (
            <Notice tone="warn" surface="plain" title={handoffNotice.title} testId="key-handoff-notice">
              {handoffNotice.detail}
            </Notice>
          )}
        </>
      ) : (
        <>
          <Notice tone="warn" surface="plain" title="Agent setup isn't available yet" testId="key-handoff-notice">
            {justSaved
              ? 'Your key is saved. Studio agent setup will open here once it is ready.'
              : 'Studio agent setup will open here once it is ready.'}
          </Notice>
          <div className="flex items-center gap-2">
            {useInChat}
            <Button variant="secondary" size="sm" onClick={onClose} data-testid="key-done">Done</Button>
          </div>
        </>
      )}
    </>
  )

  return (
    <div
      className="inline-panel"
      data-testid="connect-api-key-next"
      data-status={check.status}
      data-key-verified={check.keyVerified ? 'true' : 'false'}
    >
      {check.status === 'checking' && (
        <>
          {justSaved && <Notice tone="ok" surface="plain" title="Key saved" testId="key-saved-status" />}
          <ActivityIndicator label="Checking key and loading models…" className="text-xs text-dim" />
          {oldCopyWarning && <Notice tone="warn" surface="plain" title={oldCopyWarning} testId="key-error" />}
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" onClick={onClose} data-testid="key-done">Done</Button>
          </div>
        </>
      )}

      {check.status === 'ready' && (
        <>
          <Notice tone="ok" surface="plain" title={check.title} testId="key-saved-status">
            {studioAvailable ? check.detail : `Models loaded from ${row.label || 'this provider'}.`}
          </Notice>
          {oldCopyWarning && <Notice tone="warn" surface="plain" title={oldCopyWarning} testId="key-error" />}
          {renderModelAndActions(false)}
        </>
      )}

      {check.status === 'no-list' && (
        <>
          <Notice tone="warn" surface="plain" title={check.title} testId="key-check-status">
            {studioAvailable ? check.detail : `${row.label || 'This provider'} doesn't provide a model list here.`}
          </Notice>
          {oldCopyWarning && <Notice tone="warn" surface="plain" title={oldCopyWarning} testId="key-error" />}
          {renderModelAndActions(true)}
        </>
      )}

      {check.status === 'invalid-key' && (
        <>
          <Notice tone="err" surface="plain" title={check.title} testId="key-check-status">
            {check.detail}
          </Notice>
          {oldCopyWarning && <Notice tone="warn" surface="plain" title={oldCopyWarning} testId="key-error" />}
          <div className="flex items-center gap-2 flex-wrap">
            <Button variant="primary" size="sm" onClick={onReplace} data-testid="key-replace-again">Replace key</Button>
            <Button variant="ghost" size="sm" onClick={onClose} data-testid="key-done">Done</Button>
          </div>
        </>
      )}

      {check.status === 'no-models' && (
        <>
          <Notice tone="warn" surface="plain" title={check.title} testId="key-check-status">
            {check.detail}
          </Notice>
          {oldCopyWarning && <Notice tone="warn" surface="plain" title={oldCopyWarning} testId="key-error" />}
          <div className="flex items-center gap-2 flex-wrap">
            <Button variant="secondary" size="sm" onClick={runCheck} data-testid="key-check-retry">Retry</Button>
            <Button variant="ghost" size="sm" onClick={onClose} data-testid="key-done">Done</Button>
          </div>
        </>
      )}

      {check.status === 'network-error' && (
        <>
          <Notice tone="err" surface="plain" title={check.title} testId="key-check-status">
            {check.detail}
          </Notice>
          {oldCopyWarning && <Notice tone="warn" surface="plain" title={oldCopyWarning} testId="key-error" />}
          <div className="flex items-center gap-2 flex-wrap">
            <Button variant="secondary" size="sm" onClick={runCheck} data-testid="key-check-retry">Retry</Button>
            <Button variant="ghost" size="sm" onClick={onClose} data-testid="key-done">Done</Button>
          </div>
        </>
      )}

      {check.status === 'not-runnable' && (
        <>
          <Notice tone="warn" surface="plain" title={check.title} testId="key-check-status">
            {check.detail}
          </Notice>
          {oldCopyWarning && <Notice tone="warn" surface="plain" title={oldCopyWarning} testId="key-error" />}
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" onClick={onClose} data-testid="key-done">Done</Button>
          </div>
        </>
      )}
    </div>
  )
}
