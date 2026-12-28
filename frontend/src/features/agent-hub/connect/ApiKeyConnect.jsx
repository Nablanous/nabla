// API 키 줄 안의 칸(D699 - 명세 3.3, 옛 API 키 창) - 붙여 넣기 → OS 키링에 저장. 값은 이 칸에만 잠깐 있고 보내고 나면 지운다 - 화면 · 브라우저 저장소 · 로그 어디에도
// 남지 않는다. 서버는 값을 돌려주지 않는다(`PUT /api/settings/api-keys` 의 `store: keyring` 갈래). Providers 와 Settings › API keys 가 같은 칸을 쓴다.
// 두 꼴이다(`mode`): edit(새 키 · 바꾸기) · remove(끊기 확인 - 줄 메뉴의 Remove key). 별칭 · 셸 · 옛 `.env` 줄(viaAlias · env · file)과 MCP 전용 토큰의 말은 그대로 칸 안에 선다.
// MCP 서버만 받는 토큰(`row.mcpOnly`)도 같은 칸으로 받는다 - 서버가 키링에 두고 Nabla 의 환경에는 올리지 않으며, 그 MCP 서버를 띄울 때만 그 프로세스에 넘긴다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../../api.js'
import { Button } from '../../../components/ui/index.js'
import { errorText } from '../../../lib/errorText.js'
import { useDirtyGuard } from '../../../lib/useDirtyGuard.js'
import { keyProblem, storageName } from './connectModel.js'

// 이 칸의 503(키링을 쓸 수 없다) · 409(키링이 바쁘다 · 셸의 키 · `.env` 의 옛 줄이 남았다)는 서버가 이 칸에 쓰려고 지은 고정 문장이라 그대로 보인다
const failure = (e, doing) => ((e?.status === 503 || e?.status === 409) && e.message ? e.message : errorText(e, { doing }).line)

