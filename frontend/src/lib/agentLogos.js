// 로고 자산을 앱에 묶는 자리(Vite 전용, D503) — 매니페스트(`assets/agent-logos/MANIFEST.json`)와 그 파일들을 한 곳에서 쥐고, 그리는 쪽(`components/AgentLogo.jsx`)에
// "이 로고 키를 어떻게 그리는가" 를 건넨다. id → 로고 키의 규칙은 순수 모듈 `agentLogoMap.js`(node 시험이 불러 쓴다)에 있고 여기는 파일만 안다.
//
// 폴더가 그리는 법을 정한다(tests/governance/test_agent_logos.py 가 매니페스트와 맞대 본다):
//   mark/   한 색으로 칠하는 SVG(`mono` · `tint`) — 글로 읽어 path 만 인라인으로 그린다. 테마 잉크(currentColor)나 브랜드 색을 입힐 수 있다.
//   image/  그대로 보이는 그림(`color` · `pair` · `png`) — `<img>` 로 그린다. 바이트를 건드리지 않는다(공식 키트가 "있는 그대로" 를 요구한다).
// 파일은 앱 번들에 묶인다 — 바깥 주소를 부르지 않는다. 자산 표가 비어 있으면(`import.meta.glob` 을 빈 표로 바꾸는 esbuild 시험) 중립 로고로 내려간다.
import MANIFEST from '../assets/agent-logos/MANIFEST.json'
import { API_RUNTIMES } from './nodeFamily.js'
import { createLogoResolver, parseMarkup } from './agentLogoMap.js'

export const resolver = createLogoResolver(MANIFEST, { apiRuntimes: API_RUNTIMES })

const BASE = '../assets/agent-logos/'
const RAW = import.meta.glob('../assets/agent-logos/mark/*.svg', { eager: true, query: '?raw', import: 'default' })
const URLS = import.meta.glob('../assets/agent-logos/image/*.{svg,png}', { eager: true, query: '?url', import: 'default' })

const cache = new Map()

/** 앱과 전문 도구의 마크(`mark/apps/` · `mark/tools/`)와 앱의 그림(`image/apps/`)은 그것을 그리는 자리가 들여온다 - 첫 화면이 함께 받지 않는다. */
export function addMarks(files) {
  for (const [path, markup] of Object.entries(files)) RAW[BASE + path.split('/agent-logos/')[1]] = markup
}
export function addPictures(files) {
  for (const [path, url] of Object.entries(files)) URLS[BASE + path.split('/agent-logos/')[1]] = url
}

function build(key) {
  const e = resolver.entry(key)
  const base = { key, name: e.name, tone: e.tone, color: e.color || null, tile: Boolean(e.tile), scale: e.scale || 1, fill: Boolean(e.fill), flip: e.flip || null, app: e.app || null }
  switch (e.tone) {
    case 'mono':
    case 'tint': {
      const inline = parseMarkup(RAW[BASE + e.files.mark])
      return inline ? { ...base, inline } : null
    }
    case 'pair': {
      const light = URLS[BASE + e.files.light]
      const dark = URLS[BASE + e.files.dark]
      return light && dark ? { ...base, urls: { light, dark } } : null
    }
    case 'color':
    case 'png': {
      const url = URLS[BASE + e.files.mark]
      return url ? { ...base, url } : null
    }
    case 'glyph':
      return e.glyph ? { ...base, glyph: e.glyph } : null
    default:
      return base
  }
}

/** 로고 키 하나를 그리는 데 필요한 것 — `{ key, name, tone, … }`. 키를 모르거나 자산이 없으면 중립 로고다(던지지 않는다). */
export function logoAsset(key) {
  const k = resolver.entry(key) ? key : resolver.fallback          // 모르는 키로 캐시가 자라지 않게 알려진 키만 쥔다
  if (cache.has(k)) return cache.get(k)
  const asset = build(k) || { key: resolver.fallback, name: resolver.nameOf(resolver.fallback), tone: 'generic' }
  cache.set(k, asset)
  return asset
}
