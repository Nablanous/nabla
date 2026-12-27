// Studio › Tools(D769) - 이 PC 의 Studio 도구를 한곳에서 보고, 만들고, 고치고, 에이전트에 붙인다. 대화의 만들기 카드가 지은 도구도 여기 선다.
import { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { DetailPending } from '../../components/DetailFrame.jsx'
import Toast from '../../components/Toast.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { useSplitBack } from '../../components/layout/SplitView.jsx'
import { IconPlus } from '../../components/icons.jsx'
import { Button, useAsk } from '../../components/ui/index.js'
import { refreshRegistry, refreshStudioTools, useLiveMcpServers, useLiveStudioTools } from '../../lib/liveData.js'
import { studioError } from '../../lib/studioError.js'
import LibraryView, { useLibraryPick } from './LibraryView.jsx'
import ToolEditor from './ToolEditor.jsx'
import ToolPage from './ToolPage.jsx'
import { STARTERS } from './library.js'

const rowOf = (tool) => ({ id: tool.id, name: tool.name, meta: tool.description, text: `${tool.id} ${tool.name} ${tool.description}`.toLowerCase() })

/** 빈 도서관 - 시작 템플릿 여섯과 빈 툴 */
function Start({ onPick }) {
  return (
    <div className="starters" data-testid="studio-tools-empty">
      <ToolIcon name="tool" size={28} className="text-dim" />
      <h2 className="text-lg font-medium text-ink">No tools yet</h2>
      <div className="starter-grid">
        {STARTERS.map((starter) => (
          <button key={starter.id} type="button" className="starter" onClick={() => onPick(starter)} data-testid={`tool-starter-${starter.id}`}>
            <span className="text-sm font-medium text-ink">{starter.name}</span>
            <span className="text-xs text-mut">{starter.description}</span>
          </button>
        ))}
      </div>
      <Button size="lg" icon={IconPlus} onClick={() => onPick(null)} data-testid="studio-tools-new">New tool</Button>
    </div>
  )
}

/** 고른 도구의 상세 - 목록에는 없는 글(템플릿 · 서버)을 마저 읽는다. 목록의 판이 바뀌면 다시 읽는다 */
function useTool(row) {
  const [read, setRead] = useState(null)          // { id, tool } | { id, error }
  const [again, setAgain] = useState(0)
  useEffect(() => {
    if (!row) return undefined
    let stale = false
    api.studioTools.get(row.id).then((tool) => { if (!stale) setRead({ id: row.id, tool }) }, (err) => { if (!stale) setRead({ id: row.id, error: studioError(err, { doing: 'open the tool' }) }) })
    return () => { stale = true }
  }, [row?.id, row?.version, row?.attachedAgentIds?.join('|'), again])  // eslint-disable-line react-hooks/exhaustive-deps
  return [read && read.id === row?.id ? read : null, () => { setRead(null); setAgain((n) => n + 1) }]
}

export default function ToolsView({ active, mcpOn, roster, request, onRequestConsumed, confirmLeave, onOpenAgent, onOpenAgents, onOpenServer }) {
  const library = useLiveStudioTools(active)
  const servers = useLiveMcpServers(active && mcpOn)
  const [mode, setMode] = useState({ kind: 'view' })          // view · edit(+ 고치기 시작한 때의 tool) · new(+ starter)
  const [toast, setToast] = useState(null)
  const { askConfirm, askEl } = useAsk()
  const leave = async () => { if (!(await confirmLeave())) return false; setMode({ kind: 'view' }); return true }
  const { current, choose, pick, pane, setPane } = useLibraryPick({ storeKey: 'nabla.studio.tool', rows: library.rows, request, onRequestConsumed, leave })
  const [read, retry] = useTool(current)
  const back = useSplitBack(setPane)
  const startNew = async (starter = null) => {
    if (!(await confirmLeave())) return
    setMode({ kind: 'new', starter }); setPane('detail')
  }
  const cancel = async () => { if (await leave()) setPane(mode.kind === 'new' ? 'list' : 'detail') }
  const saved = (tool) => { setMode({ kind: 'view' }); pick(tool.id); setToast(`Saved ${tool.name}`) }
  const equip = async (agent, attached) => {
    await api.equipAgent('tool', current.id, agent.id, attached)
    await Promise.allSettled([refreshStudioTools(true), refreshRegistry(true)])
  }
  const remove = async (tool) => {
    const users = tool.attachedAgentIds.length
    const ok = await askConfirm(`Delete ${tool.name}?`, {
      hint: users ? `${users === 1 ? 'One agent loses' : `${users} agents lose`} this tool.` : 'This cannot be undone.', confirmLabel: 'Delete', danger: true })
    if (!ok) return
    try {
      for (const id of tool.attachedAgentIds) await api.equipAgent('tool', tool.id, id, false)
      const fresh = users ? await api.studioTools.get(tool.id) : tool
      await api.studioTools.delete(tool.id, fresh.version)
      setPane('list'); setToast(`Deleted ${tool.name}`)
    } catch (err) { setToast({ text: studioError(err, { doing: 'delete the tool' }).line, tone: 'err' }) }
    await Promise.allSettled([refreshStudioTools(true), refreshRegistry(true)])
  }

  const editing = mode.kind === 'edit' && mode.tool.id === current?.id
  const editor = (mode.kind === 'new' || editing) && (
    <ToolEditor key={editing ? `edit:${mode.tool.id}` : `new:${mode.starter?.id || ''}`} tool={editing ? mode.tool : null} starter={mode.starter}
      taken={(library.rows || []).map((tool) => tool.id)} servers={mcpOn ? servers.rows : null} onSaved={saved} onCancel={cancel} onBack={back && cancel} />
  )
  return (
    <>
      <LibraryView icon="tool" title="Tools" make="New tool" onNew={() => startNew()} rows={library.rows?.map(rowOf) ?? null} loadingLabel="Loading tools" testId="studio-tools"
        error={library.error && studioError(library.error, { doing: 'load the tools' })} onRetry={() => refreshStudioTools(true).catch(() => {})}
        current={mode.kind === 'new' ? null : current?.id} onChoose={(id) => (editing && id === current.id ? setPane('detail') : choose(id))} pane={pane} empty={editor || <Start onPick={startNew} />}>
        {editor || (read?.tool ? (
          <ToolPage tool={read.tool} roster={roster} servers={servers.rows || []} onEquip={equip} onEdit={() => setMode({ kind: 'edit', tool: read.tool })} onDelete={() => remove(read.tool)}
            onOpenAgent={onOpenAgent} onOpenAgents={onOpenAgents} onOpenServer={onOpenServer} onBack={back} />
        ) : <DetailPending label="Loading tool" error={read?.error} onRetry={retry} onBack={back} />)}
      </LibraryView>
      {askEl}
      {toast && <Toast message={toast} onClose={() => setToast(null)} />}
    </>
  )
}
