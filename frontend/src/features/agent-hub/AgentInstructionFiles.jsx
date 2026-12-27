// 에이전트의 CLI 가 스스로 읽는 지시 파일(D692, backend/harness_instructions.py) — 상세의 Advanced 맨 위 줄들이다(D724). 읽기 전용이다: 여러 파일이 주인의 배포가
// 덮어쓰는 사본이라 Nabla 는 쓰지 않는다. 이 CLI 가 지금 읽는 파일마다 줄 하나(이름 · `~` 경로 · 크기 · 접히는 고정폭 글 - 길면 접힌 채 연다)뿐이다.
// 없는 후보 · 다른 파일에 밀린 파일 · 읽지 않는 파일 · 같이 읽는 에이전트 · 상속한 계정 · 격리 실행 · CLI 의 내장 프롬프트 안내는 그리지 않는다(D699 의 글 줄이기) -
// 언제 싣는가(`when`)는 이름의 툴팁이다. 읽는 파일이 하나도 없으면 아무것도 그리지 않는다(빈 상자 · `Not present` 목록을 세우지 않는다).
// 줄들은 묶음 카드(`.settings-group`)의 직속 자식이라 나눔선으로 갈린다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import IconButton from '../../components/IconButton.jsx'
import { IconCheck, IconCopy } from '../../components/icons.jsx'
import { PrivateInline } from '../../components/PrivateText.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { outerLabel } from '../../lib/privateText.js'
import { studioError } from '../../lib/studioError.js'

// 이보다 길면 접힌 채 연다 - 23 KB 짜리 CLAUDE.md 가 구역을 덮지 않게
const LONG_LINES = 12
const LONG_CHARS = 1200

export function fileSize(bytes) {
  if (bytes < 1024) return `${bytes} B`
  const kb = bytes / 1024
  if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`
  return `${(kb / 1024).toFixed(1)} MB`
}

/** 이 CLI 가 지금 읽는 파일 - 있고, 다른 파일에 밀리지 않았고, 읽지 않는 까닭이 없다 */
const readFiles = (files) => (Array.isArray(files) ? files : []).filter((f) => f && f.exists === true && !f.skippedFor && !f.ignored)

const isLong = (text) => text.length > LONG_CHARS || text.split('\n').length > LONG_LINES

function FileRow({ file }) {
  const text = file.text?.trim() ? file.text : ''
  const [open, setOpen] = useState(() => !isLong(text))
  const [copied, setCopied] = useState(false)
  const copyPath = () => {
    if (!navigator.clipboard?.writeText) return
    navigator.clipboard.writeText(file.path).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1400) }, () => {})
  }
  // 경로에는 계정 폴더의 메일이 들 수 있다 - 이름표(aria-label · 툴팁)는 메일을 걷은 글이다(D703)
  const name = outerLabel(file.path, file.label)
  return (
    <div className="px-4 py-3" data-testid="agent-instruction-file">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="settings-row-title" title={file.when ? outerLabel(file.when) || undefined : undefined}>{file.label}</div>
          <div className="flex items-center gap-1 min-w-0">
            <span className="font-mono text-xs text-dim break-all" data-testid="agent-instruction-path"><PrivateInline text={file.path} /></span>
            <IconButton label={copied ? 'Copied path' : `Copy path ${name}`.trim()} icon={copied ? IconCheck : IconCopy} onClick={copyPath} />
          </div>
        </div>
        {file.bytes != null && <span className="text-xs text-dim tabular-nums shrink-0 pt-0.5" data-testid="agent-instruction-size">{fileSize(file.bytes)}</span>}
        {text && (
          <button type="button" className="btn-secondary btn-sm shrink-0" aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} ${name}`.trim()}
            onClick={() => setOpen((v) => !v)} data-testid="agent-instruction-toggle">{open ? 'Hide' : 'Show'}</button>
        )}
      </div>
      {file.error && <StudioError error={studioError(file.error, { doing: 'read this file' })} className="mt-1" />}
      {!file.error && !text && <div className="settings-row-desc mt-1">Empty file</div>}
      {open && text && (
        // 스크롤되는 글이라 키보드로 닿아야 한다 - 초점을 받고 이름이 있는 구역이다
        <pre tabIndex={0} role="region" aria-label={`Text of ${name}`.trim()}
          className="mt-2 max-h-[28rem] overflow-auto rounded-md border border-line bg-field p-3 font-mono text-xs leading-relaxed text-ink whitespace-pre-wrap break-words"
          data-testid="agent-instruction-text">{text}</pre>
      )}
      {file.truncated && <div className="settings-row-desc mt-1" data-testid="agent-instruction-truncated">Showing the first 256 KB.</div>}
    </div>
  )
}

export default function AgentInstructionFiles({ agentId }) {
  const [state, setState] = useState({ phase: 'loading', data: null, error: null })
  const [reads, setReads] = useState(0)
  useEffect(() => {
    let stale = false
    const done = (next) => { if (!stale) setState(next) }
    setState({ phase: 'loading', data: null, error: null })
    api.agentInstructions(agentId)
      .then((data) => done({ phase: 'loaded', data, error: null }))
      .catch((err) => done({ phase: 'failed', data: null, error: studioError(err, { doing: 'read the instruction files' }) }))
    return () => { stale = true }
  }, [agentId, reads])

  if (state.phase === 'loading') {
    return <div className="px-4 py-3" data-testid="agent-instructions-loading"><ActivityIndicator label="Loading" className="text-xs text-dim" /></div>
  }
  if (state.phase === 'failed') {
    return <StudioError error={state.error} onRetry={() => setReads((n) => n + 1)} className="px-4 py-3" testId="agent-instructions-error" />
  }
  const files = readFiles(state.data?.files)
  if (!files.length) return null
  return files.map((file) => <FileRow key={file.path} file={file} />)
}
