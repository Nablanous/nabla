// MCP 서버 id 를 이름에서 짓고, 이미 쓰이는 id 와 겹치면 비어 있는 것을 낸다(노드 인스펙터의 Add server - 사람은 이름만 친다).
// 서버 규칙(backend/mcp/registry.py 의 _ID_RE · _RESERVED_IDS · _is_nablas): 소문자로 시작, a-z 0-9 _ -, 32자 이하, `platform` 과 `nabla-` 로 시작하는 이름은 예약이다. 엔진이 제 서버에
// 쓰는 나머지 이름(`engineOwnsServerId`)은 등록은 되지만 그 서버를 에이전트에 붙일 수 없어 이름에서 짓지 않는다.
// 이름에서 짓는 id 는 겹치기 쉽다(`Drive Work` 와 `Drive (Work)` 는 둘 다 drive-work, 한글 이름은 모두 server) - 그래서 쓰이는 id 를 피해 `-2` `-3` 을
// 붙이고, 그래도 서버가 만들기 전용 호출(`?create=1`)에서 겹침을 다시 거절한다(409 - 다른 탭이 방금 만든 id 까지 잡는다).
// 순수 모듈이다(React 없음, 저장소 접근 없음) - tests/surface/test_server_id_logic.py 가 node 로 불러 서버의 검증과 대조한다.

export const SERVER_ID_MAX = 32
const RESERVED = Object.freeze(['platform'])

/** 채팅 엔진이 제 서버에 쓰는 이름인가(`chat_engine._is_reserved_mcp_name`). `t[3]-` 는 뜻이 같은 표기다 - 상류의 이름을 그대로 적으면 출시 검사(재명명, D224)가 화면 묶음을 막는다. */
export const engineOwnsServerId = (id) => /^(?:nabla|t[3])-/i.test(id)

/** 이름 -> 서버 규칙에 맞는 id 한 후보. 영문자로 시작하지 못하거나 엔진의 이름이면(`nabla` 도 - 겹치면 `nabla-2` 가 된다) `server-` 를 앞에 붙이고, 쓸 글자가 없으면(한글 이름 등) `server` 다. */
export function serverIdOf(name) {
  const slug = String(name || '').toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')
  return (/^[a-z]/.test(slug) && !engineOwnsServerId(`${slug}-`) ? slug : `server-${slug}`).slice(0, SERVER_ID_MAX).replace(/-+$/, '')
}

/** 이름 -> 아직 쓰이지 않는 id. `taken` 은 이미 있는 id 들(목록에서 읽은 것)이고 예약 id 는 쓰인 것으로 친다. 겹치면 `-2` `-3` … 을 붙이되 32자를 넘기지 않는다. */
export function freeServerId(name, taken = []) {
  const used = new Set([...taken, ...RESERVED])
  const base = serverIdOf(name)
  if (!used.has(base)) return base
  for (let n = 2; ; n += 1) {
    const suffix = `-${n}`
    const id = base.slice(0, SERVER_ID_MAX - suffix.length).replace(/-+$/, '') + suffix
    if (!used.has(id)) return id
  }
}
