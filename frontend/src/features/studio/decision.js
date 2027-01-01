// 편집 중인 빈 칸과 '모름'(null), 아니요(false), 점수 0을 구별한다.
export const ANSWERS = [
  { value: 'predicate', label: 'Yes or no' },
  { value: 'choice', label: 'One of a list' },
  { value: 'score', label: 'Score' },
]
export const example = () => ({ input: '', expect: undefined })
export function decisionDraft(saved) {
  return {
    provider: saved?.provider || '', model: saved?.model || '', type: saved?.type || 'predicate',
    question: saved?.question || '', percent: String(Number(((saved?.threshold ?? 0.8) * 100).toPrecision(15))),
    options: saved?.options?.join('\n') || '', examples: saved?.examples || [example()],
  }
}

export const optionsOf = (draft) => draft.type === 'predicate' ? [] : draft.options.split('\n').map((line) => line.trim())
export const answerWord = (value) => value === null ? 'Unsure' : value === true ? 'Yes' : value === false ? 'No' : String(value)
export const answerText = ({ value, confidence }) => `${answerWord(value)} · ${Math.round(confidence * 100)}% sure`

export function decisionBody(draft) {
  const { provider, model, type, question, percent, examples } = draft
  return { provider, model, type, question, threshold: Number(percent) / 100, options: optionsOf(draft), examples }
}

export function decisionProblems(draft) {
  const { provider, model, type, question, options, examples } = decisionBody(draft)
  const problems = {}
  if (!provider || !model) problems.provider = 'Choose a provider'
  if (!question.trim()) problems.question = 'Enter a question'
  if (!draft.percent || !(+draft.percent >= 0 && +draft.percent <= 100)) problems.percent = 'Use 0 to 100%'
  const max = type === 'score' ? 10 : 255
  if (type !== 'predicate' && (options.length < 2 || options.length > max || options.some((s) => !s || s.length > 128) || new Set(options).size !== options.length)) {
    problems.options = `Use 2 to ${max} distinct lines, up to 128 characters each`
  }
  const valid = (value) => type === 'score' ? Number.isFinite(value) && value >= 0 && value <= options.length - 1
    : type === 'choice' ? options.includes(value) : typeof value === 'boolean'
  if (!examples.length || examples.some(({ input, expect }) => !input.trim() || (expect !== null && !valid(expect)))) {
    problems.examples = 'Fill in each example and its answer'
  }
  return problems
}
