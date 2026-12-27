// 프로젝트의 설정 칸(D669 · D704 · D766) - 방의 ⋯ 이 옆 칸에 연다. 등록부에 저장하는 것은 이름, 소개(사람이 읽는 글이다 - 에이전트의 프롬프트에 넣지 않는다), 기본 브랜치,
// 자율 단계(`autonomy.stage` N0~N4)와 일시정지(`autonomy.paused`), GitHub status 다. 고친 칸만 보낸다(`settingsChanges`). 아래에는 이 프로젝트의 팀 Routine 이 선다.
import { useId, useState } from 'react'
import { api } from '../../api.js'
import Switch, { submitOnEnter } from '../../components/Switch.jsx'
import { STAGE_NAMES, isGithubProject, projectNameProblem, settingsChanges } from '../../lib/projects.js'
import ProjectRoutines from './ProjectRoutines.jsx'
import { BRIEF_MAX } from './projectBrief.js'

const STAGES = Object.entries(STAGE_NAMES)
const text = (value) => (typeof value === 'string' ? value : '')

function Field({ id, label, hint = '', children }) {
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-mut">{label}</label>
      {children}
      {hint && <p id={`${id}-hint`} className="mt-1 text-xs text-dim">{hint}</p>}
    </div>
  )
}

function Toggle({ label, title, checked, locked, onChange, testId }) {
  return (
    <label className="flex w-fit cursor-pointer select-none items-center gap-2 text-sm text-ink" title={title}>
      <Switch checked={checked} aria-disabled={locked || undefined} onKeyDown={submitOnEnter} testId={testId} onChange={(on) => { if (!locked) onChange(on) }} />
      {label}
    </label>
  )
}

/** `hiding` 이면(그 프로젝트의 숨기기가 답을 기다린다) 칸과 Save 가 잠긴다 */
export default function ProjectSettings({ project, onSaved, hiding = false, onOpenAutomations = null }) {
  const uid = useId()
  const [base, setBase] = useState(project)
  const [name, setName] = useState(text(base.name))
  const [brief, setBrief] = useState(text(base.brief))
  const [branch, setBranch] = useState(text(base.default_branch))
  const [githubStatus, setGithubStatus] = useState(base.github_status === true)
  const [autonomyStage, setAutonomyStage] = useState(base.autonomy?.stage || 'N1')
  const [autonomyPaused, setAutonomyPaused] = useState(base.autonomy?.paused === true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const locked = busy || hiding
  const nameHint = projectNameProblem(name)
  const github = isGithubProject(base)
  const edit = (set) => (value) => { set(value); setError(''); setSaved(false) }

  const save = async () => {
    if (locked || nameHint) return
    const changes = settingsChanges(base, { name, brief, branch, githubStatus: github ? githubStatus : undefined, autonomyStage, autonomyPaused })
    if (!Object.keys(changes).length) { setSaved(true); return }
    setBusy(true); setError('')
    try {
      const next = await api.updateProject(base.project_id, changes)
      setBase(next && typeof next === 'object' ? next : base)
      setSaved(true)
      await onSaved?.(next)
    } catch (e) {
      setError((e && e.message) || String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-8">
      <form className="space-y-4" aria-label="Project settings" data-testid="project-settings" onSubmit={(e) => { e.preventDefault(); save() }}>
        <Field id={`${uid}-name`} label="Name">
          <input id={`${uid}-name`} className="input w-full" value={name} readOnly={locked} autoComplete="off" onChange={(e) => edit(setName)(e.target.value)}
            aria-invalid={nameHint ? true : undefined} aria-describedby={nameHint ? `${uid}-name-problem` : undefined} data-testid="project-settings-name" />
          {nameHint && <p id={`${uid}-name-problem`} role="alert" className="mt-1 text-xs text-err">{nameHint}</p>}
        </Field>
        <Field id={`${uid}-brief`} label="About" hint="Only people read this.">
          <textarea id={`${uid}-brief`} rows={3} maxLength={BRIEF_MAX} className="input w-full" value={brief} readOnly={locked} aria-describedby={`${uid}-brief-hint`}
            onChange={(e) => edit(setBrief)(e.target.value)} data-testid="project-settings-brief" />
        </Field>
        <Field id={`${uid}-branch`} label="Default branch">
          <input id={`${uid}-branch`} className="input w-full" value={branch} readOnly={locked} placeholder="Automatic" autoComplete="off" spellCheck={false}
            onChange={(e) => edit(setBranch)(e.target.value)} data-testid="project-settings-branch" />
        </Field>
        <Field id={`${uid}-autonomy`} label="Autonomy">
          <select id={`${uid}-autonomy`} className="input w-full" value={autonomyStage} disabled={locked} onChange={(e) => edit(setAutonomyStage)(e.target.value)} data-testid="project-settings-autonomy">
            {STAGES.map(([code, label]) => <option key={code} value={code}>{code} {label}</option>)}
          </select>
        </Field>
        <Toggle label="Pause autonomous work" title="Pause this project's routines and its manager" checked={autonomyPaused} locked={locked} onChange={edit(setAutonomyPaused)} testId="project-settings-paused" />
        {github && <Toggle label="GitHub status" title="Use the GitHub CLI for pull requests and CI status" checked={githubStatus} locked={locked} onChange={edit(setGithubStatus)} testId="project-settings-github" />}
        {error && <div role="alert" className="text-sm text-err" data-testid="project-settings-error">{error}</div>}
        <div className="flex items-center gap-3">
          <button type="submit" disabled={!!nameHint} aria-disabled={locked || undefined} aria-busy={busy} className="btn-primary" data-testid="project-settings-save">Save</button>
          {saved && !busy && <span role="status" className="text-sm text-mut" data-testid="project-settings-saved">Saved</span>}
        </div>
      </form>
      <ProjectRoutines projectId={base.project_id} onOpenAutomations={onOpenAutomations} />
    </div>
  )
}
