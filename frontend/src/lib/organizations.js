// 이 컴퓨터의 조직을 읽는 한 자리(D927) - Workspace 탭이 방금 읽은 답을 한가한 시간 읽어두기(readAhead.js)가 그대로 쓴다. 저마다 물으면 같은 것을 두 번 읽는다.
import { api } from '../api.js'
import { lastSeen } from './lastSeen.js'

const KEY = 'organizations'

/** `{ status, doc }` - 조직이 없는 설치의 403(Free) · 404(계정 로그인 설정 없음)도 답이라 `status` 로 돌려주고, 그 밖의 실패만 던진다.
 *  `maxAgeMs` 를 주면 그 안에 받은 답이나 지금 도는 읽기를 나눠 쓰고, 주지 않으면 늘 새로 읽는다 */
export const readOrganizations = ({ maxAgeMs = 0 } = {}) => lastSeen.read(KEY, () => api.organizations().then(
  (doc) => ({ status: 200, doc }),
  (e) => {
    if (e?.status === 403 || e?.status === 404) return { status: e.status, doc: null }
    throw e
  },
), { scopes: ['org'], maxAgeMs, force: !maxAgeMs })
