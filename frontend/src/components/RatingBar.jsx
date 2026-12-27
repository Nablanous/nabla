import { useState } from 'react'
import { IconStar } from './icons.jsx'
import IconButton from './IconButton.jsx'
import { api } from '../api.js'

export default function RatingBar({ runId, initial = null, initialComment = '', onRated, compact }) {
  const [rating, setRating] = useState(initial)
  const [saved, setSaved] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const save = async (r) => {
    setSaving(true)
    setError('')
    try {
      // 기존 코멘트는 읽기 전용으로 남긴다. 별점만 바꿔도 저장된 텍스트를 지우지 않는다.
      await api.rate(runId, r, initialComment || '')
      setRating(r)
      setSaved(true)
      onRated && onRated(r, initialComment || '')
    } catch (e) { setError(e.message || 'Could not save rating') }
    finally { setSaving(false) }
  }

  return (
    <div className={`flex items-center gap-2 ${compact ? '' : 'flex-wrap'}`}>
      <div className="flex gap-0.5">
        {[1, 2, 3, 4, 5].map((n) => (
          <IconButton bare key={n} onClick={() => save(n)} disabled={saving}
            label={`Rate ${n} out of 5`} title={`${n} / 5`} aria-pressed={rating >= n}
            icon={IconStar} size={17} iconProps={{ className: rating >= n ? 'fill-current' : '' }}
            className="leading-none transition-colors p-0.5"
            style={{ color: rating >= n ? 'var(--color-acc)' : 'var(--color-line3)' }} />
        ))}
      </div>
      {!compact && initialComment && <span className="text-sm text-dim whitespace-pre-wrap" title="Saved comment">{initialComment}</span>}
      {saved && <span className="text-sm text-ok" role="status">Saved</span>}
      {error && <span role="alert" className="text-sm text-err">{error}</span>}
    </div>
  )
}
