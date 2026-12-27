// 초안의 상태(D157) - 낱말 하나, 첫 까닭, 그 칸으로 가는 단추 하나다. 까닭이 여럿이면 모두 툴팁이 말한다
import { DetailStatus } from '../../components/DetailFrame.jsx'
import { Button } from '../../components/ui/index.js'
import { reasonText, statusLine } from '../../lib/skills.js'

export default function SkillStatus({ skill, onFix = null }) {
  if (!skill.draft) return null
  const line = statusLine(skill)
  const reasons = (skill.reasons || []).map(reasonText)
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2.5" data-testid="skill-status">
      <DetailStatus tone="warn" word="Draft" title="Drafts can't be added to agents. Agents that already have it keep it." data-testid="skill-state" />
      <span title={reasons.join('\n')}>{line.label}{reasons.length > 1 ? ` and ${reasons.length - 1} more` : ''}</span>
      {onFix && <Button size="sm" onClick={() => onFix(line)}>{line.action}</Button>}
    </span>
  )
}