/** `row` - apiKeyRows 의 줄 · `storage` - secure_storage · `mode` - edit | remove · `onChanged()` - 목록을 다시 읽는다 · `onClose()` - 칸을 접는다 */
export default function ApiKeyConnect({ row, storage, mode = 'edit', onClose, onChanged, onSaved = null, onDirtyChange = null }) {
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const input = useRef(null)
  const mountedRef = useRef(true)
  useEffect(() => {
    mountedRef.current = true
    return () => { mountedRef.current = false }
  }, [])
  useEffect(() => { if (mode === 'edit') input.current?.focus() }, [mode])
  const dirty = mode === 'edit' && !busy && value.trim().length > 0
  // 쓰던 키를 두고 떠나면 잃는다 - 떠남 보호(D492). 저장은 사람이 누를 때만이다
  useDirtyGuard({ label: `Providers · ${row.label} key`, dirty })
  useEffect(() => {
    onDirtyChange?.(dirty)
    return () => onDirtyChange?.(false)
  }, [dirty, onDirtyChange])

  const ready = storage?.available === true
  const problem = value ? keyProblem(value, row) : null
  const save = async () => {
    const bad = keyProblem(value, row)
    if (bad) { setErr(bad); return }
    setBusy(true); setErr(null)
    const saved = async () => {
      if (mountedRef.current) setValue('')
      await onChanged()
      if (!mountedRef.current) return
      const keptOpen = onSaved?.({ oldCopyWarning: null })
      if (keptOpen !== true) onClose()
    }
    try {
      await api.saveSecureKey(row.env, value.trim())
      await saved()
    } catch (e) {
      // 키링에는 들어갔고 `.env` 의 옛 줄만 남았다(`old_copy_left`) - 저장된 것으로 그리고 손으로 지울 일을 알린다
      if (e?.code === 'old_copy_left') {
        if (mountedRef.current) setValue('')
        await onChanged().catch(() => {})
        if (!mountedRef.current) return
        const warning = failure(e, 'save the key')
        if (onSaved?.({ oldCopyWarning: warning }) === true) return
        setErr(warning)
        return
      }
      if (mountedRef.current) setErr(failure(e, 'save the key'))
    } finally { if (mountedRef.current) setBusy(false) }
  }
  const remove = async () => {
    setBusy(true); setErr(null)
    try {
      await api.removeSecureKey(row.env)
      await onChanged()
      if (!mountedRef.current) return
      onClose()
    } catch (e) {
      if (e?.code === 'old_copy_left') await onChanged().catch(() => {})
      if (mountedRef.current) setErr(failure(e, 'remove the key'))
    } finally { if (mountedRef.current) setBusy(false) }
  }

  const outside = row.viaAlias ? 'This key is set outside Settings, in the .env file or your shell. Remove it there.'
    : row.source === 'env' ? 'This key is set in your shell environment. Remove it there.' : null
  if (mode === 'remove') {
    return (
      <div className="inline-panel" role="group" aria-label={`Remove the ${row.label} key`} data-testid="connect-api-key" data-mode="remove">
        {outside ? <div className="text-sm text-mut">{outside}</div> : (
          <>
            <div className="text-sm font-medium text-ink">Remove the {row.label} key?</div>
            <div className="text-xs text-dim">
              {row.mcpOnly ? 'MCP servers that use this token stop working until you add it again.' : 'Models that use this key stop working until you add a key again.'}
            </div>
          </>
        )}
        <div className="flex items-center gap-2">
          {!outside && (
            <Button variant="danger" size="sm" busy={busy} onClick={remove}
              data-testid="key-disconnect-confirm">Remove key</Button>
          )}
          <Button variant="ghost" size="sm" disabled={busy} onClick={onClose} data-testid="key-cancel">{outside ? 'Close' : 'Keep it'}</Button>
        </div>
        {err && <div role="alert" className="text-sm text-err" data-testid="key-error">{err}</div>}
      </div>
    )
  }
  return (
    <div className="inline-panel" data-testid="connect-api-key" data-mode="edit">
      <input ref={input} type="password" autoComplete="off" spellCheck={false} value={value} disabled={busy || !ready}
        onChange={(e) => { setValue(e.target.value); setErr(null) }}
        onKeyDown={(e) => { if (e.key === 'Enter' && value.trim()) save(); if (e.key === 'Escape' && !value) onClose() }}
        placeholder={ready ? `Paste your ${row.label} ${row.mcpOnly ? 'token' : 'API key'}` : 'Secure storage is not available'}
        aria-label={row.mcpOnly ? `${row.label} token` : `${row.label} API key`}
        className="input w-full font-mono" data-testid="key-input" />
      <div className="flex items-center gap-2 flex-wrap">
        <Button variant="primary" size="sm" busy={busy} disabled={!ready || !value.trim() || Boolean(problem)}
          onClick={save} data-testid="key-save">Save</Button>
        <Button variant="ghost" size="sm" disabled={busy} onClick={onClose} data-testid="key-cancel">Cancel</Button>
        {row.docsUrl && <a href={row.docsUrl} target="_blank" rel="noreferrer" className="link-btn text-xs" data-testid="key-console">Get a key ↗</a>}
      </div>
      <div className="text-xs text-dim">
        {ready ? `Kept in ${storageName(storage.backend)}. Nabla never shows it again.` : storage?.reason || 'Secure storage is not available'}
      </div>
      {row.source === 'file' && ready && <div className="text-xs text-dim">Saving here also removes the plain-text copy from the .env file.</div>}
      {outside && <div className="text-xs text-dim">{outside}</div>}
      {row.shadowed && <div className="text-xs text-warn">Your shell sets this key too, and its value is the one in use.</div>}
      {row.mcpOnly && (
        <div className="text-xs text-dim space-y-0.5" data-testid="key-mcp-note">
          <p>Only the MCP server gets this token, when Claude Code or an API model starts it.</p>
          <p>Grok Build, Hermes, Kimi and OpenCode can&apos;t use it yet.</p>
        </div>
      )}
      {(err || problem) && <div role="alert" className="text-sm text-err" data-testid="key-error">{err || problem}</div>}
    </div>
  )
}
