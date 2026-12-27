// 번들이 담은 사본 하나의 글(D769) - 스킬은 절마다(첫 절 앞의 글은 이름 없이), 평가는 재는 것의 줄들이다. `member` 는 lib/bundleMembers.js 의 `memberOf` 가 짓는다
import Markdown from '../../components/Markdown.jsx'
import EvalRules from './EvalRules.jsx'

export default function MemberText({ member }) {
  if (member.kind === 'eval') return <EvalRules rows={member.rules.rows} />
  if (!member.sections.length) return <p className="text-sm text-mut">{member.description || 'Nothing written yet'}</p>
  return (
    <div className="flex flex-col gap-3 text-sm">
      {member.sections.map((section, index) => (
        <section key={index}>
          {section.label && <h3 className="mb-0.5 text-xs text-mut">{section.label}</h3>}
          <Markdown>{section.body}</Markdown>
        </section>
      ))}
    </div>
  )
}
