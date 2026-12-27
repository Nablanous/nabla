// 기억 그래프 보기(D716) - 한 기억에서 걸음(depth) 안의 이웃과 링크를 캔버스에 그리고, 고른 기억의 링크를 줄로 읽고 · 끊고 · 새로 잇는다.
// 이 파일은 xyflow 를 실으므로 MemoryGraphPanel.jsx 가 지연 청크로만 부른다(Settings › Memory 의 첫 그리기에 캔버스 꾸러미가 끼지 않는다).
// 읽기는 `GET /api/memory/graph`, 잇기는 `POST /api/memory/graph/links`(`{source, target, relation}` · `{source, auto: true}`), 끊기는 `DELETE …/links/{id}` 다.
// 캔버스는 보기만이다 - 노드를 끌어도 저장하지 않고, 손잡이로 잇지 않는다. 키보드로는 상세 칸의 링크 줄(Show · Unlink)과 잇기 칸이 같은 일을 한다.
// 열면 그림 · 링크 줄 · 찾기 칸만 보인다 - 몇 걸음 · 방향 · 관계 · 은퇴한 기억의 거름은 `Filter` 가 펼치고, 관계 고르기와 `Link` 는 이을 기억을 고른 뒤에 선다.
import '@xyflow/react/dist/style.css'
import { Background, Controls, Handle, Position, ReactFlow, useNodesState } from '@xyflow/react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import Banner from '../../components/Banner.jsx'
import IconButton from '../../components/IconButton.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import Switch from '../../components/Switch.jsx'
import { IconX } from '../../components/icons.jsx'
import { errorText } from '../../lib/errorText.js'
import { memoryPlace, memoryStatusLabel } from '../../lib/memoryCopy.js'
import LinkForm from './LinkForm.jsx'
import { NODE_H, NODE_W, RELATIONS, linksOf, originLabel, relationLabel, snippet, toFlow, toggleRelation, wayLabel } from './graphModel.js'

const DEPTHS = [1, 2, 3].map((d) => ({ value: d, label: String(d), title: d === 1 ? 'Direct links only' : `Up to ${d} links away` }))
const WAYS = [
  { value: 'both', label: 'Both', title: 'Links in either direction' },
  { value: 'out', label: 'Outgoing', title: 'Links that start at this memory' },
  { value: 'in', label: 'Incoming', title: 'Links that point at this memory' },
]
const LIMIT = 50
const EDGE_DEFAULTS = {
  type: 'straight',
  labelStyle: { fill: 'var(--color-mut)', fontSize: 11 },
  labelBgStyle: { fill: 'var(--color-panel)' },
  labelBgPadding: [4, 2],
}
const PRO_OPTIONS = { hideAttribution: true }
const FIT = { padding: 0.12, maxZoom: 1.1 }

// 변마다 들고 나는 손잡이(보이지 않는다) - graphModel.sides 가 다른 칸 쪽의 변을 고른다
const SIDES = [['top', Position.Top], ['right', Position.Right], ['bottom', Position.Bottom], ['left', Position.Left]]
const BOX = { width: NODE_W, height: NODE_H }

function MemoryNode({ data, selected }) {
  const m = data.memory
  const edge = selected ? 'border-blue' : data.root ? 'border-acc' : 'border-line2'
  return (
    <div style={BOX} className={`flex flex-col justify-center overflow-hidden rounded-md border bg-panel px-2.5 py-1.5 text-xs shadow-card ${edge}`}
      data-testid="memory-graph-node" data-memory-id={m.id} data-root={data.root ? 'true' : undefined}>
      {SIDES.map(([side, at]) => (
        <span key={side}>
          <Handle id={`t-${side}`} type="target" position={at} isConnectable={false} className="opacity-0" />
          <Handle id={`s-${side}`} type="source" position={at} isConnectable={false} className="opacity-0" />
        </span>
      ))}
      <div className="line-clamp-2 break-words text-ink">{snippet(m.body, 90) || 'Deleted memory'}</div>
      <div className="mt-0.5 truncate text-dim">
        {[memoryPlace(m), m.status && m.status !== 'confirmed' ? memoryStatusLabel(m.status) : ''].filter(Boolean).join(' · ')}
      </div>
    </div>
  )
}
const NODE_TYPES = { memory: MemoryNode }

