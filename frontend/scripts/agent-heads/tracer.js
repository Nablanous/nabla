// 봇 머리를 찍는 작은 path tracer(WebGPU, D856). 그림을 지을 때만 돈다 - 앱은 다 지은 그림만 싣는다.
// 머리는 앞에 구멍이 난 매끈한 덩어리이고, 구멍에 검은 유리가 끼워져 있고, 옆이나 위에 부품이 몇 개 더 붙는다.
// 길이의 단위는 그림 너비의 절반이다: x 와 y 는 -1 에서 1 이고, 카메라는 원근 없이 -z 를 본다.
const WGSL = (head) => /* wgsl */ `
struct Job { size: vec2u, spp: u32, seed: u32 }
@group(0) @binding(0) var<uniform> job: Job;
@group(0) @binding(1) var<storage, read_write> film: array<vec4f>;   // 점마다: 몸의 빛, 몸이 덮은 만큼, 유리의 빛, 유리가 덮은 만큼

var<private> rng: u32;
fn rand() -> f32 { rng = rng * 747796405u + 2891336453u; let w = ((rng >> ((rng >> 28u) + 4u)) ^ rng) * 277803737u; return f32((w >> 22u) ^ w) / 4294967296.0; }
fn smin(a: f32, b: f32, k: f32) -> f32 { let h = max(k - abs(a - b), 0.0) / k; return min(a, b) - h * h * k * 0.25; }
fn smax(a: f32, b: f32, k: f32) -> f32 { return -smin(-a, -b, k); }

// 납작한 모양의 가운데에서 얼마나 멀리 있는가 - 1 이 가장자리다. 가운데의 위와 아래가 달라도 되고 한쪽 끝이 더 넓어도 된다
fn oval(p: vec2f, a: f32, top: f32, low: f32, nt: f32, nl: f32, lean: f32) -> f32 {
  let up = p.y > 0.0; let b = select(low, top, up); let n = select(nl, nt, up); let x = abs(p.x) / (a * (1.0 + lean * p.y)) + 1e-5;
  return pow(pow(x, n) + pow(abs(p.y) / b + 1e-5, n), 1.0 / n);
}
// 모서리가 둥근 육각형도 같다
fn hexagon(p: vec2f, r: f32, soft: f32) -> f32 {
  var s = 0.0; for (var i = 0.5; i < 6.0; i += 1.0) { let t = i * 1.0471976; s += pow(max(0.0, dot(p, vec2f(cos(t), sin(t)))) / r, soft); }
  return pow(s, 1.0 / soft);
}
fn away(r: f32, f: f32) -> f32 { return r * (1.0 - 1.0 / max(f, 1e-4)); }
fn puff(p: vec3f, g: f32, c: f32, m: f32) -> f32 { let f = pow(pow(g, m) + pow(abs(p.z) / c, m), 1.0 / m); return select(away(length(p), f) * 0.72, -0.2, length(p) < 1e-3); }
fn disc(p: vec3f, r: f32, h: f32, round: f32) -> f32 { let q = vec2f(length(p.yz) - r + round, abs(p.x) - h + round); return min(max(q.x, q.y), 0.0) + length(max(q, vec2f(0.0))) - round; }   // 축이 x 를 따르는 둥근 판
fn rod(p: vec3f, a: vec3f, b: vec3f, r: f32) -> f32 { let ab = b - a; let t = clamp(dot(p - a, ab) / dot(ab, ab), 0.0, 1.0); return length(p - a - ab * t) - r; }
fn cone(p: vec3f, a: vec3f, b: vec3f, r1: f32, r2: f32) -> f32 {   // a 에서 b 까지의 둥근 뿔
  let ba = b - a; let l2 = dot(ba, ba); let rr = r1 - r2; let a2 = l2 - rr * rr; let il2 = 1.0 / l2; let pa = p - a; let y = dot(pa, ba); let z = y - l2; let c = pa * l2 - ba * y; let x2 = dot(c, c); let y2 = y * y * l2; let z2 = z * z * l2; let k = sign(rr) * rr * rr * x2;
  if (sign(z) * a2 * z2 > k) { return sqrt(x2 + z2) * il2 - r2; } if (sign(y) * a2 * y2 < k) { return sqrt(x2 + y2) * il2 - r1; } return (sqrt(x2 * a2 * il2) + y * rr) * il2 - r1;
}
fn block(p: vec3f, b: vec3f, r: f32) -> f32 { let q = abs(p) - b + r; return length(max(q, vec3f(0.0))) + min(max(q.x, max(q.y, q.z)), 0.0) - r; }

fn outer(q: vec2f) -> f32 { ${head.outer} }          // 몸의 바깥 윤곽
fn hole(q: vec2f) -> f32 { ${head.hole} }            // 유리가 끼는 구멍의 가장자리
const DEPTH = ${head.depth ?? 0.82}; const SWELL = ${head.swell ?? 2.35};
const GAP = 0.022; const GLASS_Z = ${head.glassZ ?? 0.12}; const GLASS_D = 0.50; const GLASS_M = ${(head.glassM ?? 3.6).toFixed(2)}; const BEVEL = 0.05;
fn extra(p: vec3f, d0: f32) -> f32 { var d = d0; ${head.extra || ''} return d; }
fn shell(p: vec3f) -> f32 {
  let body = puff(p, outer(p.xy), DEPTH, SWELL);
  let cut = max(away(length(p.xy - vec2f(${head.at?.[0] ?? 0}, ${head.at?.[1] ?? 0})), hole(p.xy)) * 0.9, -0.12 - p.z);
  return extra(p, smax(body, -cut, BEVEL));
}
fn glass(p: vec3f) -> f32 {
  let q = p - vec3f(${head.at?.[0] ?? 0}, ${head.at?.[1] ?? 0}, GLASS_Z); let g = hole(p.xy) / (1.0 - GAP);
  let f = pow(pow(g, GLASS_M) + pow(abs(q.z) / GLASS_D, GLASS_M), 1.0 / GLASS_M);
  return max(away(length(q), f) * 0.62, -0.1 - q.z);
}
fn both(p: vec3f) -> vec2f { let s = shell(p); let g = glass(p); return select(vec2f(g, 1.0), vec2f(s, 0.0), s < g); }
fn normal(p: vec3f, id: f32) -> vec3f {
  let e = 0.0012; var n = vec3f(0.0); let k = array<vec3f, 4>(vec3f(1.0, -1.0, -1.0), vec3f(-1.0, -1.0, 1.0), vec3f(-1.0, 1.0, -1.0), vec3f(1.0, 1.0, 1.0));
  for (var i = 0; i < 4; i++) { let q = p + k[i] * e; n += k[i] * select(glass(q), shell(q), id < 0.5); }
  return normalize(n);
}
fn march(ro: vec3f, rd: vec3f, far: f32) -> vec2f {
  var t = 0.0; for (var i = 0; i < 170; i++) { let h = both(ro + rd * t); if (h.x < 0.0005) { return vec2f(t, h.y); } t += h.x; if (t > far) { return vec2f(-1.0, 0.0); } }
  return vec2f(t, select(0.0, 2.0, hole((ro + rd * t).xy) < 1.03));   // 유리 옆의 좁은 틈에서 길을 잃었다 - 검정이다
}

// 방 - 위와 앞은 밝고 아래는 어둡다. 몸은 이것을 부드러운 빛으로 본다
fn room(d: vec3f) -> f32 {
  let up = smoothstep(-0.92, 0.06, d.y); let lamp = 0.16 * pow(max(0.0, dot(d, normalize(vec3f(-0.10, 0.72, 0.68)))), 3.0);
  return mix(0.10, 0.90, up) + lamp;
}
fn box2(x: f32, a: f32, b: f32, s: f32) -> f32 { return smoothstep(a - s, a + s, x) * (1.0 - smoothstep(b - s, b + s, x)); }
// 유리에 비치는 것 - 카메라 뒤의 옅고 긴 판, 왼쪽 위의 창, 오른쪽의 가는 띠
fn studio(r: vec3f) -> vec3f {
  let panel = 0.60 * smoothstep(-0.36, -0.10, r.x) * (1.0 - smoothstep(0.52, 0.86, r.x)) * smoothstep(-0.52, 0.22, r.y) * (1.0 - 0.45 * smoothstep(0.15, 0.95, r.y)) * smoothstep(-0.5, 0.1, r.z);
  let cut = smoothstep(0.65, 0.67, length(r.xy - vec2f(0.55, 0.45)));
  let window = 4.4 * cut * smoothstep(0.38, 0.40, r.y + 0.22 * r.x) * (1.0 - smoothstep(-0.06, 0.16, r.x)) * smoothstep(-0.62, -0.50, r.z) * mix(0.35, 1.0, smoothstep(-0.95, -0.20, r.x));
  let rim = smoothstep(-0.86, -0.76, r.z) * (1.0 - smoothstep(-0.52, -0.42, r.z)); let strip = 1.25 * rim * (smoothstep(0.25, 0.60, r.x) * smoothstep(-0.55, -0.15, r.y) + 0.7 * smoothstep(0.25, 0.65, -r.x) * smoothstep(-0.55, 0.10, r.y));
  return vec3f(panel * 0.96, panel, panel * 1.04) + vec3f(window + strip) + vec3f(0.10, 0.11, 0.14) * mix(0.10, 1.0, smoothstep(-0.75, 0.05, r.y));
}
fn around(n: vec3f) -> vec3f { let z = 1.0 - 2.0 * rand(); let a = 6.2831853 * rand(); let r = sqrt(max(0.0, 1.0 - z * z)); return normalize(n + vec3f(r * cos(a), r * sin(a), z) * 0.9995); }

@compute @workgroup_size(8, 8) fn main(@builtin(global_invocation_id) id: vec3u) {
  if (id.x >= job.size.x || id.y >= job.size.y) { return; }
  let k = id.y * job.size.x + id.x; rng = (k * 9781u + job.seed * 6271u) ^ (job.seed * 26699u); let _a = rand(); let _b = rand();
  var sum = film[k * 2u]; var tint = film[k * 2u + 1u];
  for (var s = 0u; s < job.spp; s++) {
    let px = (vec2f(id.xy) + 0.5 + (vec2f(rand() + rand(), rand() + rand()) - 1.0) * 0.75) / vec2f(job.size) * 2.0 - 1.0;
    var ro = vec3f(px.x, -px.y, 1.6); var rd = vec3f(0.0, 0.0, -1.0); var h = march(ro, rd, 3.2);
    sum.w += 1.0;
    if (h.x < 0.0) { continue; }
    if (h.y > 1.5) { tint += vec4f(0.0025, 0.0025, 0.003, 1.0); continue; }
    let first = h.y; var p = ro + rd * h.x; var n = normal(p, h.y);
    if (first > 0.5 && length(p.xy - vec2f(${head.at?.[0] ?? 0}, ${head.at?.[1] ?? 0})) < 0.012) { n = vec3f(0.0, 0.0, 1.0); }
    if (first > 0.5) {
      // 검은 유리 - 비치는 것뿐이고 안에서 나오는 빛은 거의 없다
      let c = max(0.0, -dot(rd, n)); let f = 0.045 + 0.955 * pow(1.0 - c, 5.0); let r = reflect(rd, n);
      let l = vec3f(0.0035, 0.0036, 0.0042) + studio(r) * min(f, 0.16);
      tint += vec4f(l, 1.0); continue;
    }
    // 몸 - 얇은 막을 입힌 부드럽고 광 없는 플라스틱
    var light = 0.0; var through = 1.0;
    for (var bounce = 0; bounce < 5; bounce++) {
      let c = max(0.0, -dot(rd, n)); let f = (0.035 + 0.30 * pow(1.0 - c, 5.0)) * smoothstep(1.0, 1.10, hole(p.xy)); let coat = rand() < f; let paint = mix(0.02, 0.80, smoothstep(0.985, 1.03, hole(p.xy))); var d: vec3f;
      if (coat) { d = normalize(reflect(rd, n) + around(n) * 0.42); if (dot(d, n) <= 0.0) { d = around(n); } } else { d = around(n); through *= select(0.80, paint, p.z > -0.1); }
      let q = p + n * 0.003; let m = march(q, d, 2.5);
      if (m.y > 1.5) { break; }
      if (m.x < 0.0) { light += through * room(d) * select(1.0, 1.35, coat); break; }
      p = q + d * m.x; n = normal(p, m.y); rd = d;
      if (m.y > 0.5) { through *= 0.05; }
    }
    sum.x += light; sum.y += 1.0;
  }
  film[k * 2u] = sum; film[k * 2u + 1u] = tint;
}`

