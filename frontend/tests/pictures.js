// 그림을 찍는 스펙(*-capture.spec.js)의 공용 기다림(스펙이 아니다 - testMatch 는 *.spec.js 만 본다). 판정은 통과했는데 얼굴이 빠지거나 뼈대 · `Loading …` 이 찍힌 그림이 남지 않게 한다.
import { expect } from '@playwright/test'

/** 보이는 것이 다 그려졌다 - `scope` 의 뼈대와 기다림 글이 걷히고, 글꼴이 오고, 보이는 그림이 모두 풀렸다. 찍으려는 것이 섰는지는 부르는 쪽이 먼저 본다(읽기가 시작되기 전의 빈 화면에도 뼈대는 없다) */
export async function drawn(page, scope = page) {
  await expect(scope.locator('.skeleton, [data-activity="label"]').filter({ visible: true })).toHaveCount(0)
  await page.evaluate(() => document.fonts.ready)
  // `waitForFunction` 은 조건이 돌려준 약속을 기다리지 않는다(약속은 늘 참이다) - 조건은 그 자리에서 답하고, 그림을 푸는 일은 약속을 기다리는 `evaluate` 가 맡는다
  await page.waitForFunction(() => [...document.images].every((img) => !img.checkVisibility() || (img.complete && img.naturalWidth > 0)))
  await page.evaluate(() => Promise.all([...document.images].filter((img) => img.checkVisibility()).map((img) => img.decode().catch(() => {}))))
}
