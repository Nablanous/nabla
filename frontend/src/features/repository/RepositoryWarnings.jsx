// 고정된 실행 맥락의 미적용 사유를 읽는다. 과거 기록에는 이 칸이 없어도 된다.
import { useLiveBundles } from '../../lib/liveData.js'
import { humanizeId } from '../../lib/format.js'
import Notice from '../../components/Notice.jsx'

const REASON_MAP = {
  'Bundle is disabled': 'turned off',
  'Bundle is not installed': 'not installed',
  'Bundle does not exist': 'not found',
  'Bundle has unconfirmed MCP servers': 'connections need approval',
}

function humanizeReason(reason) {
  if (REASON_MAP[reason]) return REASON_MAP[reason]
  return String(reason || '').replace(/^Bundle\s+(is\s+)?/i, '').toLowerCase()
}

export default function RepositoryWarnings({ structure, warnings = [] }) {
  const liveBundles = useLiveBundles(true)
  const bundleRows = liveBundles?.rows || []
  const nodeList = structure?.graph?.nodes || []

  const resolveRoleName = (nodeId) => {
    const raw = String(nodeId || '')
    if (raw.includes(' / ')) {
      const [head, ...rest] = raw.split(' / ')
      const node = nodeList.find((n) => n.id === head)
      const headLabel = node ? (node.role?.title || node.label || humanizeId(node.id)) : humanizeId(head)
      return `${headLabel} / ${rest.join(' / ')}`
    }
    const node = nodeList.find((n) => n.id === raw)
    return node ? (node.role?.title || node.label || humanizeId(node.id)) : humanizeId(raw)
  }

  const resolveBundleName = (bundleId) => {
    const found = bundleRows.find((b) => b.id === bundleId)
    return found?.display_name || found?.manifest?.displayName || bundleId
  }

  const formatWarning = (nodeId, bundleId, reason) => {
    return `${resolveRoleName(nodeId)} couldn't use ${resolveBundleName(bundleId)} — ${humanizeReason(reason)}`
  }

  const messages = []

  for (const w of warnings || []) {
    if (typeof w === 'string') {
      const m = w.match(/^Node\s+([^:]+):\s+Bundle\s+(\S+)\s+-\s+(.+)$/)
      if (m) messages.push(formatWarning(m[1].trim(), m[2].trim(), m[3].trim()))
      else messages.push(w)
    } else if (w && typeof w === 'object') {
      messages.push(formatWarning(w.node_id || w.node, w.bundle_id || w.id, w.reason))
    }
  }

  for (const node of structure?.graph?.nodes || []) {
    const contexts = [[node.id, node.repository_context]]
    for (const [who, overlay] of Object.entries(structure?.repository_pool_overlays?.[node.id] || {})) {
      contexts.push([`${node.id} / ${who}`, overlay.repository_context])
    }
    for (const [label, context] of contexts) {
      for (const item of context?.omitted || []) {
        if (item.item_type === 'bundle') {
          messages.push(formatWarning(label, item.id, item.reason))
        }
      }
    }
  }

  const unique = [...new Set(messages)]
  return unique.length > 0 && (
    <Notice tone="warn" surface="strip" testId="repository-run-warnings" title="Bundles not applied">
      {unique.map((message) => <div key={message}>{message}</div>)}
    </Notice>
  )
}
