// Inbox 의 `News` 가 쓰는 말(D900) - 줄에는 한 문장이 서고, 연 보고에는 같은 말이 두 번 서지 않는다: 답의 첫 문장이 곧 제목이라 본문과 겹친다.
// React · api.js · 브라우저 전역을 쓰지 않는다(tests/node/inbox-news.test.mjs).
import { plainPreview } from './plainPreview.js'
import { routineSource, troubleWords } from './routineReport.js'

// 앞선 판의 회차는 Routine 의 이름이 제목이다 - 무엇이 달라졌는지 말하지 않는다
const nameOnly = (report) => report.title === routineSource(report)?.routine

/** 보낸 이의 이름 - 지운 쪽도 보고에 적힌 이름으로 남는다 */
export const senderName = (report) => report.sender.name || 'Unknown sender'

const firstLine = (text) => String(text || '').trim().split('\n', 1)[0]

// 표지를 걷은 제목. Routine 의 제목은 서버가 이미 걷어서 보낸다(answers.py 의 _plain) - 본문의 첫 줄과 앞이 같으면 다시 걷지 않는다. 걷으면 백틱을 잃은 `__init__` 를 굵은 글로 읽는다
function headline(report, lead) {
  const sent = String(report.title || '').replace(/\s+/g, ' ').trim()
  return sent && lead.startsWith(sent.replace(/…$/, '')) ? sent : plainPreview(sent)
}

/** 줄의 한 문장 - 결과를 내지 못했으면 그 까닭이다 */
export const newsLine = (row) => troubleWords(routineSource(row)) || (nameOnly(row) && plainPreview(row.body_preview))
  || headline(row, plainPreview(firstLine(row.body_preview)))

/** 연 보고의 글 `{title, body}` - 제목이 본문의 첫 줄이면 제목으로만, 첫 줄의 앞부분이면 본문으로만 그린다 */
export function newsText(report) {
  const body = String(report.body || '').trim()
  const first = firstLine(body)
  const lead = plainPreview(first)
  const title = headline(report, lead)
  if (lead === title) return { title, body: body.slice(first.length).trim() }
  return { title: nameOnly(report) || lead.startsWith(title.replace(/…$/, '')) ? '' : title, body }
}

/** 연 보고가 최근 목록에서 빠졌으면 서버의 _newest_first 와 같은 순서로 앞선 보고만 고른다. */
export function earlierReports(reports, report) {
  const index = reports.findIndex((row) => row.id === report.id)
  if (index >= 0) return reports.slice(index + 1)
  const received = report.received_at || ''
  return reports.filter((row) => {
    const at = row.received_at || ''
    return at < received || (at === received && row.id < report.id)
  })
}
