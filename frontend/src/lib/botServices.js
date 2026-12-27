// 클라우드 비서의 공유 값과 OAuth 준비 판정 - 화면 쪽의 한 벌이다. 서버 쪽은 backend/assistants.py 이고, 둘이 같은지는 tests/surface/test_assistant_list.py 가 잰다(D772).
// React 도 document 도 부르지 않는다(node 시험이 그대로 부른다).
//
// 같은 비서를 두 화면이 따로 그린다: Agent Hub 의 `Personal Agents` 구역(카드의 등과 MCP 봇 창 - features/agent-hub/personalServices.js 의 `CLOUD_SERVICES` ·
// `connectionState`)과 Settings › Connections 의 봇 창(features/agent-hub/connect/connectModel.js 의 `BOTS` · `botRows`). 두 표가 함께 기대는 네 값(id · 연결 id ·
// 연결의 `service` 칸 · 붙는 방식)과 OAuth 준비 판정은 여기에만 두고, 두 표는 이 값을 자기 칸 이름으로 펼친다(`connectionService` · `oauth` 대 `service` · `auth`).
// 두 화면 모두 dot 의 OAuth 준비를 아래 `oauthReady` 로 잰다(Agent Hub 는 `connectionState` 의 `no_sign_in`, Settings 는 봇 줄의 `oauthReady`).
// 한쪽만 고쳐 두 화면이 다른 사실을 말하지 않게 하려는 것이다. 표의 순서 · 이름 · 설명 · 단계 글은 각 화면의 것이라 여기 없다.
// 두 표가 이 값을 펼치는지는 tests/surface/test_personal_agent_card_logic.py 가 이 모듈을 바꾼 사본으로 잰다.

const own = (table, key) => (typeof key === 'string' && Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined)

/**
 * 비서마다의 공유 값. 순서에는 뜻이 없다(각 표가 자기 순서를 정한다).
 *   id         - 서비스 id(로고 지도 `ids.service` 의 열쇠이기도 하다).
 *   connection - 그 봇의 연결 id(문서 · 가이드의 관례 그대로 - 서비스 id 와 같다).
 *   service    - 새 연결 문서의 `service` 칸.
 *   auth       - oauth: 별도 연결 열쇠 없이 원격 MCP OAuth 로 붙는다 · key: 정적 연결 열쇠를 Bearer 로 싣는다.
 *   pictures   - 봇마다 제 사진을 두는 앱이라 봇이 제 사진을 보낼 수 있다(서버의 `assistants.WITH_PICTURES`, D873).
 */
export const BOT_SERVICES = Object.freeze([
  Object.freeze({ id: 'claude-duet', connection: 'claude-duet', service: 'claude-duet', auth: 'oauth' }),
  Object.freeze({ id: 'dot', connection: 'dot', service: 'chatgpt', auth: 'oauth' }),
  Object.freeze({ id: 'grok-bot', connection: 'grok-bot', service: 'grok-bot', auth: 'oauth', pictures: true }),
  Object.freeze({ id: 'muse', connection: 'muse', service: 'muse', auth: 'oauth' }),
  Object.freeze({ id: 'gemini', connection: 'gemini', service: 'gemini', auth: 'oauth' }),
])

const BY_ID = Object.freeze(Object.fromEntries(BOT_SERVICES.map((b) => [b.id, b])))

/** 그 앱의 봇이 제 사진을 보낼 수 있는가 */
export const sendsPictures = (id) => own(BY_ID, id)?.pictures === true

/** 표를 짓는 쪽이 부른다 - 모르는 id 면 던진다(표가 조용히 빈 줄을 갖지 않게, 모듈을 불러오는 순간 드러난다). */
export function botService(id) {
  const found = own(BY_ID, id)
  if (!found) throw new Error(`Unknown bot service ${id}`)
  return found
}

/**
 * 이 PC 에 그 봇의 연결로 OAuth 가 설정됐는가 - `bot` 은 `auth` · `connection` 을 가진 줄, `remote` 는 GET /api/connections 의 `remote_mcp`.
 * 로그인이 끝났다는 뜻은 아니다(Nabla 는 그것을 볼 수 없다). 열쇠로 붙는 봇은 언제나 거짓이다.
 * `oauth_connections` 는 목록일 때만 읽는다(서버 `settings_connect.remote_mcp` 는 늘 목록을 낸다) - 글자 값의 부분 일치(`'xdotx'` 가 dot 에 참)나 목록이 아닌 참값에서 던지지 않는다.
 */
export function oauthReady(bot, remote) {
  return bot?.auth === 'oauth' && remote?.configured === true && Array.isArray(remote.oauth_connections) && remote.oauth_connections.includes(bot.connection)
}
