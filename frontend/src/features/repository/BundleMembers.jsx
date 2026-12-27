// 가져오기 전에 읽는 번들의 내용(D179) - 구성원마다 아이콘과 이름 한 줄이고 펼치면 그 글이다
import CollapsibleGroup from '../../components/CollapsibleGroup.jsx'
import ToolIcon from '../../components/ToolIcon.jsx'
import { memberOf } from '../../lib/bundleMembers.js'
import MemberText from './MemberText.jsx'

export default function BundleMembers({ members = {} }) {
  return (
    <div data-testid="bundle-import-members" className="mt-4 flex flex-col gap-2">
      {Object.entries(members).map(([path, body]) => {
        const member = memberOf(path, body)
        return (
          <CollapsibleGroup key={path} title={<span className="flex min-w-0 items-center gap-2"><ToolIcon name={member.kind} className="text-mut" /><span className="truncate">{member.title}</span></span>}>
            <div className="px-4 py-3"><MemberText member={member} /></div>
          </CollapsibleGroup>
        )
      })}
    </div>
  )
}