let gpu = null
export async function shoot(head, { size = 512, spp = 256, step = 16 } = {}) {
  gpu ||= await (await navigator.gpu.requestAdapter({ powerPreference: 'high-performance' })).requestDevice({ requiredLimits: { maxStorageBufferBindingSize: 1 << 27 } })
  const module = gpu.createShaderModule({ code: WGSL(head) }), info = await module.getCompilationInfo(), bad = info.messages.filter((m) => m.type === 'error')
  if (bad.length) throw new Error(bad.map((m) => `${m.lineNum}: ${m.message}`).join('\n'))
  const pipe = await gpu.createComputePipelineAsync({ layout: 'auto', compute: { module, entryPoint: 'main' } }), bytes = size * size * 32
  const film = gpu.createBuffer({ size: bytes, usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_SRC }), job = gpu.createBuffer({ size: 16, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST }), out = gpu.createBuffer({ size: bytes, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST })
  const group = gpu.createBindGroup({ layout: pipe.getBindGroupLayout(0), entries: [{ binding: 0, resource: { buffer: job } }, { binding: 1, resource: { buffer: film } }] })
  for (let k = 0; k < Math.ceil(spp / step); k++) {
    gpu.queue.writeBuffer(job, 0, new Uint32Array([size, size, step, k + 1]))
    const e = gpu.createCommandEncoder(), c = e.beginComputePass(); c.setPipeline(pipe); c.setBindGroup(0, group); c.dispatchWorkgroups(Math.ceil(size / 8), Math.ceil(size / 8)); c.end()
    gpu.queue.submit([e.finish()]); await gpu.queue.onSubmittedWorkDone()
  }
  const e = gpu.createCommandEncoder(); e.copyBufferToBuffer(film, 0, out, 0, bytes); gpu.queue.submit([e.finish()]); await out.mapAsync(GPUMapMode.READ)
  const raw = new Float32Array(out.getMappedRange().slice(0)); out.unmap(); film.destroy(); job.destroy(); out.destroy()
  return raw
}
