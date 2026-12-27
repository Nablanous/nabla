// 지식 그래프의 점 안 - 점을 누르면 그래프 자리에 이 화면이 선다. 기억이면 온전한 글(부르는 쪽이 목록과 같은 카드로 그린다)과 이어진 기억 · 개념이,
// 개념이면 그것을 나누는 기억들이 줄로 서고, 줄을 누르면 그 기억 안으로 간다. 이름과 돌아가는 단추는 창의 머리(tabs/Memory.jsx)에 있고 Esc 도 보던 그래프로 되돌린다.
// 링크를 잇고 끊는 것은 `Edit links` 가 편다 - 읽고 걷는 화면에는 단추가 없다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { useEscape } from '../../lib/useEscape.js'
import LinkForm from './LinkForm.jsx'
import { linksOf, snippet, wayLabel } from './graphModel.js'

// 그저 비슷해서 이어진 것(`related`)은 관계를 적지 않는다 - 줄마다 같은 말이 선다
const tie = (row) => (row.link.edge_type === 'concept' || row.link.relation === 'related' ? '' : wayLabel(row))
const line = (row) => snippet(row.other.body || row.other.label, 180)

export default function GraphPage({ graph, node, onOpen, onBack, onChanged, renderMemory }) {
  const [editing, setEditing] = useState(false)
  const [removing, setRemoving] = useState(null)
  const [problem, setProblem] = useState('')
  const page = useRef(null)
  useEscape(onBack)
  // 다른 점으로 옮겨 갈 때마다 맨 위에서 시작한다 - 누른 줄은 사라졌으니 포커스도 여기로 온다
  useEffect(() => {
    setEditing(false)
    setProblem('')
    page.current?.focus({ preventScroll: true })
    page.current?.scrollIntoView({ block: 'start' })
  }, [node.id])

  const unlink = async (row) => {
    setRemoving(row.link.id)
    setProblem('')
    try {
      await api.unlinkMemories(row.link.id)
      onChanged()
    } catch (e) {
      setProblem(errorText(e, { doing: 'remove the link' }).line)
    } finally {
      setRemoving(null)
    }
  }

  // 점이나 줄을 두 번 누른 사람의 둘째 누름은 새로 선 화면의 것이 아니다
  const once = (e) => {
    if (e.detail < 2) return
    e.preventDefault()
    e.stopPropagation()
  }

  const topic = node.node_type === 'concept'
  const rows = linksOf(graph, node.id).filter((row) => row.other)
  const memories = rows.filter((row) => row.other.node_type !== 'concept')
  const topics = rows.filter((row) => row.other.node_type === 'concept')
  const list = memories.length > 0 && (
    <div className="settings-group" data-testid="memory-kg-neighbors">
      {memories.map((row) => (editing ? (
        <div key={row.link.id} className="settings-row">
          <span className="settings-row-title min-w-0 flex-1 truncate">{line(row)}</span>
          <button type="button" className="link-btn-quiet shrink-0 text-xs" disabled={removing === row.link.id} onClick={() => unlink(row)} data-testid="memory-kg-unlink">
            {removing === row.link.id ? 'Removing…' : 'Unlink'}
          </button>
        </div>
      ) : (
        <button key={row.link.id} type="button" className="settings-row settings-summary" onClick={() => onOpen(row.other)} data-testid="memory-kg-neighbor" data-node-id={row.otherId}>
          <span className="settings-row-title min-w-0 flex-1 truncate">{line(row)}</span>
          {tie(row) && <span className="shrink-0 text-xs text-dim">{tie(row)}</span>}
        </button>
      )))}
    </div>
  )

  return (
    <div ref={page} tabIndex={-1} role="group" aria-label={topic ? `Memories about ${node.label}` : 'Memory'} className="enter-fade space-y-4 outline-none!" onClickCapture={once} data-testid="memory-kg-page" data-node-id={node.id}>
      {topic ? list : (
        <>
          <div className="settings-group">{renderMemory(node)}</div>
          <section className="space-y-2" aria-label="Linked memories">
            <div className="flex items-center gap-2">
              <h3 className="flex-1 text-sm font-medium text-ink">Linked memories</h3>
              <button type="button" className="btn-ghost btn-sm" aria-expanded={editing} onClick={() => setEditing((v) => !v)} data-testid="memory-kg-edit-links">
                {editing ? 'Done' : 'Edit links'}
              </button>
            </div>
            {list || <p className="text-sm text-dim" data-testid="memory-kg-no-links">No links yet</p>}
            {problem && <p role="alert" className="text-xs text-err">{problem}</p>}
            {editing && <LinkForm sourceId={node.id} onLinked={onChanged} />}
          </section>
          {topics.length > 0 && (
            <div className="flex flex-wrap items-center gap-1" data-testid="memory-kg-topics">
              {topics.map((row) => (
                <button key={row.link.id} type="button" className="chip-button" onClick={() => onOpen(row.other)}>#{row.other.label}</button>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  )
}
