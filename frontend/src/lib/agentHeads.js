// 머리마다 얼굴이 서는 자리(그림 너비의 %)와 크기, 그 유리에 다 들어가지 않아 줄일 얼굴(D856). scripts/agent-heads/make.mjs 가 짓는다 - 손으로 고치지 않는다.
export const HEAD_SEATS = {
  classic: { at: [50, 50.4], size: 1, tight: {} },
  cat: { at: [50, 55.5], size: 1, tight: {} },
  antenna: { at: [50, 58.5], size: 0.95, tight: {} },
  twin: { at: [50, 55], size: 1, tight: {} },
  phones: { at: [50, 53.5], size: 0.94, tight: {} },
  helmet: { at: [50, 53], size: 0.96, tight: { review: 1.07, globe: 1.16, brackets: 1.27, equalizer: 1.22, bolt: 1.23, hash: 1.27, partial: 1.2, braces: 1.25, sum: 1.25, rank: 1.27, sight: 1.21, signal: 1.22, iris: 1.16, funnel: 1.25, integral: 1.21, stairs: 1.25, power: 1.21 } },
  cube: { at: [50, 50], size: 1, tight: {} },
  console: { at: [42.5, 50], size: 0.94, tight: {} },
  egg: { at: [50, 47.5], size: 0.94, tight: {} },
  band: { at: [50, 48.5], size: 0.92, tight: { review: 1.07, iris: 1.21 } },
  port: { at: [50, 50], size: 0.95, tight: { code: 1.2, book: 1.15, chat: 1.25, megaphone: 1.21, flask: 1.12, squeeze: 1.19, hearts: 1.25, equalizer: 1.21, smile: 1.25, pulse: 1.21, focus: 1.18, plus: 1.21, root: 1.2, angles: 1.21, checker: 1.24, iris: 1.24, gems: 1.21, dial: 1.23, stairs: 1.16, arches: 1.19 } },
  hexa: { at: [50, 50], size: 1, tight: { code: 1.22, book: 1.26, flask: 1.26, squeeze: 1.22, brackets: 1.29, focus: 1.22, root: 1.22, checker: 1.29, funnel: 1.32, dial: 1.27, stairs: 1.19, arches: 1.22 } },
}
