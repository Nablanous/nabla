'use strict'
// 앱을 여는 링크 - 페어링 `nabla-pair://relay/v1/…`(D725)과 팀 초대 `nabla-pair://join/v1/…`(D780). 사람이 누르면 OS 가 실행 인자로 넘기고, 셸은 화면이 가져갈 때까지 하나만
// 들고 있는다(새 링크가 앞의 것을 갈음한다). 셸은 잇지도 들어가지도 않는다 - 화면이 Settings › Computers 나 Workspace 의 Join 창에서 사람에게 묻는다. 링크에는 일회용 코드가
// 들어 있어 로그에 적지 않고, 한 번 가져가면 지운다.
// Direct 코드(`nabla-pair://v1/…`)는 받지 않는다 - 그 코드는 아무 주소나 담을 수 있어, 남이 보낸 링크를 누르는 것만으로 모르는 컴퓨터로 이끌 수 있다.
// electron 을 import 하지 않는 순수 모듈이라 node 시험(`desktop/test/pair-link.test.mjs`)이 잰다.

const CHANNELS = Object.freeze({ take: 'pair:take', arrived: 'pair:arrived' })

const SCHEME = 'nabla-pair'
const PAIR = /^nabla-pair:\/\/relay\/v1\/dev_[a-z2-7]{26}\/[0-9A-Za-z]{8}\/?$/
const JOIN = /^nabla-pair:\/\/join\/v1\/dev_[a-z2-7]{26}\/niv_[A-Za-z0-9_-]{43}\/?$/
const isLink = (arg) => PAIR.test(arg) || JOIN.test(arg)

// 사람이 쓰는 릴리스 설치본만 `nabla-pair:` 를 맡는다 - 시험판 · 개발 실행 · 출시 점검(`--user-data-dir` 로 뜬다, #833)은 사람의 레지스트리를 건드리지 않는다.
// `--` 뒤의 글은 Chromium 이 스위치로 읽지 않아, 링크에 스위치를 끼워 넣지 못한다
function registerScheme(app, flavor) {
  if (!app.isPackaged || flavor !== 'release' || app.commandLine.hasSwitch('user-data-dir')) return
  app.setAsDefaultProtocolClient(SCHEME, process.execPath, ['--'])
}

function createPairLinkBridge({ ipcMain, isAppSender, send }) {
  let link = ''
  const guard = (fn) => (event) => {
    if (!isAppSender(event)) throw new Error('not allowed')
    return fn()
  }
  ipcMain.handle(CHANNELS.take, guard(() => {
    const taken = link
    link = ''
    return taken
  }))
  return {
    // 실행 인자에서 링크를 찾아 든다 - Chromium 이 인자의 차례를 바꾸므로 자리를 보지 않는다
    receive(argv) {
      const found = argv.find(isLink)
      if (!found) return
      link = found
      send(CHANNELS.arrived)
    },
    // 다시 띄울 때의 실행 인자 - 화면이 가져간 링크는 빼고, 아무도 안 가져간 링크만 넘긴다. 주소 뒤에 다른 인자가 오면 Electron 이 뜨지 않으므로 끝에 둔다
    relaunchArgs: (argv) => [...argv.filter((arg) => !isLink(arg)), ...(link ? [link] : [])],
  }
}

module.exports = { CHANNELS, createPairLinkBridge, registerScheme }
