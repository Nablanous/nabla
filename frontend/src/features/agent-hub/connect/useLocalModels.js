// 이 PC 의 모델과 그것으로 만든 도구를 읽는다(D768) - Providers 의 Local models 칸 · New agent 창 · 에이전트 상세가 함께 쓴다.
// 다시 연 화면은 마지막 답으로 곧바로 서고 새 답이 오면 갈아 끼운다(lib/useLastAnswer.js). 창에 포커스가 돌아올 때도 다시 읽는다 - Ollama 나 Nabla Labs 에서
// 모델을 켜고 돌아오면 이미 서 있다. 읽지 못하면 앞의 답을 걷는다 - 지금 없을지도 모르는 모델을 고르게 하지 않는다(D720).
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../../api.js'
import { askAnswer, keepAnswer } from '../../../lib/lastAnswers.js'
import { PaneShown } from '../../../lib/paneShown.js'
import { useLastAnswer } from '../../../lib/useLastAnswer.js'
import { modelsOf } from './localModels.js'

function useRead(name, read, wanted) {
  const visible = useContext(PaneShown)
  const { value, show } = useLastAnswer(name)
  const [state, setState] = useState({ loading: wanted, error: null })
  const seq = useRef(0)
  const load = useCallback(async () => {
    const mine = ++seq.current
    const asked = askAnswer()
    setState((cur) => ({ ...cur, loading: true }))
    const [next, error] = await read().then((answer) => [answer, null], (e) => [null, e])
    keepAnswer(name, next, asked)
    if (seq.current !== mine) return
    show(next)
    setState({ loading: false, error })
  }, [name, read, show])
  useEffect(() => {
    if (!wanted || !visible) return undefined
    load()
    window.addEventListener('focus', load)
    return () => window.removeEventListener('focus', load)
  }, [wanted, visible, load])
  useEffect(() => () => { seq.current += 1 }, [])   // 닫힌 화면에 답을 세우지 않는다
  return { value, show, load, ...state }
}

const readModels = () => api.discoverLocalModels()
/** `{ data, models, loading, error, load }` - `data` 는 발견 답 그대로(아직 모르면 null), `models` 는 거기서 쓸 곳이 있는 모델이다 */
export function useLocalModels(wanted = true) {
  const { value: data, loading, error, load } = useRead('local-models', readModels, wanted)
  return { data, models: useMemo(() => modelsOf(data), [data]), loading, error, load }
}

// 목록의 카드는 어느 모델의 도구인지 말하지 않는다 - 모델을 부르는 도구만 하나씩 더 읽는다
async function readTools() {
  const { tools: cards } = await api.studioTools.list()
  const tools = await Promise.all(cards.filter((card) => card.operation === 'model').map((card) => api.studioTools.get(card.id).catch(() => null)))
  return { cards, tools: tools.filter(Boolean) }
}
const NONE = []
/** `{ cards, tools, load }` - `cards` 는 저장한 도구 전부의 카드, `tools` 는 이 PC 의 모델을 부르는 도구다 */
export function useModelTools(wanted = true) {
  const { value, load } = useRead('model-tools', readTools, wanted)
  return { cards: value?.cards || NONE, tools: value?.tools || NONE, load }
}

const readMemory = () => api.memoryEmbeddings()
/** Memory 의 검색이 지금 쓰는 임베딩 설정 `{ config, setConfig }` */
export function useMemoryModel(wanted = true) {
  const { value: config, show: setConfig } = useRead('memory-embeddings', readMemory, wanted)
  return { config, setConfig }
}
