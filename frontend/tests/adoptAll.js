// 앱은 열릴 때마다 `POST /api/registry/roster/adopt-all` 을 한 번 부른다(D498) - 시험에서는 페이지를 여는 일이 곧 앱이 열리는 일이다.
// 진짜 호출은 이 PC 를 훑는 일이라 mock 서버에서도 한 번에 2~7초가 걸린다. 가짜 로스터로 화면을 재는 시험이 그것을 부르면 뜻 없는 스캔이 서버에 쌓이고,
// 그 꼬리가 다음 시험의 첫 읽기(`GET /api/registry/models`)를 5초 넘게 붙잡는다(agent-catalog 의 연이은 시험이 그랬다 - 같은 파일에서 스텁만 얹으면 사라진다).
// 로스터를 가로채는 시험은 이 문도 같이 가로챈다. 등록 자체를 재는 시험(auto-register · first-run · roster-trust · agents-setup-band)은 자기 스텁을 직접 둔다.
export async function stubAdoptAll(page, added = []) {
  await page.route('**/api/registry/roster/adopt-all', (route) => route.fulfill({
    json: { added, skipped: [], errors: [], disabled_models: [] },
  }))
}
