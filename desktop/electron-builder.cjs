'use strict'
// electron-builder 가 스스로 찾는 설정(이 이름만 자동으로 읽힌다). 정체성은 `NABLA_DESKTOP_FLAVOR`(없으면 시험)이고, 값은
// `scripts/builder-config.cjs` 의 `configFor` 가 `flavors.json` 에서 만든다(D145). 여기에는 설정 키만 둔다 — 다른 키가 섞이면
// electron-builder 의 설정 스키마가 거절한다.
module.exports = require('./scripts/builder-config.cjs').configFor(process.env.NABLA_DESKTOP_FLAVOR || 'test')
