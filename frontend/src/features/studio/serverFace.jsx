// MCP 서버의 상세와 편집기의 머리에 서는 그림(D769) - 아는 앱의 서버는 그 앱의 아이콘과 이름, 사람이 직접 더한 서버(Custom MCP)는 플러그 그림이다(`resolver.serverApp`).
import { resolver } from '../../lib/agentLogos.js'
import AppLogo from '../marketplace/AppLogo.jsx'

const FACE = 56

/** 답은 `DetailFrame` 이 받는 값(`face` 또는 `mark`)과 부를 이름(`name`)이다 */
export function serverFace(id, given) {
  const { app, name } = resolver.serverApp(id, given)
  return app ? { name, face: <AppLogo id={app} name={name} size={FACE} /> } : { name, mark: 'mcp' }
}
