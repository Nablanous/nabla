// 첫 실행의 마지막 물음 - 어느 폴더에서 일하는가. 고르지 않아도 된다(Chat 은 프로젝트 없이도 돈다).
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api.js'
import ActivityIndicator from '../../components/ActivityIndicator.jsx'
import FolderPicker, { folderName } from '../../components/FolderPicker.jsx'
import { Button, ErrorState } from '../../components/ui/index.js'
import { dismissProjectJob, refreshProjects, trackProjectJob, useProjectJobs } from '../../lib/liveData.js'
import { clonePath, jobLines } from '../../lib/projects.js'
import { StepRow } from './DevicesStep.jsx'

/** `project` 는 고른 프로젝트 `{project_id, name, path}` 또는 null. `onAdding(busy)` - 더하는 동안 창의 끝내는 단추가 기다린다(닫으면 고른 것을 열 수 없다) */
export default function ProjectStep({ project, onProject, onAdding }) {
  const [picking, setPicking] = useState(false)
  const [folder, setFolder] = useState('')        // 더하는 중이거나 더하지 못한 폴더
  const [jobId, setJobId] = useState(null)
  const [error, setError] = useState('')
  const jobs = useProjectJobs()
  const job = jobId ? jobs.find((row) => row.job_id === jobId) || null : null
  const live = useRef(true)
  useEffect(() => { live.current = true; return () => { live.current = false } }, [])

  const added = async (row, path) => {
    const listed = await refreshProjects(true).catch(() => null)
    if (!live.current) return
    const found = listed?.projects?.find((entry) => entry?.project_id === row.project_id)
    setFolder('')
    onProject({ project_id: row.project_id, name: found?.name || row.name || folderName(path), path: row.path || clonePath(found) || path })
  }
  const add = async (path) => {
    setPicking(false)
    if (!path) return
    setFolder(path)
    setError('')
    onProject(null)
    try {
      const answer = await api.addProject({ source: 'local', path })
      if (!live.current) return
      if (answer?.job_id) {
        trackProjectJob(answer, folderName(path), { waitForLocal: true })
        setJobId(answer.job_id)
      } else if (answer?.project_id) await added(answer, path)
      else setError("Couldn't add this folder")
    } catch (err) {
      if (live.current) setError(err.message)
    }
  }
  useEffect(() => {
    if (!job || job.state === 'running' || job.state === 'cancelling') return
    setJobId(null)
    dismissProjectJob(job.job_id)
    if (job.state === 'done' && (job.project || job.project_id)) added(job.project || { project_id: job.project_id }, folder)
    else setError(jobLines(job).failed || "Couldn't add this folder")
  }, [job?.state])  // eslint-disable-line react-hooks/exhaustive-deps

  const busy = Boolean(folder) && !error
  useEffect(() => { onAdding(busy) }, [busy, onAdding])
  return (
    <div className="space-y-3" data-testid="first-run-project">
      <StepRow title={project ? <span dir="auto">{project.name}</span> : 'Pick a folder to work in'} testId="first-run-project-row">
        {busy ? <ActivityIndicator label={`Adding ${folderName(folder)}`} live className="text-sm text-dim" />
          : <Button size="sm" onClick={() => setPicking(true)} data-testid="first-run-project-pick">{project ? 'Change' : 'Choose folder'}</Button>}
      </StepRow>
      {error && <ErrorState title="Couldn't add this folder" detail={error} onRetry={() => add(folder)} testId="first-run-project-error" />}
      {picking && createPortal(
        <FolderPicker value={folder} title="Choose a project folder" hint="It has to be a git repository." allowScratch={false} onSelect={add} onClose={() => setPicking(false)} />,
        document.body)}
    </div>
  )
}
