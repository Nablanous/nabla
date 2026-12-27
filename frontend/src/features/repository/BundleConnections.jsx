// 번들이 싣는 MCP 서버의 칸들(D179 · D769). 화면이 모르는 칸(env · enabled · 비어 있는 args)은 읽은 그대로 되돌려 보낸다 - 선언의 해시가 곧 사람이 확인한 내용이라
// 설명만 고친 저장이 다시 확인을 묻지 않아야 한다. 인자는 하나마다 칸 하나다 - 빈칸 · 쉼표 · 줄바꿈이 든 값도 그대로 남는다.
import SegTabs from '../../components/SegTabs.jsx'
import { IconPlus, IconX } from '../../components/icons.jsx'
import { Button, IconButton } from '../../components/ui/index.js'

const WAYS = [{ value: 'stdio', label: 'Command' }, { value: 'http', label: 'Web address' }]
export const blankConnection = () => ({ name: '', transport: 'stdio', command: '', args: [], url: '', secretVars: '' })

export function initConnections(mcpServers = {}) {
  return Object.entries(mcpServers || {}).map(([name, spec]) => ({
    name,
    transport: spec?.transport === 'http' ? 'http' : 'stdio',
    command: spec?.command || '',
    args: spec?.args || [],
    argsPresent: Object.hasOwn(spec || {}, 'args'),
    url: spec?.url || '',
    secretVars: (spec?.secret_env || []).join(', '),
    env: spec?.env || null,
    enabled: spec?.enabled,
  }))
}

export function buildMcpServers(connections) {
  const out = {}
  for (const conn of connections) {
    const key = conn.name.trim()
    if (!key) continue
    const secretArr = conn.secretVars.split(',').map((s) => s.trim()).filter(Boolean)
    const entry = conn.transport === 'http' ? { transport: 'http', url: conn.url.trim() } : { transport: 'stdio', command: conn.command.trim() }
    if (conn.transport !== 'http' && (conn.args.length || conn.argsPresent)) entry.args = conn.args
    if (secretArr.length) entry.secret_env = secretArr
    if (conn.env) entry.env = conn.env
    if (typeof conn.enabled === 'boolean') entry.enabled = conn.enabled
    out[key] = entry
  }
  return out
}

/** 이름표가 왼쪽에 선 칸 하나 */
const Line = ({ name, children }) => <div className="tool-input"><span>{name}</span>{children}</div>

export default function BundleConnections({ rows, onChange }) {
  const patch = (index, next) => onChange(rows.map((row, i) => (i === index ? { ...row, ...next } : row)))
  return (
    <>
      {rows.map((row, index) => (
        <div key={index} className="bundle-server" data-testid="bundle-connection">
          <div className="flex items-center gap-2">
            <input className="input" aria-label="Connection name" placeholder="Name, such as docs" autoComplete="off" spellCheck={false} value={row.name} onChange={(event) => patch(index, { name: event.target.value })} />
            <SegTabs size="sm" label="Connection type" value={row.transport} onChange={(transport) => patch(index, { transport })} options={WAYS} />
            <IconButton label="Remove connection" icon={IconX} onClick={() => onChange(rows.filter((_, i) => i !== index))} />
          </div>
          {row.transport === 'http' ? (
            <Line name="Address"><input className="input font-mono" aria-label="URL" placeholder="https://" spellCheck={false} value={row.url} onChange={(event) => patch(index, { url: event.target.value })} /></Line>
          ) : (
            <>
              <Line name="Command"><input className="input font-mono" aria-label="Command" placeholder="node" spellCheck={false} value={row.command} onChange={(event) => patch(index, { command: event.target.value })} /></Line>
              <Line name="Arguments">
                <div className="flex flex-col gap-2">
                  {row.args.map((arg, at) => (
                    <div key={at} className="flex items-start gap-2">
                      <textarea className="input board-line font-mono" rows={1} spellCheck={false} aria-label={`Argument ${at + 1}`} value={arg}
                        onChange={(event) => patch(index, { args: row.args.map((value, i) => (i === at ? event.target.value : value)) })} />
                      <IconButton label={`Remove argument ${at + 1}`} icon={IconX} className="mt-0.5" onClick={() => patch(index, { args: row.args.filter((_, i) => i !== at) })} />
                    </div>
                  ))}
                  <div><Button size="sm" icon={IconPlus} className="-ml-1.5" onClick={() => patch(index, { args: [...row.args, ''] })}>Add argument</Button></div>
                </div>
              </Line>
            </>
          )}
          <Line name="Secret variables">
            <input className="input font-mono" aria-label="Secret variables" placeholder="Names separated by commas" title="Names only - each person adds their own values" spellCheck={false}
              value={row.secretVars} onChange={(event) => patch(index, { secretVars: event.target.value })} />
          </Line>
        </div>
      ))}
      <div><Button size="sm" icon={IconPlus} className="-ml-1.5" onClick={() => onChange([...rows, blankConnection()])}>Add connection</Button></div>
    </>
  )
}
