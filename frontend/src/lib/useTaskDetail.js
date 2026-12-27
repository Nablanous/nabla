// 승인 카드 · 승인 창이 보이는 동안 Task 상세(`GET /api/tasks/{id}`)를 지금의 것으로 들고 있는 한 곳 - `{ detail, loadError, current }`.
// 승인은 화면이 지금 읽은 상세가 있을 때만 켠다(서버가 어차피 다시 재지만 화면이 낡은 노드 표 · 조건으로 승인을 권하지는 않는다).
//
// 처음 · `version`(목록 행의 `updated_at`)이 바뀔 때 읽고, 한 번 읽는 일이 **끝난 뒤** 주기만큼 쉬었다가 다시 읽는다 - 읽기가 겹치지 않으므로 응답이 주기보다 느려도
// 늦게 온 응답이 버려지지 않는다. 한 번의 읽기는 `READ_TIMEOUT_MS` 안에 끝나야 한다 - 넘으면 끊고(AbortController) 낡은 것으로 치고 다음 읽기를 이어 간다.
// `active` 가 거짓이면(안 보이는 자리) 읽지 않는다. 효과가 다시 시작될 때(다시 보일 때 · 행이 바뀔 때)와 읽기가 실패했을 때 들고 있던 상세는 낡은 것(`current` 거짓)이다.
import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { errorText } from './errorText.js'

const REFRESH_MS = 10_000        // 한 번 읽는 일이 끝난 뒤 다음 읽기까지 쉬는 시간 - 팀이 바뀌었는지 · 만료됐는지를 다시 읽는다
const READ_TIMEOUT_MS = 15_000   // 끝나지 않는 읽기가 갱신을 영영 멈추지 않게

export function useTaskDetail(id, version, active = true) {
  const [nonce, setNonce] = useState(0)                // `reload` 가 올린다 - 승인 · 거절이 "그 뒤에 바뀌었다"(409)를 받으면 곧바로 다시 읽는다(D609)
  const [detail, setDetail] = useState(null)
  const [loadError, setLoadError] = useState(null)     // 읽기 실패 한 줄과 원문 `{ line, detail }`
  const [current, setCurrent] = useState(false)
  useEffect(() => {
    if (!active) return undefined
    let live = true
    let timer = null
    let reading = null
    const read = () => {
      const controller = new AbortController()
      reading = controller
      const guard = setTimeout(() => controller.abort(), READ_TIMEOUT_MS)
      api.taskDetail(id, { signal: controller.signal }).then((doc) => {
        if (live) { setDetail(doc); setLoadError(null); setCurrent(true) }
      }).catch((err) => {
        if (live) {
          setLoadError(controller.signal.aborted
            ? { line: 'Loading this request took too long. Trying again…', detail: '' }
            : errorText(err, { doing: 'load this request' }))
          setCurrent(false)
        }
      }).finally(() => {
        clearTimeout(guard)
        if (live) timer = setTimeout(read, REFRESH_MS)
      })
    }
    setCurrent(false)
    read()
    return () => { live = false; clearTimeout(timer); reading?.abort() }
  }, [active, id, version, nonce])
  return { detail, loadError, current, reload: () => setNonce((n) => n + 1) }
}
