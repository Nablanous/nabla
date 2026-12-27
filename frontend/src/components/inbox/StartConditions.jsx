// 시작 조건 블록 - "이 설정으로 시작할까요?" 의 내용 한 벌. 승인 창 · Inbox 의 `Tasks to approve` 카드 · Del 의 handoff 카드가 같이 그린다.
// 받는 꼴은 `lib/startApproval.js` 의 `startConditions` · `handoffConditions` 가 낸 것 그대로다(모든 칸이 그릴 글이다) - 여기서 서버 칸을 다시 읽지 않는다.
//   · 에이전트 하나: Agent(특화 에이전트면 그 기반) · Model · Effort · Permission 줄. 팀: 팀 이름 줄과 노드마다 한 줄의 표.
//   · Folder · Requested by 는 꼴에 있을 때만. `children` 은 같은 목록에 붙는 줄(`dt` · `dd`)이다 - handoff 카드의 고칠 수 있는 폴더 · 승인 줄.
//   · 에이전트 하나에게 맡긴 일은 실행 자리(D651 3단계, `runner` - lib/taskBoard.js 의 `runnerLine`)를 `Where` 줄로 보인다: `Runs in Chat`(엔진 스레드 - 사람이 Chat 에서
//     지켜보고 끼어든다) · `Runs in Nabla`(Nabla 의 실행기)와 까닭 한 줄. 그 자리도 승인이 붙는 조건이다.
// 시험용 id: `start-conditions` · `start-agent` · `start-based-on` · `start-model` · `start-asked-model` · `start-effort` · `start-asked-effort` · `start-permission` ·
// `start-team` · `start-node`(data-node) · `start-pool` · `start-folder` · `start-requester` · `start-runner`(data-runner) · `start-runner-reason`.
const ROW = 'grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1'

function Asked({ text, testId }) {
  if (!text) return null
  return <span className="block text-xs text-mut" data-testid={testId}>Asked for {text}</span>
}

function AgentRows({ node }) {
  return <>
    <dt className="text-mut">Agent</dt>
    <dd className="text-ink min-w-0 break-words">
      <span data-testid="start-agent">{node.agent}</span>
      {node.basedOn && <span className="block text-xs text-mut" data-testid="start-based-on">Based on {node.basedOn}</span>}
    </dd>
    <dt className="text-mut">Model</dt>
    <dd className="text-ink min-w-0 break-words"><span data-testid="start-model">{node.model}</span><Asked text={node.askedModel} testId="start-asked-model" /></dd>
    <dt className="text-mut">Effort</dt>
    <dd className="text-ink"><span data-testid="start-effort">{node.effort}</span><Asked text={node.askedEffort} testId="start-asked-effort" /></dd>
    {node.permission && <><dt className="text-mut">Permission</dt><dd className="text-ink" data-testid="start-permission">{node.permission}</dd></>}
  </>
}

function NodeRows({ nodes }) {
  return <div className="overflow-x-auto">
    <table className="w-full">
      <thead><tr className="text-left text-mut">
        <th className="font-normal pr-3 py-1">Node</th><th className="font-normal pr-3 py-1">Agent</th>
        <th className="font-normal pr-3 py-1">Model</th><th className="font-normal pr-3 py-1">Effort</th>
        <th className="font-normal py-1">Permission</th>
      </tr></thead>
      <tbody>{nodes.map((node, at) => <tr key={node.id || at} data-testid="start-node" data-node={node.id} className="align-top">
        <td className="pr-3 py-1 text-ink break-words">{node.label}</td>
        <td className="pr-3 py-1 text-ink break-words">{node.agent}
          {node.basedOn && <span className="block text-xs text-mut">Based on {node.basedOn}</span>}
          {node.pool && <span className="block text-xs text-mut" data-testid="start-pool">May hand off to {node.pool}</span>}</td>
        <td className="pr-3 py-1 text-ink break-words">{node.model}</td>
        <td className="pr-3 py-1 text-ink">{node.effort}</td>
        <td className="py-1 text-ink">{node.permission || '—'}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

export default function StartConditions({ conditions, className = 'text-sm', children = null }) {
  const single = conditions.kind === 'agent'
  return <div className={`space-y-2 ${className}`} data-testid="start-conditions">
    <dl className={ROW}>
      {single ? <AgentRows node={conditions.nodes[0]} />
        : <><dt className="text-mut">Team</dt><dd className="text-ink min-w-0 break-words" data-testid="start-team">{conditions.name}</dd></>}
      {conditions.folder && <><dt className="text-mut">Folder</dt>
        <dd className="text-ink min-w-0 break-all" data-testid="start-folder" title={conditions.folder.title || undefined}>{conditions.folder.name}</dd></>}
      {conditions.requester && <><dt className="text-mut">Requested by</dt>
        <dd className="text-ink min-w-0 break-all" data-testid="start-requester">{conditions.requester}</dd></>}
      {conditions.runner && <><dt className="text-mut">Where</dt>
        <dd className="text-ink min-w-0 break-words">
          <span data-testid="start-runner" data-runner={conditions.runner.kind}>{conditions.runner.label}</span>
          <span className="block text-xs text-mut" data-testid="start-runner-reason">{conditions.runner.reason}</span>
        </dd></>}
      {children}
    </dl>
    {!single && <NodeRows nodes={conditions.nodes} />}
  </div>
}
