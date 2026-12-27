// 페이지 안에서 돈다 - 머리를 찍고(tracer.js) 앱의 열 색으로 물들인다. make.mjs 가 `window.studio` 를 부른다.
// 그리는 것은 흰 머리 하나뿐이다. 색마다 밝은 곳과 어두운 곳이 어떤 빛인지는 처음부터 있던 몸의 그림 열 장(src/assets/agent-heads/classic-*)이 안다: 같은 그림의 색만 다르므로 같은 자리의
// 점끼리 견주면 흰 몸의 밝기마다 그 색이 나온다. 그래서 새 머리가 처음 머리와 나란히 서도 같은 재질이다.
import { shoot } from './tracer.js'
import { SHAPES } from './shapes.js'

const enc = (v) => (v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055)
const dec = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
const base64 = (blob) => new Promise((ok) => { const r = new FileReader(); r.onload = () => ok(r.result.split(',')[1]); r.readAsDataURL(blob) })
const shot = {}
const dye = {}

async function pixels(url) {
  const image = new Image()
  image.src = url
  await image.decode()
  const g = new OffscreenCanvas(256, 256).getContext('2d')
  g.drawImage(image, 0, 0)
  return g.getImageData(0, 0, 256, 256).data
}

/** 색마다 흰 몸의 밝기(0~255) → 그 색. 밝기마다 본 점이 고르지 않아 이웃 밝기와 섞어 매끈하게 잇는다 */
async function learnColors(colors) {
  const bodies = Object.fromEntries(await Promise.all(colors.map(async (name) => [name, await pixels(`/src/assets/agent-heads/classic-${name}.webp`)])))
  for (const [name, body] of Object.entries(bodies)) {
    const sum = Array.from({ length: 256 }, () => [0, 0, 0, 0])
    for (let y = 0; y < 256; y++) {
      for (let x = 0; x < 256; x++) {
        const i = (y * 256 + x) * 4, u = (x - 127.5) / 128 / 0.80, v = (129 - y) / 128 / 0.60
        if (bodies.white[i + 3] < 250 || Math.abs(u) ** 3 + Math.abs(v) ** 3 < 1) continue      // 비치는 가장자리와 유리는 몸이 아니다
        const w = bodies.white[i + 1]
        for (let c = 0; c < 3; c++) sum[w][c] += body[i + c]
        sum[w][3]++
      }
    }
    const curve = Array.from({ length: 256 }, (_, w) => {
      let n = 0, mean = [0, 0, 0]
      for (let r = 3; r < 260 && n < 60; r += 4) {
        n = 0; mean = [0, 0, 0]
        for (let k = Math.max(0, w - r); k <= Math.min(255, w + r); k++) {
          const near = Math.exp(-(((k - w) / r) ** 2) * 2)
          n += sum[k][3] * near
          for (let c = 0; c < 3; c++) mean[c] += sum[k][c] * near
        }
      }
      return mean.map((v) => v / Math.max(n, 1e-6))
    })
    // 흰 몸에 없는 아주 어두운 곳과 아주 밝은 곳은 끝의 색에서 잇는다
    const low = curve[70].map((v) => v / 70), top = curve[231]
    dye[name] = curve.map((c, w) => (w < 70 ? low.map((v) => v * w) : w > 231 ? top.map((v) => Math.min(255, v + (w - 231) * (255 - v) / 50)) : c).map((v) => dec(v / 255)))
  }
}

function dyed(name, color) {
  const { raw, size } = shot[name], out = new Uint8ClampedArray(size * size * 4), look = dye[color]
  for (let k = 0; k < size * size; k++) {
    const all = raw[k * 8 + 3], shell = raw[k * 8 + 1], glass = raw[k * 8 + 7], cover = (shell + glass) / all
    if (!cover) continue
    const w = shell ? Math.min(255, enc(raw[k * 8] / shell) * 255) : 0, lo = Math.floor(w), hi = Math.min(255, lo + 1), u = w - lo
    for (let c = 0; c < 3; c++) out[k * 4 + c] = 255 * enc(((look[lo][c] * (1 - u) + look[hi][c] * u) * shell + raw[k * 8 + 4 + c]) / (shell + glass))
    out[k * 4 + 3] = 255 * cover
  }
  return out
}

window.studio = {
  shapes: Object.keys(SHAPES),
  /** 얼굴이 서는 자리(그림 너비의 %)와 크기 */
  seat: (name) => { const { at, eyes } = SHAPES[name]; return [+(50 + 50 * at[0]).toFixed(2), +(50 - 50 * at[1]).toFixed(2), eyes] },
  async take(name, { size, spp }) { shot[name] = { raw: await shoot(SHAPES[name], { size, spp }), size } },
  /** 찍은 머리를 한 색으로, px 크기의 WebP 로 */
  async picture(name, color, px, quality) {
    const { size } = shot[name]
    let canvas = new OffscreenCanvas(size, size)
    canvas.getContext('2d').putImageData(new ImageData(dyed(name, color), size, size), 0, 0)
    for (let s = size; s > px;) {
      const next = Math.max(px, s / 2), smaller = new OffscreenCanvas(next, next), g = smaller.getContext('2d')
      g.imageSmoothingQuality = 'high'
      g.drawImage(canvas, 0, 0, next, next)
      canvas = smaller; s = next
    }
    return base64(await canvas.convertToBlob({ type: 'image/webp', quality }))
  },
  /** 얼굴마다 이 머리의 유리에서 얼마나 크게 설 수 있는가. 1 은 처음 머리에서의 크기이고 `gap` 은 유리 끝까지 남길 틈(그림 너비의 비)이다 */
  fits(name, faces, gap = 0.034) {
    const { raw, size } = shot[name], [ex, ey] = this.seat(name), glass = new Uint8Array(size * size)
    for (let k = 0; k < size * size; k++) glass[k] = raw[k * 8 + 7] / raw[k * 8 + 3] > 0.5 ? 1 : 0
    const cx = ex / 100 * size, cy = ey / 100 * size
    const reach = Array.from({ length: 360 }, (_, deg) => {
      const a = deg * Math.PI / 180
      let r = 0
      while (r < size && glass[Math.round(cy + r * Math.sin(a)) * size + Math.round(cx + r * Math.cos(a))]) r += 0.5
      return r / size
    })
    const g = new OffscreenCanvas(400, 400).getContext('2d', { willReadFrequently: true })
    return Object.fromEntries(Object.entries(faces).map(([id, { weight = 0, line, fill }]) => {
      g.setTransform(1, 0, 0, 1, 0, 0)
      g.clearRect(0, 0, 400, 400)
      g.setTransform(4, 0, 0, 4, 0, 0)
      g.lineCap = g.lineJoin = 'round'
      g.lineWidth = weight * 1.1
      if (line) g.stroke(new Path2D(line))
      if (fill) g.fill(new Path2D(fill))
      const { data } = g.getImageData(0, 0, 400, 400)
      let most = 9
      for (let y = 0; y < 400; y += 2) {
        for (let x = 0; x < 400; x += 2) {
          if (data[(y * 400 + x) * 4 + 3] < 128) continue
          const dx = x / 400 - 0.5, dy = y / 400 - 0.5, r = Math.hypot(dx, dy)
          if (r >= 0.02) most = Math.min(most, (reach[(Math.round(Math.atan2(dy, dx) * 180 / Math.PI) + 360) % 360] - gap) / r)
        }
      }
      return [id, most]
    }))
  },
}

await learnColors(new URL(import.meta.url).searchParams.get('colors').split(','))
window.ready = true
