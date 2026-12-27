// 머리의 모양(D856) - tracer.js 가 읽는 꼴이다. outer 는 바깥 윤곽, hole 은 유리의 테두리, extra 는 옆이나 위에 더하는 것(d 는 거기까지의 거리)이다.
// at 은 유리의 가운데, eyes 는 그 위에 얼굴이 서는 크기(1 = 처음부터 있던 머리에서와 같다)다. 길이의 단위는 그림 너비의 절반이고 y 는 위가 +다.
const EARS = (y = 0, r = 0.215, x = 0.888) => `d = min(d, disc(vec3f(abs(p.x) - ${x}, p.y - (${y}), p.z), ${r}, 0.05, 0.035)); d = min(d, disc(vec3f(abs(p.x) - ${x + 0.055}, p.y - (${y}), p.z), ${(r * 0.70).toFixed(3)}, 0.03, 0.022));`
const v = (x, y) => `vec2f(${x.toFixed(3)}, ${y.toFixed(3)})`, f = (n) => Number(n).toFixed(4)
const oval = (x, y, a, top, low, nt = 2.6, nl = nt, lean = 0) => `return oval(q - ${v(x, y)}, ${[a, top, low, nt, nl, lean].map(f).join(', ')});`
const hexagon = (r, soft) => `return hexagon(q, ${f(r)}, ${f(soft)});`
export const SHAPES = {
  classic: { outer: oval(0, 0, 0.906, 0.863, 0.863, 2.55, 2.6), hole: oval(0, -0.008, 0.752, 0.547, 0.547, 3), at: [0, -0.008], extra: EARS(), eyes: 1 },
  cat: { outer: oval(0, -0.10, 0.88, 0.76, 0.78, 2.6), hole: oval(0, -0.11, 0.73, 0.49, 0.49, 3), at: [0, -0.11], eyes: 1,
    extra: `d = smin(d, cone(vec3f(abs(p.x), p.yz), vec3f(0.50, 0.40, 0.0), vec3f(0.665, 0.80, 0.0), 0.235, 0.055), 0.07);` },
  antenna: { outer: oval(0, -0.16, 0.88, 0.70, 0.72, 2.5), hole: oval(0, -0.17, 0.72, 0.45, 0.45, 3), at: [0, -0.17], eyes: 0.95,
    extra: `d = smin(d, rod(p, vec3f(0.0, 0.45, 0.0), vec3f(0.0, 0.80, 0.0), 0.036), 0.06); d = min(d, length(p - vec3f(0.0, 0.845, 0.0)) - 0.115);` + EARS(-0.16, 0.17, 0.868) },
  twin: { outer: oval(0, -0.10, 0.88, 0.72, 0.74, 2.7), hole: oval(0, -0.10, 0.73, 0.47, 0.47, 3), at: [0, -0.10], eyes: 1,
    extra: `let e = vec3f(abs(p.x), p.yz); d = smin(d, rod(e, vec3f(0.30, 0.45, 0.0), vec3f(0.44, 0.80, 0.0), 0.034), 0.05); d = min(d, length(e - vec3f(0.455, 0.835, 0.0)) - 0.095);` },
  phones: { outer: oval(0, -0.06, 0.80, 0.80, 0.80, 2.5), hole: oval(0, -0.07, 0.655, 0.50, 0.50, 2.9), at: [0, -0.07], eyes: 0.94,
    extra: `d = min(d, disc(vec3f(abs(p.x) - 0.845, p.y + 0.06, p.z), 0.335, 0.105, 0.075)); if (p.y > -0.06) { let r = vec2f(length(p.xy - vec2f(0.0, -0.06)) - 0.905, max(abs(p.z) - 0.09, 0.0)); d = min(d, length(r) - 0.042); }` },
  helmet: { outer: oval(0, 0, 0.86, 0.88, 0.78, 2.3, 3.2), hole: oval(0, -0.02, 0.76, 0.30, 0.52, 2.8, 3.0), at: [0, -0.06], eyes: 0.96,
    extra: `d = smin(d, block(p - vec3f(0.0, 0.66, 0.20), vec3f(0.085, 0.27, 0.62), 0.08), 0.05);` },
  cube: { outer: oval(0, 0, 0.84, 0.82, 0.82, 6.5), hole: oval(0, 0, 0.655, 0.575, 0.575, 6), at: [0, 0], swell: 4.6, depth: 0.74, glassM: 4.4, extra: EARS(0, 0.13, 0.845), eyes: 1 },
  console: { outer: oval(0, 0, 0.94, 0.74, 0.74, 5.5), hole: oval(-0.15, 0, 0.63, 0.53, 0.53, 4.6), at: [-0.15, 0], swell: 3.8, depth: 0.74, glassM: 4, eyes: 0.94,
    extra: `d = min(d, block(p - vec3f(0.70, 0.27, 0.62), vec3f(0.085, 0.085, 0.10), 0.08)); d = min(d, block(p - vec3f(0.70, 0.0, 0.62), vec3f(0.085, 0.085, 0.10), 0.08));` },
  egg: { outer: oval(0, 0.02, 0.78, 0.82, 0.90, 2.05, 2.05, -0.10), hole: oval(0, 0.05, 0.62, 0.45, 0.47, 2.4, 2.4, -0.06), at: [0, 0.05], eyes: 0.94 },
  band: { outer: oval(0, 0, 0.94, 0.74, 0.72, 2.7), hole: oval(0, 0.03, 0.80, 0.355, 0.355, 3.4), at: [0, 0.03], eyes: 0.92 },
  port: { outer: oval(0, 0, 0.87, 0.87, 0.87, 2.2), hole: oval(0, 0, 0.545, 0.545, 0.545, 2), at: [0, 0], depth: 0.80, eyes: 0.95, glassZ: 0.24,
    extra: `d = smin(d, length(vec2f(length(p.xy) - 0.655, p.z - 0.47)) - 0.115, 0.03);` },
  hexa: { outer: hexagon(0.80, 15), hole: hexagon(0.545, 13), at: [0, 0], swell: 3, eyes: 1 },
}
