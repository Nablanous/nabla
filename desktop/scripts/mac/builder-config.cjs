'use strict'
// 맥 앱의 포장 설정(D832). 두 판이 같아야 하는 것 - 정체성, 싣는 셸과 층, fuse, 엔진 층의 묶음 - 은 Windows 의 설정(`../builder-config.cjs`)에서 받고 맥에서 다른 것만 적는다.
//
// target 이 폴더(`dir`)인 것은 여기서 서명하지 않기 때문이다. 맥이 아닌 기계에서 짓고, 서명과 배포할 zip 은 `seal.py` 가 낸다. electron-builder 는 이 파일을 스스로 찾지 않는다 -
// `build.mjs` 가 이름으로 준다. 셸의 정체성은 다른 판처럼 `NABLA_DESKTOP_FLAVOR` 가 고른다.
const { configFor } = require('../builder-config.cjs')
const { minimum_system: minimumSystemVersion, updates } = require('../../mac.json')

const artifactFor = (metadataName) => `${metadataName}-mac-arm64.zip`

function macConfigFor(name) {
  const { win, nsis, beforePack, artifactName, publish, extraMetadata, ...shared } = configFor(name)
  return {
    ...shared,
    extraMetadata: { ...extraMetadata, nablaDesktop: { ...extraMetadata.nablaDesktop, updates } },
    directories: { ...shared.directories, output: `release/mac-${name}` },
    files: [...shared.files, 'mac/**/*'],
    extraResources: [...shared.extraResources, { from: 'staging/mac/app-update.yml', to: 'app-update.yml' }],
    npmRebuild: false,
    publish: null,
    // 사람이 쓰는 판만 `nabla-pair:` 링크를 맡는다(src/pair-link.js). macOS 는 이것을 실행할 때가 아니라 Info.plist 에서 읽는다
    ...(name === 'release' ? { protocols: [{ name: 'Nabla', schemes: ['nabla-pair'] }] } : {}),
    mac: {
      target: [{ target: 'dir', arch: ['arm64'] }],
      identity: null,
      icon: 'assets/icon.icns',
      category: 'public.app-category.developer-tools',
      electronLanguages: ['en-US', 'ko'],
      minimumSystemVersion,
      // macOS 가 사람에게 물을 때 함께 보여 주는 글. Electron 이 미리 적어 둔 것 가운데 쓰지 않는 것은 뺀다
      extendInfo: {
        NSAppleEventsUsageDescription: 'A program you run in Nabla, such as a terminal or an agent, wants to control another app.',
        NSCameraUsageDescription: 'A page you opened in a Nabla web tab wants to use the camera.',
        NSMicrophoneUsageDescription: 'You want to speak a message instead of typing it, or a page you opened in a Nabla web tab wants to use the microphone.',
        NSLocalNetworkUsageDescription: 'Nabla connects to your own devices and to models you run on this network.',
        NSAudioCaptureUsageDescription: null,
        NSBluetoothAlwaysUsageDescription: null,
        NSBluetoothPeripheralUsageDescription: null,
      },
    },
  }
}

// electron-builder 는 함수를 내는 설정 파일을 불러 그 값을 쓴다
module.exports = () => macConfigFor(process.env.NABLA_DESKTOP_FLAVOR || 'test')
module.exports.macConfigFor = macConfigFor
module.exports.artifactFor = artifactFor
