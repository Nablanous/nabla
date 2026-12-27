// 로컬 업데이트 피드 — 시험 정체성의 generic 피드(`http://127.0.0.1:47219/`)를 내준다(D145).
// electron-updater 는 범위 요청(Range)으로 받는다 — 단일 범위와 여러 범위를 지원한다. 루프백에만 묶는다.
//
//   node scripts/local-feed.mjs --dir <latest.yml 과 설치 파일이 있는 폴더> [--port 47219] [--rate <KB/s>]
//
// `--rate` 는 응답 본문을 초당 그만큼으로 흘린다(기본은 제한 없음). 루프백으로는 140MB 가 1초대에 끝나 앱의 진행률 표시를 사람도 스모크도
// 볼 수 없다 - 업데이트 스모크(D489)가 받는 동안의 진행률을 잴 수 있게 천천히 내보낸다.
//
// 여러 범위(`bytes=a-b, c-d`)는 206 `multipart/byteranges` 로 답한다(D659, WS14 설계 §9). generic 공급자의 차등 다운로드는 바뀐 블록을 한 요청에 여러 범위로
// 묶어 청하고(electron-updater 의 `multipleRangeDownloader`) multipart 답만 받는다 — 단일 범위만 알던 때 이 피드는 그 청에 파일 전체를 200 으로 주었고,
// 업데이터는 `Content-Type "multipart/byteranges" is expected` 로 거절한 뒤 전체 다운로드로 되돌아갔다(시험 정체성의 차등 다운로드가 한 번도 서지 않았다 —
// WS14-A 의 업데이트 스모크가 찾았다). 본문은 첫 줄이 `--<경계>` 이고 조각 사이가 `\r\n--<경계>` 다(업데이터의 DataSplitter 가 읽는 꼴).
import crypto from 'node:crypto'
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'

import { parseArgs } from './lib.mjs'

// 허용 목록에 dir 을 적는다 — 기본값이 있는 키만 받던 때 `--dir` 가 모르는 인자로 거절됐다(S14 검토 고침부터, S17 스모크가 찾았다)
const args = parseArgs(process.argv.slice(2), { port: '47219' }, ['dir', 'port', 'rate'])
if (typeof args.dir !== 'string') {
  console.error('usage: node scripts/local-feed.mjs --dir <folder> [--port 47219] [--rate <KB/s>]')
  process.exit(2)
}
if (args.rate !== undefined && !(Number(args.rate) > 0)) {
  console.error(`--rate must be a positive number of KB per second, got ${JSON.stringify(args.rate)}`)
  process.exit(2)
}
const root = path.resolve(args.dir)
const RATE = args.rate === undefined ? 0 : Number(args.rate) * 1024            // 초당 바이트, 0 이면 제한 없음
const TYPES = { '.yml': 'text/yaml', '.exe': 'application/octet-stream', '.blockmap': 'application/octet-stream' }

// 읽기 흐름 하나를 응답에 흘리고 다 흘리면 `done` — 응답은 닫지 않는다. RATE 가 있으면 덩어리마다 그만큼의 시간이 지난 뒤에 다음 덩어리를 읽는다.
function pump(stream, res, done) {
  stream.on('end', done)
  if (!RATE) {
    stream.pipe(res, { end: false })
    return
  }
  stream.on('data', (chunk) => {
    stream.pause()
    res.write(chunk)
    setTimeout(() => stream.resume(), (chunk.length / RATE) * 1000)
  })
}

// 받는 쪽이 끊으면 읽기도 멈춘다
function send(stream, res) {
  res.on('close', () => stream.destroy())
  pump(stream, res, () => res.end())
}

