// 빌더 카드의 앱 연결 - 일은 Nabla Integrations 의 모듈(connect-apps/appConnections.js)이 한다. 카드가 처음 부를 때 내려받아 Chat 의 첫 묶음에 실리지 않는다.
// `readNablaHost()?.apps` 가 생기면(CA4) 카드가 그것을 쓰고 이 파일은 지운다.
import { openConnectApps } from '../../lib/openConnectApps.js'

const UNREAD = "Couldn't load apps"

let apps = null
async function load() {
  try {
    apps ??= (await import('../connect-apps/appConnections.js')).appConnections
  } catch {
    throw new Error(UNREAD)
  }
  return apps
}

async function connect(targets, options) {
  const { catalog, connect } = await load()
  try {
    await connect(targets, options)
  } catch {
    if (options?.signal?.aborted) return
    throw new Error("Couldn't connect apps")
  }
  // 목록을 한 번도 못 읽으면 Integrations 는 잇지 않고 끝낸다
  if (catalog.current() === null && !options?.signal?.aborted) throw new Error(UNREAD)
}

function subscribe(onChange) {
  let stop = () => {}
  let watching = true
  load().then(({ catalog }) => {
    if (!watching) return
    stop = catalog.subscribe(onChange)
    onChange()
  }, () => {})
  return () => { watching = false; stop() }
}

export const appConnections = {
  catalog: { current: () => apps?.catalog.current() ?? null, subscribe },
  connect,
  refresh: async () => (await import('../connect-apps/appConnections.js')).refreshApps(),
  detach: async (targets) => (await load()).detach(targets),
  openMarketplace: openConnectApps,
  // 임시 - Integrations 가 아직 만들지 않은 항목(CA7). 생기면 위처럼 그 모듈에 넘긴다.
  tools: async () => null,
}
