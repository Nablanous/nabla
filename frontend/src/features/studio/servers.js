// MCP 서버를 등록하는 길(D769) - Studio 의 MCP 보기와 노드 인스펙터의 Add server 가 같이 쓴다. 사람은 이름만 치고 id 는 이름에서 짓는다(lib/serverId.js).
import { api } from '../../api.js'
import { freeServerId } from '../../lib/serverId.js'

const ATTEMPTS = 5

/**
 * 새 서버를 만든다 - `{ id, server, servers }`. 부르는 것은 만들기 전용이라 남의 서버를 덮지 않는다: 다른 탭이 방금 쓴 id 면(409) 목록을 다시 읽어 다음 빈 id 로 부른다.
 * 목록에 안 보이는 겹침(Bundle 이 쥔 id)도 건너뛴다
 */
export async function createServer(body, taken) {
  let used = taken
  for (let attempt = 1; ; attempt += 1) {
    const id = freeServerId(body.name, used)
    try { return { id, ...(await api.createMcpServer({ ...body, id })) } } catch (err) {
      if (err.status !== 409 || attempt >= ATTEMPTS) throw err
      used = [...(await api.mcpServers()).map((server) => server.id), ...used, id]
    }
  }
}
