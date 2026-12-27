// Repository 의 번들 폴더(D611, owner t2064u) - Skills · Evals 의 왼쪽 목록에서 번들은 폴더, 스킬 · 평가는 파일이다.
//
// 번들은 라이브러리 항목을 가리키지 않고 자기 안에 사본 파일을 담는 꾸러미다(D179 - `repository_bundle_store.validate` 가 매니페스트의 경로와 본문 지도를
// 함께 잰다). 그래서 라이브러리의 항목을 폴더에 놓으면 그 본문의 **사본**이 구성원으로 더해지고 라이브러리 항목은 그대로다. 폴더 사이에서 구성원을 옮기면
// 대상에 더한 뒤 원래 번들에서 뺀다. 저장은 기존 `PUT /api/repository-bundles/{name}`(기준 판 `base_version`) 하나라 새 라우트 · 새 계약이 없다.
// 이 모듈은 화면 없이 판정과 저장할 꼴만 짓는다(node 로 잰다 - tests/surface/test_bundle_folders_logic.py).

/** 구성원 파일의 확장자 - 매니페스트 경로가 `./skills/<id>.md` · `./evals/<id>.json` 이다 */
export const EXT = { skills: 'md', evals: 'json' }

/** 구성원 id - 소문자 · 숫자 · 밑줄 64자(BundleEditor 의 새 구성원 규칙과 같다). 지을 수 없으면 '' */
export function memberStem(value) {
  return String(value || '')
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 64)
}

const clean = (path) => String(path || '').replace(/^\.\//, '')
const listOf = (manifest, kind) => (Array.isArray(manifest?.[kind]) ? manifest[kind].filter((p) => typeof p === 'string') : [])
const totalOf = (manifest) => listOf(manifest, 'skills').length + listOf(manifest, 'evals').length

/** 매니페스트의 이 종류 구성원 - `{ path: 'skills/x.md', stem: 'x' }`, 매니페스트의 차례 그대로(실행 · 스킬 예산이 이 차례로 읽는다) */
export function folderMembers(manifest, kind) {
  return listOf(manifest, kind).map((p) => {
    const path = clean(p)
    return { path, stem: path.split('/').pop().replace(/\.(md|json)$/, '') }
  })
}

/** 목록 응답(`GET /api/repository-bundles` 의 행)을 폴더로. 이 종류의 구성원이 없는 번들도 빈 폴더로 선다 - 다른 종류만 든 번들에도 넣을 수 있게.
 *  읽지 못한 번들(`readable: false`)은 열 수 없는 폴더다(구성원 0, 놓을 수 없다). 차례는 보이는 이름순 */
export function bundleFolders(rows, kind) {
  return (Array.isArray(rows) ? rows : [])
    .filter((r) => r && typeof r.id === 'string' && r.id)
    .map((r) => {
      const readable = r.readable !== false
      return {
        id: r.id,
        name: String(r.display_name || r.manifest?.displayName || r.id),
        description: typeof r.manifest?.description === 'string' ? r.manifest.description : '',
        tags: Array.isArray(r.manifest?.tags) ? r.manifest.tags.filter((t) => typeof t === 'string') : [],
        readable,
        version: Number.isInteger(r.base_version) ? r.base_version : null,
        draft: !!r.draft,
        installed: !!r.installed,
        members: readable ? folderMembers(r.manifest, kind) : [],
        total: readable ? totalOf(r.manifest) : 0,
      }
    })
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.id.localeCompare(b.id))
}

/** 찾기 · 꼬리표로 거른 폴더 - 폴더의 이름 · 설명 · 꼬리표가 맞으면 구성원을 모두, 아니면 id 가 맞는 구성원만 남긴다(꼬리표는 폴더의 것만 본다).
 *  `matched` 는 찾기 · 꼬리표가 있을 때 남은 폴더다(화면이 접힌 폴더도 펼쳐 보인다). 둘 다 비면 그대로 */
export function filterFolders(folders, q = '', tag = '') {
  const words = String(q || '').toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length && !tag) return folders.map((f) => ({ ...f, matched: false }))
  const hit = (text) => words.every((w) => text.toLowerCase().includes(w))
  return folders.flatMap((f) => {
    if (tag && !f.tags.includes(tag)) return []
    if (hit(`${f.id} ${f.name} ${f.description} ${f.tags.join(' ')}`)) return [{ ...f, matched: true }]
    const members = f.members.filter((m) => hit(m.stem))
    return members.length ? [{ ...f, members, matched: true }] : []
  })
}

/** 놓기 · 옮기기의 판정. `source` 는 `{ from: 'library', name }`(라이브러리 항목) 또는 `{ from: 'bundle', bundle, path, stem }`(다른 폴더의 구성원),
 *  `folder` 는 놓을 폴더, `folders` 는 지금의 폴더 전부(옮겨 갈 번들의 남은 수를 본다), `kind` 는 지금 목록의 종류.
 *  답: `{ ok: true, action: 'copy' | 'move', stem, path }` 또는 `{ ok: false, why, same? }` - `why` 는 화면에 그대로 싣는 영어 문장이다(같은 폴더는 말없이 아무것도 않는다).
 *  라이브러리 항목의 사본은 `<kind>/<id>.<ext>` 에 놓이고, 옮기는 구성원은 원래 경로(하위 폴더 포함) 그대로 간다 */
