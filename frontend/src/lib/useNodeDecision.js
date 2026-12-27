// 사람 노드·승인 게이트의 승인·거절 — 결정 한 번의 상태(진행 중·오류)를 한 곳에서(D118 R9).
// 옛 판은 Build 의 승인 띠(ApprovalsBar)와 노드 패널의 승인 상자(ApproveBox)가 같은 호출을 따로 적었다.
// 상태는 서버 이벤트로만 바뀐다 — 여기는 요청만 보내고, 화면이 앞서가지 않는다.
import { useState, useSyncExternalStore } from 'react'
import { api } from '../api.js'
import { refreshActivity } from './liveData.js'

// 한 노드의 결정은 한 번에 하나만 보낸다(D574). 같은 대기의 승인 칸이 여러 화면(승인 띠 · 인스펙터 · 업무 상세 · 대화 보기)에 함께 뜨므로,
// 보내는 동안의 결정을 run · 노드 열쇠로 모듈 한 곳에 두고 그 노드의 모든 칸을 잠근다. 응답이 오면 지운다. "보낸 뒤" 까지 잠그지 않는 것은
// 같은 노드에 이어 오는 질문(엣지 게이트 둘, 거절 뒤 다시 묻기)을 막지 않기 위해서다 - 서버가 질문마다 첫 답만 받고 결정이 실은 질문의
// id(`ask_id`)로 지나간 질문의 답을 거절하므로(D575), 응답 직후의 틈에 다시 눌러도 409 로 끝나고 그 문구가 보낸 칸에 뜬다.
const sending = new Map()   // 열쇠 → 'approve' | 'reject'
const listeners = new Set()

const keyOf = (runId, node) => `${runId}\u0000${node}`
const emit = () => { for (const fn of listeners) fn() }
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }

// 이 노드에 지금 보내는 중인 결정('approve' | 'reject' | null) - 어느 칸에서 눌렀든 같은 값이다
export function useSendingDecision(runId, node) {
  const key = keyOf(runId, node)
  return useSyncExternalStore(subscribe, () => sending.get(key) ?? null)
}

export function useNodeDecision(runId) {
  const [busy, setBusy] = useState(null)   // {node, kind} | null — 도구 승인(decideApproval)만 쓴다
  const [err, setErr] = useState(null)
  // 보냈으면 true. runId 가 없거나(아직 부착 전) 이 노드의 결정이 이미 가는 중이면 요청 없이 false.
  // askId 는 답하는 질문의 id 다 - 서버는 지나간 질문에 온 답과 이미 답을 받은 질문의 두 번째 결정을 409 로 거절한다(D575).
  const decide = async (node, kind, note = '', askId = null, action = null) => {
    if (!runId) return false
    const key = keyOf(runId, node)
    if (sending.has(key)) return false
    sending.set(key, action || kind); emit(); setErr(null)
    try {
      if (kind === 'approve') await api.approveNode(runId, node, note, askId, action)
      else await api.rejectNode(runId, node, note, askId, action)
      return true
    } catch (e) { setErr(e.message); return false }
    finally { sending.delete(key); emit() }
  }
  const decideApproval = async (id, kind) => {
    setBusy({ node: id, kind }); setErr(null)
    try {
      const result = kind === 'allow' ? await api.allowAction(id) : await api.denyAction(id)
      refreshActivity()
      return result
    } catch (e) { setErr(e.message); return null }
    finally { setBusy(null) }
  }
  return { decide, decideApproval, busy, err }
}

// 버튼 글 — 보내는 중인 쪽만 진행형이다
export function decisionLabel(kindSending, kind) {
  if (kindSending !== kind) return kind === 'approve' ? 'Approve' : 'Reject'
  return kind === 'approve' ? 'Approving…' : 'Rejecting…'
}
