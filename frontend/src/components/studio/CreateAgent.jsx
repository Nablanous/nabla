// Agent Hub › Advanced agent setup(D699 - 명세 3.5 · 8.5 D13, 옛 Studio › Create an agent) - Agent Hub 캔버스의 한 보기다. 에이전트를 들이는 길 다섯: 이 PC 의 에이전트 ·
// 명령줄 에이전트 · API 모델 · 제공 끝점 · DeepSeek 에이전트. 제공 끝점은 하네스를 다른 벤더의 API 에 향하게 한다.
// 두 단계다(D532): 길 카드(ActionCards)를 누르면 그 길로 간다. 폼인 길(명령줄 · API · 제공 끝점)은 다음 단계에서 Back 과 함께 그 폼만 보이고, 나머지 둘은 다른 화면을 연다 -
// 이 PC 의 에이전트는 Providers(`onAgentOnPc` - 깔린 CLI 의 Sign in 이 들이기와 로그인이다), dsh 는 Studio › Agents 의 새 에이전트다(`onOpenHarness`, D769 · D880).
// 세 폼(명령줄 · API · 제공 끝점)에 적은 칸이 있으면 떠나기 전에 묻는다 - Back 은 여기서, 머리의 Studio 와 Close 는 App 이 부르는 닫기 확인(registerClose)으로.
// 폼을 저장하면 곧 등록되고 켜진다 - POST /api/registry/models 가 실행 선언을 쓰고 로스터 편이 없으면 만든다(`storage.save_model` 은 폼 저장에 꺼짐 표지를 달지 않는다).
// 사람에게 다음 단추(등록 · 켜기)를 더 누르게 하지 않는다. 그래서 길마다의 끝(폼 · 제공 끝점의 Open agent)이 모두 `finish(id)` 하나다:
// 목록을 새로 읽고 `onCreated(id)` 를 부르면 Agent Hub 가 그 에이전트를 고르고 새 줄을 잠깐 강조한다(lib/justAdded.js).
import { useEffect, useRef, useState } from 'react'
import ExternalAgentForm from '../ExternalAgentForm.jsx'
import ModelLogo from '../ModelLogo.jsx'
import { useAsk } from '../AskBox.jsx'
import EndpointPanel from '../../features/endpoints/EndpointPanel.jsx'
import ActionCards from './ActionCards.jsx'
import ActivityIndicator from '../ActivityIndicator.jsx'
import BrandMark from '../BrandMark.jsx'
import { IconArrowLeft, IconDownload, IconFork, IconPlug, IconServer, IconTerminal, IconWrench } from '../icons.jsx'
import { refreshRegistry } from '../../lib/liveData.js'

// 값은 길의 열쇠다(pc · command · http · endpoint · dsh) - 순서 그대로 카드가 선다.
// 카드에는 아이콘과 제목만 보이고 hint 는 호버 툴팁 · 화면 밖 설명이다(ActionCards)
const WAYS = [
  { value: 'pc', title: 'Agent on this computer', hint: 'Install, add and sign in to a CLI agent', icon: IconDownload },
  { value: 'command', title: 'Command-line agent', hint: 'Any CLI that takes a prompt', icon: IconTerminal },
  { value: 'http', title: 'API model', hint: 'OpenAI, Anthropic, DeepSeek, local and more', icon: IconServer },
  { value: 'endpoint', title: 'Provider endpoint', hint: "Run a CLI agent on another provider's API", icon: IconFork },
  { value: 'dsh', title: 'DeepSeek agent', hint: 'Works in Chat with your DeepSeek key', icon: IconWrench },
]

