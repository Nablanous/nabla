// 브라우저에서 Nabla 로그인을 마치기를 기다리는 한 줄(D780) - 팀에 들어가기 · 다시 로그인 · 초대 · webhook Routine 이 함께 쓴다. `account` 는 useDeviceLink 의 것이다.
import Button from '../../components/ui/Button.jsx'

export default function SignInWait({ account }) {
  return (
    <div role="status" className="flex flex-wrap items-center justify-center gap-2 text-sm text-mut" data-testid="team-sign-in-waiting">
      <span>Finish signing in in your browser.</span>
      <span className="flex items-center gap-2">
        <Button size="sm" onClick={account.reopen}>Open page</Button>
        <Button variant="ghost" size="sm" onClick={account.cancel}>Cancel</Button>
      </span>
    </div>
  )
}
