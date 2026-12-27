// 이 창이 띄운 더하기 · 받기 · 만들기(D224 · D766) - 방 목록 위에 서는 줄이다. 도는 일은 이름과 지금 단계, 멈추기 단추이고, 실패와 멈춤은 까닭과 `Dismiss` 다. 끝난 일은 줄이 없다
// (그 프로젝트가 목록에 선다). 실패 · 멈춤 뒤 서버가 그 일이 만든 폴더를 어떻게 했는지 말했으면(`cleanup`) 접어 둔다(D736).
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import IconButton from '../../components/IconButton.jsx'
import Notice from '../../components/Notice.jsx'
import { IconStop } from '../../components/icons.jsx'
import ErrorState from '../../components/ui/ErrorState.jsx'
import { cancelProjectJob, dismissProjectJob } from '../../lib/liveData.js'
import { jobLabel, jobLines } from '../../lib/projects.js'

function Job({ job }) {
  const { running, stopped, failed } = jobLines(job)
  const stopping = job.state === 'cancelling'
  return (
    <div data-testid="workspace-job" data-job-id={job.job_id} data-state={job.state}>
      {job.state === 'running' || stopping ? (
        <div className="room-job">
          <span className="min-w-0 flex-1">
            <span className="block truncate text-ink" title={running}>{running}</span>
            <ActivityIndicator label={jobLabel(job)} className="text-xs text-mut" />
          </span>
          <IconButton label="Stop" icon={IconStop} size="md" title="Stop this job and remove what it created" disabled={stopping} aria-busy={stopping || undefined} onClick={() => cancelProjectJob(job.job_id)} />
        </div>
      ) : (
        <Notice tone={job.state === 'failed' ? 'err' : 'info'} surface="plain" className="room-note" title={job.state === 'failed' ? failed : stopped} onClose={() => dismissProjectJob(job.job_id)}>{job.cleanup}</Notice>
      )}
      {job.notice && <ErrorState className="room-note" title="Couldn't stop" detail={job.notice} />}
    </div>
  )
}

export default function ProjectJobs({ jobs }) {
  const rows = jobs.filter((job) => job.state !== 'done')
  return rows.length > 0 && <div data-testid="workspace-jobs">{rows.map((job) => <Job key={job.job_id} job={job} />)}</div>
}
