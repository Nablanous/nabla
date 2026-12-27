// 라이브러리 항목의 지금 판을 번들 구성원의 본문으로 짓는다 - BundleEditor 의 "Copy current version" 과 폴더에 놓기 · Add to bundle(D611)이 같은 길을 쓴다.
// 번들은 사본을 담는다(D179) - 라이브러리 항목은 그대로 남고, 뒤에 라이브러리를 고쳐도 번들의 사본은 바뀌지 않는다.
import { api } from '../../api.js'

/** 평가 응답에서 정의 칸만 남긴다(목록 · 상세 응답이 붙이는 판 · 상태 칸을 뗀다) */
export const evalDefinition = (row) => Object.fromEntries(
  Object.entries(row || {}).filter(([k]) => !['item_type', 'base_version', 'draft', 'reasons', 'readable', 'updated_at', 'references'].includes(k)),
)

/** `source`(라이브러리 스킬 이름 · 평가 id)의 지금 본문을 구성원 id `stem` 으로 짓는다. 스킬은 양식의 이름 칸을 그 id 로 다시 짓고
 *  (양식을 읽지 못하는 옛 스킬은 이름이 같을 때만 그대로 - 다시 지으면 글이 빠진다), 평가는 정의의 id 를 바꾼다 */
export async function libraryMemberBody(kind, source, stem) {
  if (kind === 'skills') {
    const row = await api.skill(source)
    const parsed = await api.previewSkill({ content: row.content })
    if (parsed.form_ok) return (await api.previewSkill({ fields: { ...parsed.fields, name: stem } })).content
    if (row.name === stem) return row.content
    throw new Error('Use the original skill ID to copy this skill without losing content')
  }
  const row = await api.eval(source)
  return JSON.stringify({ ...evalDefinition(row), id: stem }, null, 2)
}
