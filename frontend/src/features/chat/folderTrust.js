// 프로젝트가 스스로 시작하는 것과 사람의 답(D890)을 Chat 의 카드에 잇는 곳 - 그리는 쪽은 Chat 의 런타임이다(runtimeHost.js 의 `folderTrust`).
// 폴더를 보는 화면이 설 때, Chat 이 다시 보일 때, 창으로 돌아왔을 때 읽는다. 되풀이해 읽지는 않는다 - 한 번 보는 데 큰 폴더는 몇 초가 걸리고, 엔진은 시작할 때마다 스스로 다시 본다.
// 읽지 못하면(다른 기기의 브라우저 · 없는 폴더) 카드가 없고, 엔진은 그 설정 없이 시작한다.
import { api } from '../../api.js'
import { errorText } from '../../lib/errorText.js'
import { hostSource } from './hostSource.js'

const known = new Map()

function folderSource(folder) {
  if (!known.has(folder)) {
    // `every` 는 다시 읽지 않는다는 뜻이다. 이 꼴의 읽기는 뒤의 실패가 앞에서 본 것을 지우지 않는다
    const source = hostSource(() => api.engine.folderTrust(folder), { every: () => null })
    const again = () => { source.refresh() }
    let watching = 0
    known.set(folder, {
      ...source,
      watched: () => watching > 0,
      subscribe: (fn) => {
        const off = source.subscribe(fn)
        if (watching === 0) window.addEventListener('focus', again)
        watching += 1
        return () => {
          off()
          watching -= 1
          if (watching === 0) window.removeEventListener('focus', again)
        }
      },
    })
  }
  return known.get(folder)
}

/** 사람의 답 하나 - `keys` 는 카드에 보인 것 모두다. 그새 바뀌었으면 서버가 거절하고, 다시 읽은 새 목록이 카드에 선다. 한 저장소의 폴더들은 답이 하나라 보고 있는 것을 모두 다시 읽는다 */
async function answer(folder, keys, trust) {
  try { await api.engine.answerFolderTrust(folder, keys, trust) }
  catch (error) {
    await folderSource(folder).refresh()
    throw new Error(errorText(error, { doing: 'save your answer' }).line)
  }
  await Promise.all([...known.values()].filter((source) => source.watched()).map((source) => source.refresh()))
}

/** Chat 의 런타임에 내주는 것 - 폴더 하나를 따라가는 길과 사람의 답 */
export const folderTrust = Object.freeze({ follow: folderSource, answer })
