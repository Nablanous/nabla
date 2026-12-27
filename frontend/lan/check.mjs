// `scripts/windows/serve-lan.ps1` 이 빌드 전에 부르는 설정 검사 - 환경의 리스너 설정(LAN 모드의 여섯 줄, 또는 tailnet 모드의 스위치 · `NABLA_LAN_MODE` · `NABLA_PUBLIC_ORIGIN`)이
// 틀리면 이유 한 줄을 stderr 로 내고 1 로 끝난다(빌드를 기다리지 않고 거절한다).
// 같은 검사를 `vite.lan.config.js` 가 preview 때 다시 한다 - 이 파일은 그 앞의 빠른 문일 뿐 다른 판정을 하지 않는다. 값은 출력하지 않고 오류 문장만 낸다.
import { readLanSettings } from './settings.js'

try {
  readLanSettings(process.env)
} catch (error) {
  console.error(`${error?.name ?? 'Error'}: ${error?.message ?? error}`)
  process.exit(1)
}
