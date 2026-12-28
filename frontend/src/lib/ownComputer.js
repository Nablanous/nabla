// 본인의 다른 컴퓨터에 직접 묻는 화면(D883 Providers · D885 조직 · D886 New agent)이 함께 쓰는 순수 판정. React · api.js 를 부르지 않는다(node 가 그대로 불러 잰다).

/** 이 앱과 같은 Nabla 계정의 컴퓨터인가 - `/api/computers/…` 로 물을 수 있는 것은 이것뿐이다. 주소로 바로 이은 컴퓨터(`direct_`)는 누구의 계정인지 모르고, 계정의 목록에서 빠진 컴퓨터는
 *  더는 그 계정의 것이 아니다. `host` 는 `connectHosts` 의 한 줄이다 */
export const onThisAccount = (host) => host.reason !== 'device_not_listed' && !String(host.deviceId).startsWith('direct_')

/** 그 컴퓨터가 이 부탁을 거절한 까닭이 이음 자체인가 - 끊겼거나, 승인을 거두었거나, 맡기기만 승인했다(backend/connect_own.py). 다시 이으면 승인을 새로 묻는다 */
export const needsConnecting = (code) => code === 'not_connected' || code === 'client_not_approved' || code === 'remote_access_needed'
