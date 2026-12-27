// Studio › Skills(D698 - 옛 Repository 탭, D157 · D177 · D179 · D611). 사이드바는 머리 한 줄(보기 고르기 Skills · Evals · Bundles 와 `+` · ⋯)과 고른 보기의 찾기 · 목록이고(D769),
// 캔버스는 그 보기의 상세 · 편집기다. Bundles 는 번들 길이 열린 세션에만 선다. 목록과 ⋯ 는 각 보기(Skills.jsx · Evals.jsx · Bundles.jsx)가 그리고 사이드바의
// 자리(`listTarget` · `headerTarget`)로 옮겨 그린다 - 고름 · 찾기 · 편집 중인 글은 보기 안에 그대로 있다. 보기는 한 번 연 뒤 숨겨 둔다(돌아와도 상태가 남는다).
// 주인은 Studio 안에서(BuilderStudio), 멤버는 레일의 Skills 탭에서 같은 화면을 연다(D698 D6 - 길의 거름이 닫은 손잡이는 각 보기가 그리지 않는다).
// `request` - `{ kind: 'skills' | 'evals' | 'bundles', id, nonce }` - 그 보기로 가서 그 항목을 고른다(Agent Hub 의 번들 연결이 여는 길). 스펙이 `aside` · `main` 을
// 전역으로 찾으므로 이 화면은 그 둘을 그리지 않는다. 좁은 창의 뒤로(`onBack`)는 각 상세가 제 머리 띠에 세운다.
import { useContext, useEffect, useRef, useState } from 'react'
import SplitView, { useSplitBack } from '../../components/layout/SplitView.jsx'
import SegTabs from '../../components/SegTabs.jsx'
import IconButton from '../../components/IconButton.jsx'
import { useAsk } from '../../components/AskBox.jsx'
import { IconPlus } from '../../components/icons.jsx'
import { Shown } from '../../lib/paneShown.js'
import { readStored, writeStored } from '../../lib/storage.js'
import { useRouteOpen } from '../../lib/useRouteOpen.js'
import { DirtyScope, createDirtyScope } from '../../lib/useDirtyGuard.js'
import { useLiveBundles, useLiveEvals, useLiveRegistry, useLiveSkills } from '../../lib/liveData.js'
import { onlySkills } from '../../lib/skills.js'
import Skills from './Skills.jsx'
import Evals from './Evals.jsx'
import Bundles from './Bundles.jsx'
import { RepositoryNavigation } from './navigation.js'

const KIND_KEY = 'nabla.repository.kind'
const ROWS = [
  { id: 'skills', label: 'Skills', one: 'skill', make: 'New skill' },
  { id: 'evals', label: 'Evals', one: 'eval', make: 'New eval' },
  { id: 'bundles', label: 'Bundles', one: 'bundle', make: 'New bundle' },
]
const NOBODY = []

