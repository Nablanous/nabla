// 비교값은 JSON 타입을 유지한다. 숫자의 미완성 입력만 폼 상태로 보관하고 저장 전에 거절한다.
export const VALUE_LABELS = { string: 'Text', number: 'Number', boolean: 'True or false', null: 'No value', array: 'List', object: 'Fields' }

export function valueField(value) {
  if (value === null) return { type: 'null' }
  if (Array.isArray(value)) return { type: 'array', items: value.map(valueField) }
  if (typeof value === 'object') return { type: 'object', items: Object.entries(value).map(([name, child]) => ({ name, field: valueField(child) })) }
  return { type: typeof value, value: typeof value === 'number' ? String(value) : value }
}

export function emptyValueField(type) {
  return valueField(({ string: '', number: 0, boolean: false, null: null, array: [], object: {} })[type])
}

export function fieldValue(field) {
  if (field.type === 'null') return null
  if (field.type === 'number') {
    const number = Number(field.value)
    if (!String(field.value).trim() || !Number.isFinite(number)) throw new Error('Enter a valid number')
    return number
  }
  if (field.type === 'array') return field.items.map(fieldValue)
  if (field.type === 'object') {
    if (new Set(field.items.map((item) => item.name)).size !== field.items.length) throw new Error('Field names must be unique')
    return Object.fromEntries(field.items.map((item) => [item.name, fieldValue(item.field)]))
  }
  return field.value
}

export function expectedValueText(value) {
  if (value === null) return 'no value'
  if (typeof value === 'string') return `"${value}"`
  if (Array.isArray(value)) return `List (${value.map(expectedValueText).join(', ')})`
  if (typeof value === 'object') return `Fields (${Object.entries(value).map(([name, child]) => `${name}: ${expectedValueText(child)}`).join(', ')})`
  return String(value)
}