// API 폼의 제공자 타일에 붙는 그림 - 공식 마크가 있는 제공자는 그 마크, 내 PC 에서 도는 서버는 서버 선 그림, 직접 적는 주소는 플러그다. 로고 모듈은
// `import.meta.glob` 을 써서 폼 파일이 직접 불러오면 esbuild 로 폼을 묶는 시험(tests/model/test_model_registry_crud.py)이 깨진다 - 그래서 여기서 쥐여 준다.
const MARK = { openai: 'openai', anthropic: 'anthropic', deepseek: 'deepseek', xai: 'xai', openrouter: 'openrouter', local: 'ollama' }
const providerMark = (preset) => {
  if (MARK[preset]) return <ModelLogo provider={MARK[preset]} size={18} />
  if (preset === 'labs') return <BrandMark size={18} />
  return preset === 'custom_api' ? <IconPlug size={16} /> : <IconServer size={16} />
}

export default function CreateAgent({ onCreated = null, registerClose = null, onAgentOnPc = null, onOpenHarness = null }) {
  const [way, setWay] = useState(null)        // 폼 단계의 길 - null 이면 길 고르기
  const last = useRef(null)                   // 마지막에 고른 길 - Back 으로 돌아오면 그 카드에 포커스를 둔다
  const formDirty = useRef(false)             // 폼에 적은 칸이 있다(ExternalAgentForm · EndpointPanel 의 onDirtyChange)
  const [opening, setOpening] = useState(false)   // 만든 에이전트로 넘어가는 중 - 로스터를 다 읽을 때까지 몇 초 걸릴 수 있다
  const { askConfirm, askEl } = useAsk()
  const keepForm = async (what, force = false) => (!formDirty.current && !force) || askConfirm('You have unsaved changes.', {
    hint: `Discard them and ${what}?`, confirmLabel: 'Discard', danger: true })
  useEffect(() => { registerClose?.((force = false) => keepForm('leave', force)); return () => registerClose?.(null) })
  const finish = async (id) => {
    formDirty.current = false                 // 저장을 마쳤다 - Studio 를 닫는 확인이 묻지 않게
    setOpening(!!id)
    try { await refreshRegistry(true) } catch { /* 목록은 다음 읽기가 채운다 */ }
    try { if (id && onCreated) await onCreated(id) } finally { setOpening(false) }
  }
  const doors = { pc: onAgentOnPc, dsh: onOpenHarness }      // 이 화면 밖으로 가는 길 - 갈 곳이 없으면 카드도 없다
  const choose = (value) => {
    last.current = value
    if (doors[value]) doors[value]()
    else setWay(value)
  }
  const back = async () => {
    if (!(await keepForm('go back'))) return
    formDirty.current = false
    setWay(null)
  }
  const current = WAYS.find((w) => w.value === way) || null
  return (
    <div className="h-full overflow-y-auto" data-testid="create-agent" data-step={current ? 'form' : 'way'}>
      <div className="max-w-[760px] mx-auto p-6 space-y-4">
        {current ? (<>
          <div className="flex items-center gap-2">
            {/* 다음 단계의 첫 포커스 - 카드가 사라져 포커스가 body 로 떨어지지 않게 */}
            <button type="button" onClick={back} className="btn-ghost -ml-[10px]" data-testid="create-back" autoFocus>
              <IconArrowLeft size={14} /> Back
            </button>
            <h2 className="text-base font-medium text-ink" data-testid="create-way-title">{current.title}</h2>
            {opening && <ActivityIndicator label="Opening the agent" className="ml-auto text-sm text-dim" />}
          </div>
          {way === 'command' && <ExternalAgentForm kind="cli" onSaved={(saved) => finish(saved?.id)}
            onDirtyChange={(d) => { formDirty.current = d }} />}
          {way === 'http' && <ExternalAgentForm kind="http" onSaved={(saved) => finish(saved?.id)} providerMark={providerMark}
            onDirtyChange={(d) => { formDirty.current = d }} />}
          {way === 'endpoint' && <EndpointPanel onChanged={() => { refreshRegistry(true).catch(() => {}) }} onOpen={finish}
            onDirtyChange={(d) => { formDirty.current = d }} />}
        </>) : (
          <ActionCards label="How to create the agent" options={WAYS.filter((w) => !(w.value in doors) || doors[w.value])} onChoose={choose} testIdPrefix="create-way" focusValue={last.current} />
        )}
      </div>
      {askEl}
    </div>
  )
}
