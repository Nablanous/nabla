// 시작 승인 창 손잡이 - 스펙 파일이 아니다(testMatch 는 *.spec.js 만 본다).
// 시작 승인(바깥에서 시작한 일 · personal 봇의 팀 실행 요청)이 기다리면 앱이 열리자마자 어느 탭에서든 창이 서고 배경을 덮는다(start-approval.spec.js 가 잰다).
// 그런 요청을 심고 Inbox 의 카드를 재는 스펙은 먼저 창을 `waiting` 번 Decide later 로 미룬다 - 미룬 요청은 Inbox 에 그대로 있고, Inbox 가 보이는 동안 창은 서지 않는다.
// 미룸은 그 앱이 떠 있는 동안만이라 페이지를 다시 읽으면 다시 미뤄야 한다.
import { expect } from '@playwright/test'

export async function decideLater(page, waiting) {
  const dialog = page.getByTestId('start-approval-window')
  for (let n = 0; n < waiting; n += 1) {
    await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: 'Decide later', exact: true }).click()
  }
  await expect(dialog).toHaveCount(0)
}
