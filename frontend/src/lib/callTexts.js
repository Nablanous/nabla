// 호출 하나가 받은 글, 낸 답, 흘린 말(D851) - 호출이 많은 실행의 기록은 답의 앞부분만 들고(`texts.cut`) 흐르는 말은 사건으로 보내지 않는다. 사람이 연 호출의 것만 그때 읽는다
import { useMemo, useRef, useState } from 'react'
import { api } from '../api.js'
import { indexRunEvents } from './liveState.js'
import { useFetched } from './useSwarm.js'

const STREAM_MS = 1000             // 도는 호출의 말을 이어 받는 간격
const NONE = []

const isCut = (record) => !!record?.texts?.cut?.length

/** 앞부분만 든 기록에 읽어 온 전문을 끼운다. `got` 은 폴더 이름 → `{prompt, output}` 이고, 없으면 받은 그대로다 */
export function withTexts(record, got) {
  const found = isCut(record) && got?.get(record.texts.folder)
  return found ? { ...record, prompt_composed: found.prompt, output_raw: found.output, texts: { folder: record.texts.folder } } : record
}

function useTexts(records, runId) {
  const folders = runId ? records.filter(isCut).map((record) => record.texts.folder) : []
  return useFetched(folders.length ? [runId, ...folders].join('\n') : null,
    async () => new Map(await Promise.all(folders.map(async (folder) => [folder, await api.callTexts(runId, folder)])))).value
}

/** 기록 하나. 다 받기 전과 받지 못했을 때는 앞부분 그대로다 */
export function useWholeCall(record, runId) {
  const got = useTexts([record], runId)
  return useMemo(() => withTexts(record, got), [record, got])
}

/** 실행의 기록에서 단계 하나(`node`)의 것만 전문으로 바꾼다 */
export function useWholeCalls(runDetail, node, runId) {
  const got = useTexts((runDetail?.node_executions || []).filter((record) => record.node === node), runId)
  return useMemo(() => (got ? { ...runDetail, node_executions: runDetail.node_executions.map((record) => withTexts(record, got)) } : runDetail), [runDetail, got])
}

/** 말을 따로 둔 호출의 사건을 더 받는다 - `kept` 는 폴더 이름 → `{rows, done}` 이다. 도는 호출의 마지막 줄은 아직 자라므로 그 줄부터 다시 청하고, 끝난 호출은 전부를 한 번 받는다 */
export async function moreOf(read, { folder, node, iteration }, kept) {
  const had = kept.get(folder) || { rows: NONE, done: false }
  if (had.done) return
  const since = Math.max(0, had.rows.length - 1)
  const got = await read(folder, since)
  const fresh = got.stream.map((row) => ({ event: 'node_output', node, iteration, ...row }))
  kept.set(folder, { rows: got.done ? fresh : [...had.rows.slice(0, since), ...fresh], done: got.done })
}

/** 단계 하나의 사건에 따로 둔 말을 이어 붙인 목록. 그 단계의 말이 실행의 사건에 이미 있으면 null 이다 */
export function useOwnWords(events, node, runId) {
  const own = useMemo(() => (indexRunEvents(events).owned.get(node) || NONE).map((at) => events[at]).filter((ev) => ev.node === node), [events, node])
  const calls = own.filter((ev) => ev.event === 'node_start' && ev.stream).map((ev) => ({ folder: ev.stream, node, iteration: ev.iteration || 1 }))
  const key = runId && calls.length ? [runId, ...calls.map((call) => call.folder)].join('\n') : null
  const kept = useRef(new Map())
  const [over, setOver] = useState(null)               // 모두 끝난 호출들의 열쇠 - 더 받을 것이 없다
  const got = useFetched(key, async () => {
    const found = kept.current
    for (const folder of [...found.keys()]) if (!calls.some((call) => call.folder === folder)) found.delete(folder)
    await Promise.all(calls.map((call) => moreOf((folder, since) => api.callStream(runId, folder, since), call, found)))
    const rows = calls.map((call) => found.get(call.folder))
    if (rows.every((row) => row.done)) setOver(key)
    return rows.flatMap((row) => row.rows)
  }, { every: over === key ? 0 : STREAM_MS }).value
  return useMemo(() => (key ? [...own, ...(got || calls.flatMap((call) => kept.current.get(call.folder)?.rows || NONE))] : null), [key, own, got])     // eslint-disable-line react-hooks/exhaustive-deps
}
