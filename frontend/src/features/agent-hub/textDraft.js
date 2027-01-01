// 서버의 글 한 편을 판(`version`)과 함께 고치는 편집 상태 — TextFileEditor 의 상태 모델이다(에이전트 시스템 프롬프트 · 스킬 원문 · Del 의 지시문 · 스킬).
//   phase  'loading'(첫 읽기 중) | 'ready' | 'failed'(첫 읽기 실패)
//   doc    서버가 준 마지막 판 {text, version, editable, reason, limit, …} — 저장의 기준이다
//   draft  칸의 글
//   saving 저장이 도는 중 · saved 방금 저장했다(다시 고치면 걷힌다) · error `studioError` 의 답(kind 가 conflict 면 Reload 가 선다)
// 다시 읽기(`loaded`)는 고친 글을 버리고 새 판으로 바꾼다 - 409 뒤의 Reload 가 그 뜻이다.
export const initialDraft = { phase: 'loading', doc: null, draft: '', saving: false, saved: false, error: null }

export function draftReducer(state, action) {
  switch (action.type) {
    case 'loaded':
      return { phase: 'ready', doc: action.doc, draft: action.doc.text, saving: false, saved: false, error: null }
    case 'sync':
      if (!state.doc) return { phase: 'ready', doc: action.doc, draft: action.doc.text, saving: false, saved: false, error: null }
      // 이미 고친 글이 있으면 쓴 글을 남기고 기준 판만 갈아 끼운다
      return {
        ...state,
        phase: 'ready',
        doc: action.doc,
        draft: state.draft === state.doc.text ? action.doc.text : state.draft,
      }
    case 'loadFailed':
      return state.doc
        ? { ...state, error: action.problem }
        : { ...initialDraft, phase: 'failed', error: action.problem }
    case 'edit':
      return { ...state, draft: action.text, saved: false }
    case 'revert':
      return { ...state, draft: state.doc.text, saved: false, error: null }
    case 'saving':
      return { ...state, saving: true, saved: false, error: null }
    case 'saved':
      // 저장이 도는 사이 더 고친 글은 남긴다. 보낸 글 그대로면 서버가 맞춘 글(줄바꿈 등)로 바꿔 깨끗한 상태가 된다
      return { ...state, doc: action.doc, draft: state.draft === action.sent ? action.doc.text : state.draft, saving: false, saved: true }
    case 'refused':
      return { ...state, saving: false, error: action.problem }
    default:
      return state
  }
}

export const isDirty = (state) => Boolean(state.doc?.editable) && state.draft !== state.doc.text
