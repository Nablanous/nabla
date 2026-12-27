// 파일을 번들 폴더에 놓는 저장(D611) - 사본 더하기와 번들 사이 옮기기. 쓰기는 기존 `PUT /api/repository-bundles/{name}` 하나이고 판(`base_version`)은
// 놓는 순간 다시 읽은 상세의 것이다 - 그 사이 다른 곳에서 바뀌었으면 서버가 409 로 거절하고 아무것도 바뀌지 않는다.
//
// 옮기기는 두 번 저장한다(대상에 더함 → 원래 번들에서 뺌). 둘째가 실패하면 첫째를 되돌린다 - 한 파일이 말없이 두 번들에 남지 않게. 되돌리기마저 실패하면
// 두 번들에 다 있다고 그대로 말한다(서버의 상태를 감추지 않는다). 끝나면 성공이든 실패든 번들 목록을 다시 읽어 화면이 서버의 상태로 돌아온다.
import { useState } from 'react'
import { api } from '../../api.js'
import { refreshBundles } from '../../lib/liveData.js'
import { addMember, dropPlan, removeMember } from '../../lib/bundleFolders.js'
import { studioError } from '../../lib/studioError.js'
import { libraryMemberBody } from './libraryCopy.js'

const save = (detail, payload) => api.saveRepositoryBundle(detail.id, JSON.stringify(payload))

/** `folders` 는 지금의 폴더 전부(bundleFolders 의 것 - 거르기 전). 돌려주는 `place(source, folder)` 를 트리의 onPlace 에 준다 */
export function useBundlePlacement(kind, folders) {
  const [pending, setPending] = useState(null)   // `{ folder, text }` - 저장하는 동안 그 폴더 줄에 선다
  const [notice, setNotice] = useState(null)     // `{ tone: 'ok' | 'err', text, detail? }`
  const place = async (source, folder) => {
    const plan = dropPlan(source, folder, folders, kind)
    if (!plan.ok) {
      if (plan.why) setNotice({ tone: 'err', text: plan.why })
      return
    }
    const from = source.from === 'bundle' ? folders.find((f) => f.id === source.bundle) : null
    const name = source.label || source.name || plan.stem
    setNotice(null)
    setPending({ folder: folder.id, text: plan.action === 'move' ? `Moving ${name}` : `Adding a copy of ${name}` })
    try {
      if (plan.action === 'copy') {
        const [target, body] = await Promise.all([api.repositoryBundle(folder.id), libraryMemberBody(kind, source.name, plan.stem)])
        await save(target, addMember(target, plan.path, body))
        setNotice({ tone: 'ok', text: `Added a copy of ${name} to ${folder.name}` })
      } else {
        const [origin, target] = await Promise.all([api.repositoryBundle(source.bundle), api.repositoryBundle(folder.id)])
        const body = origin.members?.[plan.path]
        if (typeof body !== 'string') throw new Error(`${name} is no longer in ${from.name}`)
        const placed = await save(target, addMember(target, plan.path, body))
        try {
          await save(origin, removeMember(origin, plan.path))
        } catch (failure) {
          try {
            await save(placed, removeMember(placed, plan.path))
          } catch {
            setNotice({ tone: 'err', text: `${name} is now in both ${from.name} and ${folder.name}` })
            return
          }
          throw failure
        }
        setNotice({ tone: 'ok', text: `Moved ${name} to ${folder.name}` })
      }
    } catch (e) {
      const { line, detail } = studioError(e, { doing: `${plan.action === 'move' ? 'move' : 'add'} ${name}` })
      setNotice({ tone: 'err', text: line, detail })
    } finally {
      await refreshBundles(true).catch(() => {})
      setPending(null)
    }
  }
  return { pending, notice, clearNotice: () => setNotice(null), place }
}
