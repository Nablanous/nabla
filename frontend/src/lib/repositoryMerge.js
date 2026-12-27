// 열린 작업본의 기준 판을 전역 목록으로 갱신하지 않는다. 세 문서의 다른 변경만 합치고 겹친 칸은 거절한다.
export const NEW_DOCUMENT_VERSION = '74234e98afe7498fb5daf1f36ac2d78acc339464f950703b8c019892f982b90b'
const object = (v) => v && typeof v === 'object' && !Array.isArray(v)
const ordered = (value) => Array.isArray(value) ? value.map(ordered) : object(value)
  ? Object.keys(value).sort().reduce((out, key) => { out[key] = ordered(value[key]); return out }, Object.create(null)) : value
export const sameDocument = (a, b) => JSON.stringify(ordered(a)) === JSON.stringify(ordered(b))
const same = sameDocument
export function mergeDocuments(base, local, remote) {
  const conflicts = []
  function merge(a, b, c, path) {
    if (same(b, c)) return b
    if (same(b, a)) return c
    if (same(c, a)) return b
    if (object(a) && object(b) && object(c)) {
      const out = Object.create(null)
      for (const key of new Set([...Object.keys(a), ...Object.keys(b), ...Object.keys(c)])) {
        if (key === 'base_version' && !path) continue
        const value = merge(a[key], b[key], c[key], path ? `${path}.${key}` : key)
        if (value !== undefined) out[key] = value
      }
      return out
    }
    // 노드는 id로 이어 다른 노드의 변경을 합친다. 같은 배열 안의 순서 변경은 기준 배열을 보존한다.
    if (path === 'graph.nodes' && [a, b, c].every(Array.isArray) && [...a, ...b, ...c].every((v) => typeof v?.id === 'string')) {
      const by = (rows) => Object.fromEntries(rows.map((v) => [v.id, v]))
      const aa = by(a), bb = by(b), cc = by(c)
      const ids = new Set([...b.map((v) => v.id), ...c.map((v) => v.id)])
      return [...ids].map((id) => merge(aa[id], bb[id], cc[id], `${path}.${id}`)).filter((v) => v !== undefined)
    }
    conflicts.push(path)
    return b
  }
  const document = merge(base, local, remote, '')
  return { document: { ...document, base_version: remote.base_version }, conflicts }
}
/** 겹친 칸의 경로 → 사람이 찾는 자리. 노드의 칸은 그 노드의 이름으로 시작한다(`graph.nodes.n_7f3a.role_prompt` → `Reviewer: role_prompt`). `titles` 는 노드 id → 이름 */
export function conflictPlaces(conflicts, titles) {
  const ids = [...titles.keys()].sort((a, b) => b.length - a.length)      // 노드 id 에 점이 들 수 있어 긴 id 부터 맞춘다
  return conflicts.map((path) => {
    const id = ids.find((x) => `${path}.`.startsWith(`graph.nodes.${x}.`))
    return id ? [titles.get(id), path.slice(`graph.nodes.${id}.`.length)].filter(Boolean).join(': ') : path
  })
}
