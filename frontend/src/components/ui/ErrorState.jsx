// 오류 상태(D723 · D736) - 읽기나 저장이 실패한 자리. 빨간 한 줄과 `Retry` 뿐이고 나머지는 접힌다.
//   · title - 무엇이 안 됐나 한 줄. detail - 서버 원문(한 줄이 다 말하지 못한 것만 `Details` 안에 선다). onRetry - 다시 하기. action - 다시 하기로 풀리지 않을 때 그 자리에 설 동작
//   · short - 목록의 줄에 선다. 보이는 것은 제목과 `Try again` 뿐이고 원문은 제목을 눌러야 펴진다
//   · page - 화면 전체가 이 오류일 때 그 줄을 가운데에 세운다. below - 그 화면에서 갈 수 있는 다른 곳(줄 아래). surface - Notice 의 자리(기본 plain)
import Notice from '../Notice.jsx'
import { detailsOf } from './ErrorDetails.jsx'
import { plainErrorLine } from '../../lib/plainText.js'

export default function ErrorState({ title, detail = '', onRetry = null, action = null, short = false, page = false, below = null, surface = 'plain', testId, className = '' }) {
  const heading = short && typeof title === 'string' ? plainErrorLine(title) : title
  const more = short ? detailsOf(detail || (typeof title === 'string' ? title : ''), heading) : null
  const shortTitle = more && (
    <details>
      <summary className="cursor-pointer list-none hover:underline [&::-webkit-details-marker]:hidden">{heading}</summary>
      <div className="notice-detail">{more}</div>
    </details>
  )
  const line = (
    <Notice tone="err" surface={surface} title={short ? (shortTitle || heading) : title} detail={short ? '' : detail} testId={testId} className={className}
      action={action || (onRetry && { label: short ? 'Try again' : 'Retry', onClick: onRetry, testId: testId && `${testId}-retry` })} />
  )
  return page ? <div className="flex h-full flex-col items-center justify-center gap-2 p-8"><div className="min-w-[min(20rem,100%)] max-w-md">{line}</div>{below}</div> : line
}
