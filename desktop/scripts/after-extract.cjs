'use strict'
// electron-builder 의 afterExtract 훅 — Electron 이 함께 주는 파일 가운데 Windows 에서 쓰이지 않는 넷을 뺀다(D875, 눌린 크기 3.3 MB).
//
// - `d3dcompiler_47.dll`: ANGLE(WebGL 의 층)이 셰이더를 짓는 컴파일러다. Windows 10 부터 System32 에 있고, ANGLE 은 곁에 없으면 그것을 쓴다
// - `vk_swiftshader.dll` · 그 `.json` · `vulkan-1.dll`: 소프트웨어로 그리는 Vulkan 이다. 그래픽 장치가 없는 PC 에서도 Windows 는 제 소프트웨어 장치(WARP)로 그린다
//
// 넷 없이 GPU · 소프트웨어 장치 · `--disable-gpu` 에서 화면과 WebGL 이 뜨는 것을 확인했다. WebGPU 가 쓰는 `dxcompiler.dll` · `dxil.dll` 은 남긴다.
// 이름이 바뀌어 찾지 못하면 멈춘다 - 새 Electron 에서는 다시 확인하고 이 목록을 고친다.
const fs = require('node:fs')
const path = require('node:path')

const UNUSED = Object.freeze(['d3dcompiler_47.dll', 'vk_swiftshader.dll', 'vk_swiftshader_icd.json', 'vulkan-1.dll'])

module.exports = async function afterExtract({ appOutDir, electronPlatformName }) {
  if (electronPlatformName !== 'win32') return
  const missing = UNUSED.filter((name) => !fs.existsSync(path.join(appOutDir, name)))
  if (missing.length) throw new Error(`Electron no longer ships ${missing.join(', ')}: check what draws without them and update after-extract.cjs`)
  for (const name of UNUSED) fs.rmSync(path.join(appOutDir, name))
}
module.exports.UNUSED = UNUSED