export default function Repository({ active = true, request = null, onRequestConsumed = null, onNavigate = null, roster: given = null }) {
  const registry = useLiveRegistry()
  const roster = given || registry.roster || NOBODY
  // 번들은 PC 주인의 것이다(설치 · 켜기 · 내보내기와 목록) - 그 길이 닫힌 세션(이 PC 에서 앱을 연 멤버)에는 Bundles 줄이 없다. 고른 값은 그대로 둔다
  const bundlesOpen = useRouteOpen('GET', '/api/repository-bundles')
  const [chosen, setChosen] = useState(() => { const v = readStored(KIND_KEY); return ROWS.some((r) => r.id === v) ? v : 'skills' })
  const view = chosen === 'bundles' && !bundlesOpen ? 'skills' : chosen
  const [seen, setSeen] = useState(() => ({ [view]: true }))
  const [focus, setFocus] = useState(null)        // 연 요청의 항목 - `{ kind, id, nonce }`
  const [listEl, setListEl] = useState(null)
  const [headEl, setHeadEl] = useState(null)
  const [pane, setPane] = useState('list')        // 좁은 창에서 보이는 칸
  const onBack = useSplitBack(setPane)
  // 사이드바 머리의 `+` - 고른 보기의 새 항목을 캔버스에 여는 하나뿐인 만들기 단추다(좁은 창은 목록만 보여도 거기 있다)
  const [fresh, setFresh] = useState({ skills: 0, evals: 0, bundles: 0 })
  const [discarded, setDiscarded] = useState({ skills: 0, evals: 0, bundles: 0 })
  const parentScope = useContext(DirtyScope)
  const [scopes] = useState(() => ({
    skills: createDirtyScope(parentScope),
    evals: createDirtyScope(parentScope),
    bundles: createDirtyScope(parentScope),
  }))
  const { askConfirm, askEl, dismiss } = useAsk()
  const viewRef = useRef(view)
  viewRef.current = view
  const onRequestConsumedRef = useRef(onRequestConsumed)
  onRequestConsumedRef.current = onRequestConsumed
  const writable = {
    skills: useRouteOpen('POST', '/api/skills'),
    evals: useRouteOpen('POST', '/api/evals'),
    bundles: useRouteOpen('POST', '/api/repository-bundles'),
  }
  const skills = useLiveSkills(active)
  const evals = useLiveEvals(active)
  const bundles = useLiveBundles(active && bundlesOpen)
  const counts = { skills: onlySkills(skills.skills)?.length, evals: evals.rows?.length, bundles: bundles.rows?.length }

  const show = (id) => {
    setChosen(id)
    setSeen((s) => (s[id] ? s : { ...s, [id]: true }))
    writeStored(KIND_KEY, id)
  }
  const confirmKinds = async (kinds) => {
    if (!kinds.some((k) => scopes[k]?.dirty())) return true
    return Boolean(await askConfirm('Discard unsaved changes?', { confirmLabel: 'Discard', danger: true }))
  }
  const confirmLeave = (kind = view) => confirmKinds([kind])
  useEffect(() => {
    if (!request?.kind) return undefined
    const target = request.kind
    const from = viewRef.current
    const checkKinds = from !== target
      ? (request.id ? [from, target] : [from])
      : (request.id ? [target] : [])
    const apply = () => {
      show(target)
      if (request.id) {
        setFocus(request)
        setPane('detail')
      } else if (from !== target) {
        setPane('list')
      }
      onRequestConsumedRef.current?.(request)
    }
    if (!checkKinds.some((k) => scopes[k]?.dirty())) {
      apply()
      return undefined
    }
    let stale = false
    let prompting = true
    ;(async () => {
      const ok = await confirmKinds(checkKinds)
      prompting = false
      if (stale) return
      if (!ok) {
        if (scopes[from]?.dirty()) setPane('detail')
        onRequestConsumedRef.current?.(request)
        return
      }
      if (from !== target && scopes[from]?.dirty()) {
        setDiscarded((d) => ({ ...d, [from]: d[from] + 1 }))
      }
      apply()
    })()
    return () => {
      stale = true
      if (prompting) dismiss()
    }
  }, [request])  // eslint-disable-line react-hooks/exhaustive-deps

  const openDetail = () => setPane('detail')
  const returnToList = () => setPane('list')
  const pick = (id) => (focus?.kind === id ? focus.id : null)
  const pickNonce = (id) => (focus?.kind === id ? focus.nonce : 0)
  const current = ROWS.find((r) => r.id === view)
  const startNew = async () => {
    if (!(await confirmLeave(view))) return
    setFresh((n) => ({ ...n, [view]: n[view] + 1 }))
    setPane('detail')
  }

  // 머리의 차례는 보기 고르기 · `+` · 고른 보기가 옮겨 그리는 칸(⋯ 또는 멤버의 Read only)이다
  const nav = (
    <>
      <div className="split-nav-header">
        <h2 className="sr-only">Skills</h2>
        <SegTabs size="sm" label="Show" value={view} onChange={(id) => { show(id); setPane('list') }}
          options={ROWS.filter((r) => r.id !== 'bundles' || bundlesOpen).map((r) => ({ value: r.id, label: r.label, title: counts[r.id] ? `${counts[r.id]} ${counts[r.id] === 1 ? r.one : r.label.toLowerCase()}` : undefined, testId: `repository-view-${r.id}` }))} />
        <span className="flex-1" />
        {writable[view] && <IconButton label={current.make} icon={IconPlus} size="md" onClick={startNew} data-testid="repository-new" />}
        <span ref={setHeadEl} className="contents" />
      </div>
      <div ref={setListEl} className="contents" data-testid="repository-list" />
    </>
  )
  // 고른 보기의 표지(`skills-tab` · `evals-tab` · `bundles-tab`)는 사이드바와 캔버스를 함께 감싼 칸에 단다 - 목록은 사이드바로 portal 해서 보기의 뿌리 밖에 선다
  return (
    <RepositoryNavigation.Provider value={onNavigate}>
      <div className="h-full" data-testid="repository-tab">
        <div className="h-full" data-testid={`${view}-tab`}>
          <SplitView underHead nav={nav} navLabel="Skills" pane={pane}>
            {seen.skills && (
              <div className={view === 'skills' ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}>
                <DirtyScope.Provider value={scopes.skills}><Shown when={view === 'skills'}>
                  <Skills active={active && view === 'skills'} roster={roster} onBack={onBack} listTarget={view === 'skills' ? listEl : null} headerTarget={view === 'skills' ? headEl : null} selectedItem={pick('skills')} selectedNonce={pickNonce('skills')} newNonce={fresh.skills} resetNonce={discarded.skills}
                    confirmLeave={() => confirmLeave('skills')} onOpenDetail={openDetail} onReturnToList={returnToList} />
                </Shown></DirtyScope.Provider>
              </div>
            )}
            {seen.evals && (
              <div className={view === 'evals' ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}>
                <DirtyScope.Provider value={scopes.evals}><Shown when={view === 'evals'}>
                  <Evals active={active && view === 'evals'} roster={roster} onBack={onBack} listTarget={view === 'evals' ? listEl : null} headerTarget={view === 'evals' ? headEl : null} selectedItem={pick('evals')} selectedNonce={pickNonce('evals')} newNonce={fresh.evals} resetNonce={discarded.evals}
                    confirmLeave={() => confirmLeave('evals')} onOpenDetail={openDetail} onReturnToList={returnToList} />
                </Shown></DirtyScope.Provider>
              </div>
            )}
            {seen.bundles && bundlesOpen && (
              <div className={view === 'bundles' ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}>
                <DirtyScope.Provider value={scopes.bundles}><Shown when={view === 'bundles'}>
                  <Bundles active={active && view === 'bundles'} roster={roster} onBack={onBack} listTarget={view === 'bundles' ? listEl : null} headerTarget={view === 'bundles' ? headEl : null}
                    initialBundle={focus?.kind === 'bundles' ? focus : null} newNonce={fresh.bundles} resetNonce={discarded.bundles}
                    confirmLeave={() => confirmLeave('bundles')} onOpenDetail={openDetail} onReturnToList={returnToList} />
                </Shown></DirtyScope.Provider>
              </div>
            )}
          </SplitView>
        </div>
        {askEl}
      </div>
    </RepositoryNavigation.Provider>
  )
}
