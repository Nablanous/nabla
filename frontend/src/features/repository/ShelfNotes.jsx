// 목록 위에 서는 번들의 알림 둘(D611) - 놓지 못한 까닭(닫을 수 있다)과 번들을 읽지 못했다는 것
import IconButton from '../../components/IconButton.jsx'
import StudioError from '../../components/studio/StudioError.jsx'
import { IconX } from '../../components/icons.jsx'

export default function ShelfNotes({ shelf, testId }) {
  return (
    <>
      {shelf.problem && (
        <div className="flex items-start px-1 pb-2" data-testid="bundle-place-error">
          <StudioError error={shelf.problem} className="flex-1" />
          <IconButton label="Dismiss" icon={IconX} onClick={shelf.clearProblem} />
        </div>
      )}
      <StudioError error={shelf.error} onRetry={shelf.retry} className="px-2 pb-2" testId={testId} />
    </>
  )
}
