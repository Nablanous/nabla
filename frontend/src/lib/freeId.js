// 이름에서 짓는 id(D769) - 사람은 이름만 치고 id 는 접힌 Advanced 에만 보인다. 쓸 글자가 없는 이름(한글 이름 따위)도 저장할 수 있게 `fallback` 낱말로 서고,
// 이미 쓰인 id 면 뒤에 번호가 붙는다. 순수 모듈.
const RESERVED = /^(con|prn|aux|nul|com[0-9]|lpt[0-9])$/          // Windows 가 파일 이름으로 쓰지 못하게 하는 말

/** `join` - 낱말 사이의 글자(`_` · `-`) · `max` - 번호가 붙을 자리까지 셈한 길이 */
export function freeId(name, taken = [], { fallback, join = '_', max = 58 }) {
  const trim = (text) => text.replace(new RegExp(`^${join}+|${join}+$`, 'g'), '')
  const slug = trim(trim(String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, join)).slice(0, max)) || fallback
  const base = RESERVED.test(slug) ? `${slug}${join}${fallback}` : slug
  const used = new Set(taken)
  if (!used.has(base)) return base
  let n = 2
  while (used.has(`${base}${join}${n}`)) n += 1
  return `${base}${join}${n}`
}
