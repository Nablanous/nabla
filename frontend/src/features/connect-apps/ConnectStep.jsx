import { useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import TerminalView from '../../components/TerminalView.jsx'
import { Button, Modal, ModalActions, ModalHeader } from '../../components/ui/index.js'
import AppLogo from '../marketplace/AppLogo.jsx'
import { appsErrorLine } from '../marketplace/catalogView.js'
import KeyDialog from '../marketplace/connect/KeyDialog.jsx'
import { useSignIn } from '../marketplace/connect/SignInFlow.jsx'
import { approveRequest, signInFor } from '../marketplace/connect/useAppRequests.js'
import NativeAddDialog from '../marketplace/NativeAddDialog.jsx'
import { signInResult } from './connectionsModel.js'

const CONNECTING = <ActivityIndicator label="Connecting…" />
const IN_BROWSER = <ActivityIndicator label="Continue in your browser" />

function StepDialog({ app, line, actions, onClose, children, ...modal }) {
  return (
    <Modal onClose={onClose} label={app.name} size="sm" padded {...modal}>
      <ModalHeader title={<span className="flex items-center gap-2.5"><AppLogo id={app.id} name={app.name} size={24} />{line}</span>} onClose={onClose} />
      {children}
      <ModalActions>{actions}</ModalActions>
    </Modal>
  )
}

function Details({ children, ...rest }) {
  return (
    <details className="text-xs text-mut" {...rest}>
      <summary className="cursor-pointer select-none hover:text-ink">Details</summary>
      {children}
    </details>
  )
}

function SignInStep({ app, agent, done }) {
  const signIn = useSignIn({ agentId: agent.id, appId: app.id, start: () => signInFor(agent.id, app.id), resume: approveRequest })
  const { begin, flow, error, tired, request } = signIn
  useEffect(() => { begin() }, [begin])
  useEffect(() => {
    const result = signInResult({ error, tired, request }, app)
    if (result) done(result)
  }, [error, tired, request, app, done])
  if (!flow || flow.kind === 'oauth') {
    return (
      <StepDialog app={app} line={flow ? IN_BROWSER : CONNECTING} onClose={() => done()} actions={(
        <>
          <Button size="lg" onClick={() => done()}>Cancel</Button>
          {flow && <Button size="lg" onClick={signIn.openPage}>Open browser</Button>}
        </>
      )} />
    )
  }
  return (
    <KeyDialog key={flow.kind} kind={flow.kind} appName={app.name} agentName={agent.name} hint={app.needs}
      onSubmit={flow.kind === 'client' ? signIn.saveClient : signIn.saveKey} onClose={() => done()} />
  )
}

function AddStep({ app, agent, view, done }) {
  const add = async (options) => {
    try {
      done(await api.apps.native.add(agent.id, app.id, options))
      return ''
    } catch (e) {
      return appsErrorLine(e, `add ${app.name}`)
    }
  }
  return (
    <NativeAddDialog app={app} native={view.apps.get(app.id)} agentName={agent.name} route={view.route} onClose={() => done()} onAdd={add} />
  )
}

// 접힌 터미널은 화면 밖에 제 크기로 둔다 - 숨긴 채 연 xterm 은 글자 크기를 0 으로 잰다
const FOLDED = 'fixed -left-[10000px] top-0 h-[360px] w-[780px]'
const UNFOLDED = 'mt-2 h-[260px] overflow-hidden rounded-lg bg-term'

/** `asks` - 명령이 터미널에서 묻는다 */
function TerminalStep({ app, start, asks, done }) {
  const [shown, setShown] = useState(asks)
  const session = useRef(null)
  const close = () => done()
  const onState = (state) => {
    if (state === 'exited') {
      api.closeTerminal(session.current.id).catch(() => {})
      done({ exitCode: session.current.exit_code })
    } else if (state === 'error' || state === 'disconnected') done({ exitCode: -1 })
  }
  return (
    <StepDialog app={app} line={asks ? 'Answer the questions below' : IN_BROWSER} size={shown ? 'md' : 'sm'} closeOnBackdrop={false}
      escapeWhen={() => !document.activeElement?.closest('.xterm')} onClose={close} actions={<Button size="lg" onClick={close}>Cancel</Button>}>
      <Details open={shown} onToggle={(e) => setShown(e.currentTarget.open)} />
      <div className={`flex flex-col ${shown ? UNFOLDED : FOLDED}`} inert={!shown}>
        <TerminalView className="flex-1" syncSize open={{ start }} onInfo={(info) => { session.current = info }} onState={onState} />
      </div>
    </StepDialog>
  )
}

function NoteStep({ app, agent, note, done }) {
  const close = () => done()
  return (
    <StepDialog app={app} line={`Sign in to ${app.name} in ${agent.name}`} onClose={close} actions={<Button size="lg" onClick={close}>OK</Button>}>
      <Details><p className="mt-1">{note}</p></Details>
    </StepDialog>
  )
}

const STEPS = { 'sign-in': SignInStep, add: AddStep, terminal: TerminalStep, note: NoteStep }

export default function ConnectStep({ kind, ...props }) {
  const Step = STEPS[kind]
  return <Step {...props} />
}
