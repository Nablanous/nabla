// 해시가 승인하는 비밀 아닌 선언을 두 검토 창(번들 설치 · 팀 가져오기)에서 같은 모양으로 보여 준다 - 서버마다 이름과 그 선언의 줄들이다.
// 확인하는 것은 글자 그대로의 값이라 인자는 따옴표째 하나씩, 선언에 있는 칸은 비어 있어도 줄이 선다(없는 칸은 그리지 않는다).
import { Fragment } from 'react'
import ToolIcon from './ToolIcon.jsx'

/** 선언 하나 → `[이름, 값 | 값들, 비었을 때의 글]` 의 줄들 */
function linesOf(spec) {
  const has = (key) => Object.hasOwn(spec, key)
  return [
    spec.transport === 'http' ? ['Address', spec.url] : ['Command', spec.command],
    has('args') && ['Arguments', (spec.args || []).map((arg) => JSON.stringify(arg)), 'No arguments'],
    has('env') && ['Variables', Object.entries(spec.env || {}).map(([key, value]) => `${key}=${JSON.stringify(value)}`), 'No values'],
    has('secret_env') && ['Secret variables', spec.secret_env || [], 'None'],
    typeof spec.enabled === 'boolean' && ['Enabled', spec.enabled ? 'Yes' : 'No'],
  ].filter(Boolean)
}

export default function RepositoryMcpDeclaration({ servers = {} }) {
  return (
    <div data-testid="repository-mcp-declaration" className="settings-group">
      {Object.entries(servers).map(([name, spec]) => (
        <section key={name} className="flex gap-3 px-4 py-3" data-server={name}>
          <ToolIcon name="mcp" className="mt-1.5 text-mut" />
          <div className="min-w-0 flex-1">
            <h3 className="mb-1 break-all text-sm leading-7 text-ink">{name}</h3>
            <dl className="declaration">
              {linesOf(spec).map(([label, value, none]) => (
                <Fragment key={label}>
                  <dt>{label}</dt>
                  <dd data-field={label}>{Array.isArray(value) ? (value.length ? <ol>{value.map((item, index) => <li key={index}>{item}</li>)}</ol> : none) : value}</dd>
                </Fragment>
              ))}
            </dl>
          </div>
        </section>
      ))}
    </div>
  )
}
