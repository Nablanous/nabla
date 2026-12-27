// 잇기 칸 - 고른 기억(출발점)에서 검색으로 찾은 기억(도착점)으로 관계 하나를 잇는다. `Link similar` 는 서버가 같은 칸의 비슷한 기억을 `related` 로 잇는다.
// 한 기억의 링크 그래프(MemoryGraph)와 지식 그래프에서 들어간 기억(GraphPage)이 함께 쓴다. 관계 고르기와 `Link` 는 이을 기억을 고른 뒤에 선다.
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import SearchField from '../../components/SearchField.jsx'
import { errorText } from '../../lib/errorText.js'
import { RELATIONS, relationLabel, snippet } from './graphModel.js'

export default function LinkForm({ sourceId, onLinked }) {
  const [q, setQ] = useState('')
  const [hits, setHits] = useState([])
  const [searching, setSearching] = useState(false)
  const [target, setTarget] = useState(null)
  const [relation, setRelation] = useState('related')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState(null)        // { tone: 'ok' | 'err', text }
  const seq = useRef(0)
  useEffect(() => {
    setTarget(null)
    setNote(null)
  }, [sourceId])
  useEffect(() => {
    const words = q.trim()
    const mine = ++seq.current
    if (words.length < 2) {
      setHits([])
      setSearching(false)
      return undefined
    }
    setSearching(true)
    const t = setTimeout(() => {
      api.memorySearch({ q: words, limit: 6 })
        .then((d) => { if (mine === seq.current) setHits((Array.isArray(d?.results) ? d.results : []).filter((m) => m.id !== sourceId)) })
        .catch(() => { if (mine === seq.current) setHits([]) })
        .finally(() => { if (mine === seq.current) setSearching(false) })
    }, 200)
    return () => clearTimeout(t)
  }, [q, sourceId])

  const link = async () => {
    if (!target || busy) return
    setBusy(true)
    setNote(null)
    try {
      const out = await api.linkMemories({ source: sourceId, target: target.id, relation })
      setNote({ tone: 'ok', text: out?.created === false ? 'These memories were already linked.' : 'Linked.' })
      setTarget(null)
      setQ('')
      onLinked()
    } catch (e) {
      setNote({ tone: 'err', text: errorText(e, { doing: 'link the memories' }).line })
    } finally {
      setBusy(false)
    }
  }
  const linkSimilar = async () => {
    if (busy) return
    setBusy(true)
    setNote(null)
    try {
      const out = await api.autoLinkMemory(sourceId)
      const n = Array.isArray(out?.links) ? out.links.length : 0
      setNote({ tone: 'ok', text: n ? `Linked ${n} similar ${n === 1 ? 'memory' : 'memories'}.` : 'No similar memories to link.' })
      if (n) onLinked()
    } catch (e) {
      setNote({ tone: 'err', text: errorText(e, { doing: 'link similar memories' }).line })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2" data-testid="memory-link-form">
      <div className="flex flex-wrap items-center gap-2">
        <SearchField className="min-w-0 grow basis-full sm:basis-0" label="Find a memory to link" placeholder="Find a memory to link" data-testid="memory-link-search" value={q} onChange={setQ} />
        <button type="button" className="link-btn text-xs" disabled={busy} onClick={linkSimilar} data-testid="memory-link-similar"
          title="Link memories in the same scope that say similar things">
          Link similar
        </button>
      </div>
      {searching && <ActivityIndicator label="Searching" className="text-xs text-dim" />}
      {!searching && hits.length > 0 && (
        <ul className="space-y-0.5" data-testid="memory-link-results">
          {hits.map((m) => (
            <li key={m.id}>
              <button type="button" aria-pressed={target?.id === m.id} onClick={() => setTarget(target?.id === m.id ? null : m)}
                className="btn-ghost btn-sm w-full justify-start" data-testid="memory-link-result" data-memory-id={m.id}>
                <span className="min-w-0 truncate">{snippet(m.body, 110)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!searching && q.trim().length >= 2 && hits.length === 0 && <p className="text-xs text-dim">No other memories match.</p>}
      {target && (
        <div className="flex items-center gap-2 text-xs">
          <select className="input w-auto shrink-0" value={relation} onChange={(e) => setRelation(e.target.value)} aria-label="Relation" data-testid="memory-link-relation">
            {RELATIONS.map((r) => <option key={r} value={r}>{relationLabel(r)}</option>)}
          </select>
          <span className="min-w-0 flex-1 truncate text-ink">{snippet(target.body, 90)}</span>
          <button type="button" className="btn-secondary btn-sm shrink-0" disabled={busy} onClick={link} data-testid="memory-link-submit">{busy ? 'Linking…' : 'Link'}</button>
        </div>
      )}
      {note && (
        <p role={note.tone === 'err' ? 'alert' : 'status'} className={`text-xs ${note.tone === 'err' ? 'text-err' : 'text-mut'}`}
          data-testid="memory-link-note">
          {note.text}
        </p>
      )}
    </div>
  )
}
