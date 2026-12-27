import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { run, walk } from './lib.mjs'

// 층의 바이트코드를 모은 파일(D781) - 짓는 규칙은 code_pack.py, 읽는 쪽은 backend/codepack.py
export const CODE_PACK = 'code.pack'
export const CODE_PACK_SCRIPT = path.join(path.dirname(fileURLToPath(import.meta.url)), 'code_pack.py')

export function compileLayer(exe, root, layer, targets, extraExclude) {
  // 빈 층에서만 시작한다. uv나 작업자가 남긴 바이트코드를 생성물로 승인하지 않는다.
  for (const file of walk(root)) {
    if (/\.pyc$/i.test(file)) throw new Error(`unexpected bytecode before compilation: ${file}`)
  }
  const exclusions = [/[\\/](?:test|tests)[\\/]/, extraExclude].filter(Boolean).map((pattern) => pattern.source)
  // unchecked-hash(PEP 552) - 같은 소스는 같은 바이트이고, 기동 때 소스를 읽어 해시하지 않는다. 층은 스테이징 뒤에 바뀌지 않고
  // 설치 파일이 소스와 캐시를 함께 바꾼다.
  run(exe, ['-X', 'utf8', '-B', '-m', 'compileall', '-f', '-q', '-s', '.',
    '-p', `nabla/${layer}`, '-x', exclusions.join('|'), '--invalidation-mode', 'unchecked-hash',
    ...targets.map((target) => '.' + path.sep + path.relative(root, target))], { cwd: root })
}

// 컴파일한 바이트코드를 층마다 파일 하나로 옮긴다. `roots` 는 그 층의 `sys.path` 차례이고, `keep` 에 맞는 모듈만 낱개로도 남는다.
// `compiledOnly` 에 맞는 소스는 싣지 않는다 - 바이트코드만 남는다(D801).
export function packLayer(exe, root, roots, keep, compiledOnly = []) {
  run(exe, ['-X', 'utf8', '-B', CODE_PACK_SCRIPT, 'pack', root, ...roots, ...keep.flatMap((pattern) => ['--keep', pattern]),
    ...compiledOnly.flatMap((pattern) => ['--compiled-only', pattern])])
}

// 싣는 앱이 두 층의 꾸러미를 정말 읽는가 - 런타임 층이 낡았으면 여기서 멈춘다.
export function checkPacks(exe, app) {
  run(exe, ['-X', 'utf8', '-B', CODE_PACK_SCRIPT, 'check', app])
}

export function bytecodeFiles(root) {
  const files = {}
  for (const file of walk(root)) {
    const rel = path.relative(root, file).split(path.sep).join('/')
    const pyc = /\.pyc$/i.test(rel)
    if (!pyc && rel !== 'python312.zip' && rel !== CODE_PACK) {
      if (rel.split('/').includes('__pycache__')) throw new Error(`unexpected cache entry: ${rel}`)
      continue
    }
    const data = fs.readFileSync(file)
    if (pyc && (data.length < 16 || data.readUInt32LE(4) !== 1)) throw new Error(`expected unchecked-hash bytecode: ${rel}`)
    files[rel] = crypto.createHash('sha256').update(data).digest('hex')
  }
  return files
}

export function verifyBytecode(root, expected) {
  const files = bytecodeFiles(root)
  if (!expected || Object.keys(files).length !== Object.keys(expected).length ||
      Object.entries(files).some(([rel, hash]) => expected[rel] !== hash)) {
    throw new Error(`staged bytecode differs from its manifest: ${root}`)
  }
}