export function dropPlan(source, folder, folders = [], kind = 'skills') {
  if (!source || !folder) return { ok: false, why: '' }
  if (source.from === 'bundle' && source.bundle === folder.id) return { ok: false, why: '', same: true }
  if (!folder.readable) return { ok: false, why: `${folder.name} can't be read, so nothing can be added to it` }
  const stem = source.from === 'bundle' ? String(source.stem || '') : memberStem(source.name)
  if (!stem) return { ok: false, why: "This item's ID can't be used inside a bundle" }
  const path = source.from === 'bundle' ? clean(source.path) : `${kind}/${stem}.${EXT[kind]}`
  if (folder.members.some((m) => m.path === path)) return { ok: false, why: `${folder.name} already has ${stem}` }
  if (source.from !== 'bundle') return { ok: true, action: 'copy', stem, path }
  const from = folders.find((f) => f.id === source.bundle)
  if (!from || !from.readable) return { ok: false, why: "The bundle it comes from can't be read" }
  if (from.total <= 1) return { ok: false, why: `${source.label || stem} is the last item in ${from.name}, and a bundle needs at least one` }
  return { ok: true, action: 'move', stem, path }
}

const copyManifest = (manifest) => ({ ...manifest, skills: [...listOf(manifest, 'skills')], evals: [...listOf(manifest, 'evals')] })

/** 상세(`GET /api/repository-bundles/{name}`)에 구성원 하나(`path` - `skills/x.md` 꼴)를 맨 뒤로 더한 저장 본문 - 같은 경로가 있으면 던진다.
 *  종류는 경로의 첫 칸이다. 판은 상세의 것 그대로다(서버가 대조한다) */
export function addMember(detail, path, body) {
  const target = clean(path)
  const kind = target.split('/')[0] === 'evals' ? 'evals' : 'skills'
  const manifest = copyManifest(detail?.manifest || {})
  const members = { ...(detail?.members || {}) }
  if (manifest[kind].some((p) => clean(p) === target) || Object.hasOwn(members, target)) {
    throw new Error(`${detail?.display_name || detail?.id || 'This bundle'} already has ${target.split('/').pop().replace(/\.(md|json)$/, '')}`)
  }
  manifest[kind] = [...manifest[kind], `./${target}`]
  members[target] = String(body ?? '')
  return { manifest, members, base_version: detail?.base_version }
}

/** 상세에서 구성원 하나를 뺀 저장 본문 - 마지막 구성원이면 던진다(구성원이 없는 번들은 매니페스트 스키마가 받지 않는다) */
export function removeMember(detail, path) {
  const target = clean(path)
  const manifest = copyManifest(detail?.manifest || {})
  manifest.skills = manifest.skills.filter((p) => clean(p) !== target)
  manifest.evals = manifest.evals.filter((p) => clean(p) !== target)
  if (!totalOf(manifest)) throw new Error('A bundle needs at least one item')
  const members = { ...(detail?.members || {}) }
  delete members[target]
  return { manifest, members, base_version: detail?.base_version }
}

/** 구성원 파일의 보이는 제목 - 스킬은 본문 첫 제목(`# Skill: <제목>`), 평가는 `display_name`, 못 찾으면 파일 id. 라이브러리 줄이 제목으로 서므로 폴더 안의 파일도 같다
 *  (목록 응답은 구성원 본문을 싣지 않아 화면은 펼친 폴더의 상세를 읽은 뒤에 이것을 부른다) */
export function memberTitle(path, body) {
  const target = clean(path)
  const stem = target.split('/').pop().replace(/\.(md|json)$/, '')
  if (target.startsWith('evals/')) {
    try {
      const doc = typeof body === 'string' ? JSON.parse(body) : body
      const name = doc && typeof doc === 'object' ? doc.display_name || doc.id : ''
      return typeof name === 'string' && name.trim() ? name.trim() : stem
    } catch { return stem }
  }
  const text = String(body || '')
  const head = text.match(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/)
  const heading = (head ? text.slice(head[0].length) : text).match(/^#\s+(?:Skill:\s*)?(.+)$/m)
  return heading && heading[1].trim() ? heading[1].trim() : stem
}

/** 펼친 폴더의 기억 값(이 브라우저의 저장소 - 종류마다 따로)을 읽는다. JSON 배열 글이나 배열을 받고, 모양이 틀리면 빈 목록이다(모두 접힘) */
export function openFolders(stored) {
  let value = stored
  if (typeof stored === 'string') {
    try { value = JSON.parse(stored) } catch { value = null }
  }
  return Array.isArray(value) ? [...new Set(value.filter((id) => typeof id === 'string' && id))] : []
}