export default function MemoryGraph({ rootId, onClose = null }) {
  const [root, setRoot] = useState(rootId)
  const [depth, setDepth] = useState(1)
  const [direction, setDirection] = useState('both')
  const [relations, setRelations] = useState([])
  const [retired, setRetired] = useState(false)
  const [tuning, setTuning] = useState(false)      // 거름 줄을 펼쳤나
  const [graph, setGraph] = useState(null)
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState(null)
  const [selected, setSelected] = useState(rootId)
  const [version, setVersion] = useState(0)
  const [unlinking, setUnlinking] = useState(null)
  const [nodes, setNodes, onNodesChange] = useNodesState([])
  const seq = useRef(0)

  useEffect(() => {
    setRoot(rootId)
    setSelected(rootId)
  }, [rootId])

  useEffect(() => {
    const mine = ++seq.current
    setLoading(true)
    setErr(null)
    api.memoryGraph({ id: root, depth, direction, relations, includeRetired: retired, limit: LIMIT })
      .then((g) => { if (mine === seq.current) setGraph(g && typeof g === 'object' ? g : null) })
      .catch((e) => { if (mine === seq.current) setErr(errorText(e, { doing: 'load the links' })) })
      .finally(() => { if (mine === seq.current) setLoading(false) })
  }, [root, depth, direction, relations, retired, version])
  useEffect(() => () => { seq.current += 1 }, [])

  const flow = useMemo(() => toFlow(graph), [graph])
  useEffect(() => {
    setNodes(flow.nodes.map((n) => ({ ...n, selected: n.id === selected })))
    // 고른 기억은 아래 효과가 노드에 옮긴다 - `selected` 를 여기 의존으로 두면 고를 때마다 끌어 둔 자리를 되돌린다
  }, [flow, setNodes])
  useEffect(() => {
    setNodes((ns) => ns.map((n) => (n.selected === (n.id === selected) ? n : { ...n, selected: n.id === selected })))
  }, [selected, setNodes])

  const reload = useCallback(() => setVersion((v) => v + 1), [])
  const recenter = (id) => {
    setRoot(id)
    setSelected(id)
  }
  const unlink = async (row) => {
    setUnlinking(row.link.id)
    setErr(null)
    try {
      await api.unlinkMemories(row.link.id)
      reload()
    } catch (e) {
      setErr(errorText(e, { doing: 'remove the link' }))
    } finally {
      setUnlinking(null)
    }
  }

  const byId = useMemo(() => new Map((graph?.nodes || []).map((n) => [n.id, n])), [graph])
  const current = byId.get(selected) || byId.get(root) || null
  const rows = current ? linksOf(graph, current.id) : []
  const count = Array.isArray(graph?.nodes) ? graph.nodes.length : 0
  const linkCount = Array.isArray(graph?.links) ? graph.links.length : 0
  const filtered = depth !== 1 || direction !== 'both' || relations.length > 0 || retired
  // 드래그 · 고르기만 받는다 - 지우기 키(Backspace)가 화면의 노드를 지우는 것처럼 보이지 않게 `remove` 는 버린다
  const onChange = useCallback((changes) => onNodesChange(changes.filter((c) => c.type !== 'remove')), [onNodesChange])
  const onSelection = useCallback(({ nodes: picked }) => {
    if (picked?.length === 1) setSelected(picked[0].id)
  }, [])

  return (
    <div className="space-y-2.5 border-t border-line pt-2.5" data-testid="memory-graph" data-root={root}>
      <div className="flex items-center gap-2">
        <span className="flex-1 text-sm font-medium text-ink">Links</span>
        <button type="button" className="btn-ghost btn-sm" aria-expanded={tuning} onClick={() => setTuning((v) => !v)} data-testid="memory-graph-filter">{filtered ? 'Filtered' : 'Filter'}</button>
        {onClose && <IconButton label="Close links" icon={IconX} onClick={onClose} data-testid="memory-graph-close" />}
      </div>

      {tuning && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <div className="flex items-center gap-2">
            <span className="text-xs text-dim">Links away</span>
            <SegTabs size="sm" label="Links away" testId="memory-graph-depth" value={depth} onChange={setDepth} options={DEPTHS} />
          </div>
          <SegTabs size="sm" label="Direction" testId="memory-graph-direction" value={direction} onChange={setDirection} options={WAYS} />
          <Switch label="Show retired" checked={retired} onChange={setRetired} testId="memory-graph-retired" className="text-xs" />
          <div className="flex basis-full flex-wrap items-center gap-1.5" role="group" aria-label="Relations" data-testid="memory-graph-relations">
            <button type="button" className="chip-button" aria-pressed={relations.length === 0} onClick={() => setRelations([])}>All</button>
            {RELATIONS.map((r) => (
              <button key={r} type="button" className="chip-button" aria-pressed={relations.includes(r)} data-relation={r}
                onClick={() => setRelations((cur) => toggleRelation(cur, r))}>
                {relationLabel(r)}
              </button>
            ))}
          </div>
        </div>
      )}

      {err && (
        <Banner tone="err" className="rounded-lg border" action={{ label: 'Retry', onClick: reload }} testId="memory-graph-error">{err.line}</Banner>
      )}

      {loading && !graph && <ActivityIndicator label="Loading links" className="text-xs text-dim" />}
      {count > 1 && (
        <div className="relative h-[360px] max-h-[50vh] overflow-hidden rounded-lg border border-line bg-panel2" data-testid="memory-graph-canvas">
          <ReactFlow key={`${graph.root}:${version}`} nodes={nodes} edges={flow.edges} nodeTypes={NODE_TYPES} defaultEdgeOptions={EDGE_DEFAULTS}
            onNodesChange={onChange} onSelectionChange={onSelection} onNodeClick={(_, n) => setSelected(n.id)}
            onNodeDoubleClick={(_, n) => recenter(n.id)} nodesConnectable={false} edgesFocusable={false} deleteKeyCode={null}
            fitView fitViewOptions={FIT} minZoom={0.2} proOptions={PRO_OPTIONS}>
            <Background gap={24} size={1} color="var(--color-line)" />
            <Controls showInteractive={false} position="bottom-right" />
          </ReactFlow>
          {loading && (
            <div className="absolute inset-0 grid place-items-center">
              <ActivityIndicator label="Loading links" className="text-xs text-dim" />
            </div>
          )}
        </div>
      )}
      {/* 시작 기억이 은퇴했거나 기한이 지났으면 서버는 노드 없이 답한다(graph.subgraph) - 아래 잇기 칸도 없으므로 까닭을 말하고, 볼 수 있으면 그 단추를 준다 */}
      {!loading && graph && count === 0 && (
        <p className="text-xs text-dim" data-testid="memory-graph-hidden-root">
          {retired ? 'This memory has expired, so its links are hidden.' : 'This memory is retired or expired. '}
          {!retired && <button type="button" className="link-btn" onClick={() => setRetired(true)}>Show its links</button>}
        </p>
      )}
      {!loading && graph && count > 0 && linkCount === 0 && (
        <p className="text-xs text-dim" data-testid="memory-graph-empty">{filtered ? 'No links match this filter.' : 'No links yet.'}</p>
      )}
      {graph?.truncated && (
        <p className="text-xs text-mut" data-testid="memory-graph-truncated">
          Showing the first {count} memories
        </p>
      )}

      {current && (
        <div className="settings-group" data-testid="memory-graph-detail" data-memory-id={current.id}>
          {/* 연 기억의 글은 바로 위 카드가 이미 보인다 */}
          {(current.id !== rootId || current.id !== root) && (
            <div className="space-y-1 px-4 py-3">
              {current.id !== rootId && (
                <>
                  <div className="max-h-32 overflow-auto whitespace-pre-wrap break-words text-sm text-ink">{current.body ?? 'This memory was deleted.'}</div>
                  <div className="text-xs text-dim">{[memoryPlace(current), current.status !== 'confirmed' && memoryStatusLabel(current.status)].filter(Boolean).join(' · ')}</div>
                </>
              )}
              {current.id !== root && <button type="button" className="link-btn text-xs" onClick={() => recenter(current.id)} data-testid="memory-graph-recenter">Center here</button>}
            </div>
          )}
          {rows.length > 0 && (
            <ul data-testid="memory-graph-links">
              {rows.map((row) => (
                <li key={row.link.id} className="flex items-center gap-2 px-4 py-2 text-xs" data-testid="memory-graph-link"
                  data-link-id={row.link.id} data-relation={row.link.relation}>
                  <span className="shrink-0 text-mut" title={originLabel(row.link.origin)}>{wayLabel(row)}</span>
                  {row.other ? (
                    <button type="button" className="link-btn min-w-0 flex-1 truncate text-left" onClick={() => setSelected(row.otherId)}
                      title="Show this memory">
                      {snippet(row.other.body, 90) || 'Deleted memory'}
                    </button>
                  ) : (
                    <span className="min-w-0 flex-1 truncate text-dim">A memory outside this view</span>
                  )}
                  <button type="button" className="link-btn-quiet shrink-0" disabled={unlinking === row.link.id} onClick={() => unlink(row)}
                    data-testid="memory-graph-unlink">
                    {unlinking === row.link.id ? 'Removing…' : 'Unlink'}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="px-4 py-3">
            <LinkForm sourceId={current.id} onLinked={reload} />
          </div>
        </div>
      )}
    </div>
  )
}