// `Range` 머리의 범위들 — 머리가 없거나 바이트 범위가 아니면 null, 하나라도 채울 수 없으면 빈 목록(416). 끝은 포함이다.
function parseRanges(header, size) {
  const m = /^bytes=(.+)$/.exec(header || '')
  if (!m) return null
  const out = []
  for (const part of m[1].split(',')) {
    const r = /^\s*(\d*)-(\d*)\s*$/.exec(part)
    if (!r || (r[1] === '' && r[2] === '')) return []
    const start = r[1] === '' ? size - Number(r[2]) : Number(r[1])
    const end = r[1] === '' || r[2] === '' ? size - 1 : Math.min(Number(r[2]), size - 1)
    if (start < 0 || start > end) return []
    out.push({ start, end })
  }
  return out
}

// multipart 본문의 조각들을 차례로 흘린다 — 글(조각 머리 · 끝 경계)과 파일 범위가 섞인 목록이다
function sendPieces(file, pieces, res) {
  let i = 0
  let current = null
  res.on('close', () => { if (current) current.destroy() })
  const next = () => {
    if (res.destroyed) return
    if (i >= pieces.length) {
      res.end()
      return
    }
    const piece = pieces[i++]
    if (Buffer.isBuffer(piece)) {
      res.write(piece)
      next()
      return
    }
    current = fs.createReadStream(file, { start: piece.start, end: piece.end })
    pump(current, res, next)
  }
  next()
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://feed')
  const name = decodeURIComponent(url.pathname).replace(/^\/+/, '')
  const file = path.resolve(root, name)
  if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
    res.writeHead(404).end()
    console.log(`${req.method} ${url.pathname} 404`)
    return
  }
  const size = fs.statSync(file).size
  const type = TYPES[path.extname(file)] || 'application/octet-stream'
  const ranges = parseRanges(req.headers.range, size)
  if (ranges && !ranges.length) {
    res.writeHead(416, { 'Content-Range': `bytes */${size}` }).end()
    return
  }
  if (ranges && ranges.length === 1) {
    const { start, end } = ranges[0]
    res.writeHead(206, { 'Content-Type': type, 'Content-Length': end - start + 1, 'Content-Range': `bytes ${start}-${end}/${size}`, 'Accept-Ranges': 'bytes' })
    if (req.method === 'HEAD') res.end()
    else send(fs.createReadStream(file, { start, end }), res)
    console.log(`${req.method} ${url.pathname} 206 ${start}-${end}`)
    return
  }
  if (ranges) {
    const boundary = `nabla-feed-${crypto.randomBytes(12).toString('hex')}`
    const pieces = []
    ranges.forEach(({ start, end }, i) => {
      pieces.push(Buffer.from(`${i ? '\r\n' : ''}--${boundary}\r\nContent-Type: ${type}\r\nContent-Range: bytes ${start}-${end}/${size}\r\n\r\n`))
      pieces.push({ start, end })
    })
    pieces.push(Buffer.from(`\r\n--${boundary}--\r\n`))
    const length = pieces.reduce((n, p) => n + (Buffer.isBuffer(p) ? p.length : p.end - p.start + 1), 0)
    res.writeHead(206, { 'Content-Type': `multipart/byteranges; boundary=${boundary}`, 'Content-Length': length, 'Accept-Ranges': 'bytes' })
    if (req.method === 'HEAD') res.end()
    else sendPieces(file, pieces, res)
    const bytes = ranges.reduce((n, r) => n + r.end - r.start + 1, 0)
    console.log(`${req.method} ${url.pathname} 206 ${ranges.length} ranges ${bytes} bytes`)
    return
  }
  res.writeHead(200, { 'Content-Type': type, 'Content-Length': size, 'Accept-Ranges': 'bytes' })
  if (req.method === 'HEAD') res.end()
  else send(fs.createReadStream(file), res)
  console.log(`${req.method} ${url.pathname} 200 ${size}`)
})

server.listen(Number(args.port), '127.0.0.1', () => console.log(`feed ${root} on http://127.0.0.1:${args.port}/${RATE ? ` at ${Number(args.rate)} KB/s` : ''}`))
