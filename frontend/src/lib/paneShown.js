// 이 자리가 지금 사람 앞에 있는가(D703). 화면은 숨긴 하위 화면을 언마운트하지 않고 숨긴 채 남긴다 - App 의 탭 pane 과 Studio(`App.jsx` 의 `Held`),
// Settings 의 지나간 절(`SettingsPane`), 좁은 창에서 한 칸만 보이는 `SplitView` 의 다른 칸, Studio 의 다른 보기, Agent Hub 의 숨긴 Teams 칸,
// 접어도 몸을 남기는 도구 묶음(`ToolGroup`), Chat 옆의 앱 칸 층(`BrowserChat`).
// 그 자리들이 `Shown` 으로 감싸 숨었거나 Settings 칸이 덮은 동안 false 를 알린다. 가린 글(`components/PrivateText.jsx`)이 이 값으로 드러냄을 거둔다 -
// 안 그러면 드러낸 메일이 숨은 DOM 에 남고 돌아오면 눈 단추 없이 드러난 채다. 접는 묶음(`<details>`)은 드러낸 쪽이 `useCloseOnFold` 로 스스로 듣는다.
// Provider 밖(Settings 칸 자체 · 레일 팝오버)은 기본값 true 다.
import { createContext, createElement, useContext, useEffect } from 'react'
import { flushSync } from 'react-dom'

export const PaneShown = createContext(true)

/** 안쪽을 숨긴 채 남기는 자리가 감싼다 - `when` 이 거짓이거나 바깥이 이미 숨었으면 안쪽은 숨은 것이다 */
export function Shown({ when, children }) {
  const outer = useContext(PaneShown)
  return createElement(PaneShown.Provider, { value: outer && !!when }, children)
}

/** 드러낸 동안(`open`) `ref` 요소의 조상 `<details>` 가 접히면 `close()` 를 부른다(가린 글 · 메일이 들 수 있는 입력칸 `PrivateInput`).
 *  접힘은 React 상태가 아니고 `toggle` 사건은 다음 작업으로 늦게 와 그 사이에 DOM 을 읽을 수 있다 - `open` 속성을 지켜보다 접은 그 작업 끝(마이크로태스크)에
 *  동기로 다시 그린다. `close` 는 바뀌지 않는 함수여야 한다(useCallback) */
export function useCloseOnFold(ref, open, close) {
  useEffect(() => {
    if (!open) return undefined
    const folds = []
    for (let el = ref.current?.parentElement; el; el = el.parentElement) if (el.tagName === 'DETAILS') folds.push(el)
    if (!folds.length) return undefined
    const watch = new MutationObserver(() => { if (folds.some((fold) => !fold.open)) flushSync(close) })
    folds.forEach((fold) => watch.observe(fold, { attributes: true, attributeFilter: ['open'] }))
    return () => watch.disconnect()
  }, [ref, open, close])
}
