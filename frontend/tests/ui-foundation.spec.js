// 공용 UI 층(ui-overhaul §5 · §6)을 실제 브라우저에서 잰다 - 높이 눈금 · 두 판의 토큰 · 글 빛의 지연과 움직임 줄이기 · 바쁜 단추의 원 · 스위치 · 세그먼트의 키보드.
// 높이와 토큰은 앱의 진짜 스타일시트로 재야 하므로 앱을 연 뒤 그 문서에 부품 클래스를 단 요소를 심어 잰다 - 서버 자료에 기대지 않는다.
// 앱 화면이 필요한 둘(세그먼트 · 스위치)은 API 를 스텁으로 답하고 아무것도 쓰지 않는다.
import { test, expect } from './nablaTest.js'
import { openStudio } from './agentHub.js'
import { openAgents, stubAgentsTab } from './agentsTab.js'
import { railItem } from './frame.js'
import { ROSTER, STATUSES, TEAMS, stubTeams } from './agentHubFixtures.js'

const THEMES = ['light', 'dark']

// 새 색 토큰이 두 판 모두 브라우저에 닿는가 - Tailwind 는 쓰이지 않는 `@theme` 변수를 걷으므로(밝은 판 값이 빠졌던 일) `@theme static` 이 그것을 막는다
const TOKENS = {
  light: { '--color-edge': '#86868e', '--color-agent-1': '#2f6fd6', '--color-agent-5': '#6c4289', '--color-agent-8': '#d35180' },
  dark: { '--color-edge': '#62677a', '--color-agent-1': '#3987e5', '--color-agent-5': '#6061a6', '--color-agent-8': '#c3496d' },
}

// 앱의 첫 설정 응답이 늦게 와도 이 시험이 고른 판을 바꾸지 않게 한다.
async function openThemeSample(page) {
  await page.route('**/api/settings', (route) => route.fulfill({ json: {} }))
  await page.goto('/')
}

async function setTheme(page, theme) {
  await page.evaluate((t) => { document.documentElement.dataset.theme = t }, theme)
}

// 문서에 요소를 심는다 - 부품 클래스는 `@layer components` 안이라 쓰는 곳이 없어도 늘 스타일시트에 있다
async function plant(page, markup) {
  await page.evaluate((html) => {
    document.getElementById('ui-foundation-plant')?.remove()
    const host = document.createElement('div')
    host.id = 'ui-foundation-plant'
    host.style.cssText = 'position:fixed;left:0;top:0;width:1000px;display:flex;flex-wrap:wrap;align-items:flex-start;gap:8px;padding:8px;z-index:2147483000;background:var(--color-bg)'
    host.innerHTML = html
    document.body.appendChild(host)
  }, markup)
}

const box = (page, selector) => page.evaluate((s) => {
  const r = document.querySelector(s).getBoundingClientRect()
  return { w: Math.round(r.width * 100) / 100, h: Math.round(r.height * 100) / 100 }
}, selector)

const ICON = '<svg width="14" height="14" viewBox="0 0 14 14"><rect width="14" height="14"/></svg>'

for (const theme of THEMES) {
  test(`controls follow the 24 / 28 / 32 px scale in the ${theme} theme`, async ({ page }) => {
    await openThemeSample(page)
    await setTheme(page, theme)
    // `btn-lg` 는 제 줄에 둔다 - 같은 부모의 보조 · 고스트 · 위험 단추는 창 아래 줄 규칙(index.css)으로 같은 높이가 되어 기본 눈금을 잴 수 없다
    await plant(page, `
      <button id="b-sm" class="btn-primary btn-sm">Small</button>
      <button id="b-md" class="btn-secondary">Default</button>
      <div><button id="b-lg" class="btn-ghost btn-lg">Large</button></div>
      <button id="b-danger" class="btn-danger">Delete</button>
      <button id="b-icon" class="btn-secondary btn-sm">${ICON} With icon</button>
      <div><button id="b-beside" class="btn-secondary">Keep</button> <button id="b-beside-lg" class="btn-primary btn-lg">Remove</button></div>
      <div class="empty-action"><button id="b-empty" class="btn-primary">Add agent</button></div>
      <div class="empty-action"><button id="b-empty-sm" class="btn-secondary btn-sm">Small kept</button></div>
      <input id="i-md" class="input" style="width:140px" />
      <input id="i-lg" class="input input-lg" style="width:140px" />
      <select id="s-md" class="input" style="width:120px"><option>One</option></select>
      <button id="ib-sm" class="icon-btn" aria-label="Small icon">${ICON}</button>
      <button id="ib-md" class="icon-btn" data-size="md" aria-label="Medium icon">${ICON}</button>
      <button id="chip" class="chip-button">Chip button</button>`)
    const heights = {}
    for (const id of ['b-sm', 'b-md', 'b-lg', 'b-danger', 'b-icon', 'b-beside', 'b-beside-lg', 'b-empty', 'b-empty-sm', 'i-md', 'i-lg', 's-md', 'ib-sm', 'ib-md', 'chip']) {
      heights[id] = (await box(page, `#${id}`)).h
    }
    // 버튼 두 단(Paseo 포인터 기준: sm 28 · 기본/lg 32) · 위험 단추도 같은 눈금 · 아이콘이 든 단추도 같은 높이
    expect(heights['b-sm']).toBe(28)
    expect(heights['b-md']).toBe(32)
    expect(heights['b-lg']).toBe(32)
    expect(heights['b-danger']).toBe(32)
    expect(heights['b-icon']).toBe(28)
    // 창 아래 줄 - 주 동작(btn-lg) 옆의 보조 단추는 같은 높이다
    expect(heights['b-beside']).toBe(32)
    expect(heights['b-beside-lg']).toBe(32)
    // 빈 화면의 동작은 기본 단추(32px)이고, 호출부가 `btn-sm` 을 직접 주면 그 크기(28px)를 지킨다
    expect(heights['b-empty']).toBe(32)
    expect(heights['b-empty-sm']).toBe(28)
    // 입력칸 28 · 넉넉한 칸 32 · 셀렉트도 28
    expect(heights['i-md']).toBe(28)
    expect(heights['i-lg']).toBe(32)
    expect(heights['s-md']).toBe(28)
    // 아이콘 단추의 정사각 칸은 둘뿐이다
    expect(await box(page, '#ib-sm')).toEqual({ w: 24, h: 24 })
    expect(await box(page, '#ib-md')).toEqual({ w: 28, h: 28 })
    // 누를 수 있는 칩은 24px 이상이다(WCAG 2.5.8)
    expect(heights.chip).toBeGreaterThanOrEqual(24)
  })

  test(`the new color tokens reach the browser in the ${theme} theme`, async ({ page }) => {
    await openThemeSample(page)
    await setTheme(page, theme)
    const got = await page.evaluate((names) => Object.fromEntries(names.map((n) => [n, getComputedStyle(document.documentElement).getPropertyValue(n).trim().toLowerCase()])),
      [...Object.keys(TOKENS[theme]), '--control-sm', '--control-md', '--control-lg', '--dur', '--ease-out'])
    for (const [name, value] of Object.entries(TOKENS[theme])) expect(got[name], name).toBe(value)
    expect([got['--control-sm'], got['--control-md'], got['--control-lg']]).toEqual(['1.5rem', '1.75rem', '2rem'])
    const ms = (v) => Math.round(v.endsWith('ms') ? Number(v.slice(0, -2)) : Number(v.slice(0, -1)) * 1000)
    expect(ms(got['--dur'])).toBe(180)                                                   // 빌드가 `180ms` 를 `.18s` 로 줄이기도 한다
    expect(got['--ease-out'].split('0.').join('.')).toBe('cubic-bezier(.2, 0, 0, 1)')   // 빌드가 앞의 0 을 떼기도 한다
  })
}

test('loading text is plain for the first second, then shimmers', async ({ page }) => {
  await page.goto('/')
  await plant(page, '<span id="t" class="shimmer-text" style="color: rgb(30, 40, 50)">Loading agents</span>')
  const read = () => page.evaluate(() => {
    const cs = getComputedStyle(document.getElementById('t'))
    return { names: cs.animationName, delays: cs.animationDelay, fill: cs.webkitTextFillColor, color: cs.color }
  })
  const first = await read()
  expect(first.names).toBe('shimmer-fill, shimmer-move')
  expect(first.delays).toBe('1s, 1s')
  expect(first.fill).toBe(first.color)                       // 지연 동안에는 글이 평범하게 보인다
  await expect.poll(async () => (await read()).fill, { timeout: 4000 }).toBe('rgba(0, 0, 0, 0)')   // 1초 뒤 빛이 글자 모양으로 비친다
})

test('with reduced motion loading text and skeletons stay still', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  await plant(page, '<span id="t" class="shimmer-text" style="color: rgb(30, 40, 50)">Loading agents</span><span id="sk" class="skeleton" style="display:block;width:80px;height:8px"></span>')
  await page.waitForTimeout(1400)                            // 움직임이 시작됐을 시간이 지난 뒤에도
  const got = await page.evaluate(() => {
    const t = getComputedStyle(document.getElementById('t'))
    const s = getComputedStyle(document.getElementById('sk'))
    return { textAnimation: t.animationName, fill: t.webkitTextFillColor, color: t.color, textImage: t.backgroundImage, skeletonAnimation: s.animationName, skeletonImage: s.backgroundImage }
  })
  expect(got.textAnimation).toBe('none')
  expect(got.fill).toBe(got.color)
  expect(got.textImage).toBe('none')
  expect(got.skeletonAnimation).toBe('none')
  expect(got.skeletonImage).toBe('none')
})

test('a busy button swaps its icon for one spinning circle of the same size and keeps its text and width', async ({ page }) => {
  await page.goto('/')
  await plant(page, `<button id="busy" class="btn-secondary" aria-busy="true">${ICON.replace('<svg', '<svg id="busy-icon"')} Save</button>
                     <button id="idle" class="btn-secondary">${ICON} Save</button>
                     <button id="busy-sm" class="btn-secondary btn-sm" aria-busy="true">${ICON} Save</button>
                     <button id="idle-sm" class="btn-secondary btn-sm">${ICON} Save</button>`)
  const got = await page.evaluate(() => {
    const busy = document.getElementById('busy')
    const before = getComputedStyle(busy, '::before')
    const width = (id) => document.getElementById(id).getBoundingClientRect().width
    return { content: before.content, animation: before.animationName, w: before.width, smallW: getComputedStyle(document.getElementById('busy-sm'), '::before').width,
      widths: ['busy', 'idle', 'busy-sm', 'idle-sm'].map(width), iconDisplay: getComputedStyle(document.getElementById('busy-icon')).display, text: busy.textContent.trim() }
  })
  expect(got.content).toBe('""')
  expect(got.animation).toBe('btn-spin')
  // 원은 그 크기의 아이콘 자리와 같다 - 기본 14px · btn-sm 12px(D733) - 그래서 바빠져도 단추 폭이 그대로다
  expect(got.w).toBe('14px')
  expect(got.smallW).toBe('12px')
  expect(got.widths[0]).toBeCloseTo(got.widths[1], 1)
  expect(got.widths[2]).toBeCloseTo(got.widths[3], 1)
  expect(got.iconDisplay).toBe('none')
  expect(got.text).toBe('Save')
  // 바쁘지 않은 단추에는 원이 없다
  expect(await page.evaluate(() => getComputedStyle(document.getElementById('idle'), '::before').content)).toMatch(/^(none|normal)$/)
})

// 홀로 선 동작(`.btn-solo`, D742 2)도 쉴 때 면 · 테두리 · 그림자가 없다 - 위계는 글이 가른다. 주 동작은 제목색 600 에 앞 아이콘이고, 보조 동작은 흐린 글자(mut)
// 400 으로 물러섰다가 포인터에 공용 덧칠과 본문색이 된다. 단추 줄 안의 주 동작도 그대로 면이 없다. 고른 보기 탭(`aria-current="true"`)은 `on` 덧칠에 600 굵기다
test('a lone action rests without a face, the main one bold with an icon and the other muted, and the chosen view tab is bold', async ({ page }) => {
  await openThemeSample(page)
  await plant(page, `<button id="solo" class="btn-primary btn-lg btn-solo">${ICON}Copy message and open Muse</button>
                     <button id="solo-alt" class="btn-secondary btn-lg btn-solo">Copy by hand</button>
                     <button id="row" class="btn-primary">Done</button>
                     <button id="tab-on" class="btn-ghost" aria-current="true">All</button>
                     <button id="tab-off" class="btn-ghost">Connected</button>`)
  const look = (id) => page.evaluate((i) => {
    const s = getComputedStyle(document.getElementById(i))
    return { face: s.backgroundColor, color: s.color, weight: s.fontWeight, edge: s.borderTopColor, shadow: s.boxShadow }
  }, id)
  // 토큰 값을 같은 문서에서 계산된 색으로 읽는다 - 판마다 다르다
  const token = (prop, value) => page.evaluate(([p, v]) => {
    const probe = document.createElement('i')
    probe.style[p] = v
    document.body.appendChild(probe)
    const c = getComputedStyle(probe)[p === 'background' ? 'backgroundColor' : p]
    probe.remove()
    return c
  }, [prop, value])
  const clear = 'rgba(0, 0, 0, 0)'
  for (const theme of THEMES) {
    await setTheme(page, theme)
    await page.mouse.move(999, 700)
    const head = await token('color', 'var(--color-head)')
    const mut = await token('color', 'var(--color-mut)')
    const ink = await token('color', 'var(--color-ink)')
    const hover = await token('background', 'var(--btn-hover)')
    const on = await token('background', 'var(--btn-on)')
    await expect.poll(() => look('solo')).toEqual({ face: clear, color: head, weight: '600', edge: clear, shadow: 'none' })
    await expect(page.locator('#solo > svg')).toHaveCount(1)
    await expect.poll(() => look('solo-alt')).toEqual({ face: clear, color: mut, weight: '400', edge: clear, shadow: 'none' })
    await expect.poll(async () => (await look('row')).face).toBe(clear)
    await expect.poll(async () => (await look('tab-on')).face).toBe(on)
    await expect.poll(async () => (await look('tab-off')).face).toBe(clear)
    expect(await page.evaluate(() => ['tab-on', 'tab-off'].map((i) => getComputedStyle(document.getElementById(i)).fontWeight))).toEqual(['600', '500'])
    await page.hover('#solo-alt')
    await expect.poll(async () => { const s = await look('solo-alt'); return [s.face, s.color] }).toEqual([hover, ink])
    await page.hover('#solo')
    await expect.poll(async () => (await look('solo')).face).toBe(hover)
  }
})

test('the segmented control is a radio group the arrow keys walk through', async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 900 })
  await stubAgentsTab(page, { roster: ROSTER, statuses: STATUSES })
  await stubTeams(page, TEAMS)
  await openAgents(page)
  // 세그먼트의 사용처 - Studio 머리의 보기 줄(Workflows | Agents | Tools | Skills | Apps). 옛 사용처(Agents 의 Cards · List, 에이전트 상세의 보기 줄)는 D631 · D708 이 걷었다.
  // 보기를 바꾸는 것은 아무것도 쓰지 않는다
  const studio = await openStudio(page)
  const group = studio.getByRole('radiogroup', { name: 'Studio views' })
  const radios = group.getByRole('radio')
  await expect(radios).toHaveText(['Workflows', 'Agents', 'Tools', 'Skills', 'Apps'])
  const first = radios.first()
  const second = radios.nth(1)
  const last = radios.last()
  await expect(first).toHaveAttribute('aria-checked', 'true')
  await expect(second).toHaveAttribute('aria-checked', 'false')
  // 겉(D710) - 채팅 엔진의 고르기 묶음처럼 테두리 없는 옅은 틀(`.seg-tabs`) 안에서 고른 칸만 옅은 그림자(`--seg-shadow`)로 뜨고, 칸은 알약이 아니다
  await expect(group).toHaveClass(/\bseg-tabs\b/)
  await expect(first).toHaveClass(/\bseg-tab\b/)
  const look = await group.evaluate((el) => {
    const probe = document.createElement('i')
    probe.style.boxShadow = 'var(--seg-shadow)'
    document.body.appendChild(probe)
    const lifted = getComputedStyle(probe).boxShadow
    probe.remove()
    const picked = el.querySelector('[role="radio"][aria-checked="true"]')
    return { border: getComputedStyle(el).borderTopWidth, shadow: getComputedStyle(picked).boxShadow, lifted,
      radius: parseFloat(getComputedStyle(picked).borderTopLeftRadius), height: picked.getBoundingClientRect().height }
  })
  expect(look.border).toBe('0px')
  expect(look.shadow).toBe(look.lifted)
  expect(look.radius).toBeGreaterThan(0)
  expect(look.radius).toBeLessThan(look.height / 2)
  // 어두운 판의 고른 칸은 틀보다 밝다(D710 - 채팅 엔진의 고르기 묶음처럼 틀 위에 line2 를 더 짙게 얹는다). panel 면이면 틀에 뚫린 구멍처럼 읽혔다.
  // 둘 다 같은 line2 를 다른 비율로 얹으므로 알파를 견준다
  const dark = await group.evaluate((el) => {
    const root = document.documentElement
    const was = root.getAttribute('data-theme')
    root.setAttribute('data-theme', 'dark')
    const alpha = (c) => {
      const m = c.match(/\/\s*([\d.]+)\s*\)$/) || c.match(/^rgba\([^)]*,\s*([\d.]+)\)$/)
      return m ? Number(m[1]) : 1
    }
    const picked = el.querySelector('[role="radio"][aria-checked="true"]')
    const out = { track: alpha(getComputedStyle(el).backgroundColor), picked: alpha(getComputedStyle(picked).backgroundColor) }
    if (was === null) root.removeAttribute('data-theme')
    else root.setAttribute('data-theme', was)
    return out
  })
  expect(dark.picked).toBeGreaterThan(dark.track)
  // Tab 이 닿는 칸은 고른 칸 하나다(로빙 tabindex)
  await expect(first).toHaveAttribute('tabindex', '0')
  await expect(second).toHaveAttribute('tabindex', '-1')
  await first.focus()
  await page.keyboard.press('ArrowRight')
  await expect(second).toBeFocused()
  await expect(second).toHaveAttribute('aria-checked', 'true')
  await expect(studio).toHaveAttribute('data-mode', 'agents')
  await page.keyboard.press('End')
  await expect(last).toHaveAttribute('aria-checked', 'true')
  await expect(studio).toHaveAttribute('data-mode', 'apps')
  await page.keyboard.press('ArrowRight')                    // 끝에서 처음으로 돌아 나온다
  await expect(first).toBeFocused()
  await expect(first).toHaveAttribute('aria-checked', 'true')
  await page.keyboard.press('ArrowLeft')                     // 처음에서 거꾸로 끝으로
  await expect(last).toBeFocused()
  await expect(last).toHaveAttribute('aria-checked', 'true')
  await page.keyboard.press('Home')
  await expect(first).toHaveAttribute('aria-checked', 'true')
})

test('a switch toggles with the keyboard and keeps its name', async ({ page }) => {
  const policy = { mode: 'none', categories: { delete: false, external_send: false, payment: false, credential_use: false }, rules: [], timeout_sec: 300 }
  await page.route('**/api/approvals/policy', (route) => (route.request().method() === 'GET' ? route.fulfill({ json: policy }) : route.abort()))
  await page.goto('/')
  await railItem(page, 'Settings').click()                    // 레일의 톱니 - 계정 메뉴는 누가 로그인했을 때만 있다(D710)
  await page.getByTestId('settings-nav-approvals').click()   // D670 - 절마다 따로 보인다
  const section = page.getByTestId('approvals-settings')
  const payments = section.getByRole('switch', { name: 'Payments' })
  await expect(payments).toHaveAttribute('aria-checked', 'false')
  await page.waitForLoadState('networkidle')                 // 개발 서버의 StrictMode 가 정책을 두 번 읽는다 - 늦은 둘째 응답이 아래의 편집을 덮지 않게
  await payments.focus()
  await page.keyboard.press('Space')
  await expect(payments).toHaveAttribute('aria-checked', 'true')
  await page.keyboard.press('Space')
  await expect(payments).toHaveAttribute('aria-checked', 'false')
  // 키보드로 닿은 스위치는 파랑 2px 링이 트랙의 알약 모서리를 따른다 - Settings 안에서는 모든 단추처럼 트랙 바깥 1px(settings.css)이다. 밖의 2px 는 이 시험의 끝에서 잰다
  expect(await payments.evaluate((el) => { const s = getComputedStyle(el); return [s.outlineStyle, s.outlineWidth, s.outlineOffset] })).toEqual(['solid', '2px', '1px'])
  // 스위치 칸의 모양(D748): 알약 트랙 30×18(채팅 엔진의 기본 Switch 와 같은 수 · studio-switches.spec.js)에 14px 원 손잡이
  expect(await box(page, '[data-testid="approvals-settings"] [role="switch"]')).toEqual({ w: 30, h: 18 })
  expect(await payments.evaluate((el) => { const knob = getComputedStyle(el, '::after'); return [getComputedStyle(el).borderRadius, knob.borderRadius, knob.width, knob.height] }))
    .toEqual(['9999px', '9999px', '14px', '14px'])
  const color = (token) => page.evaluate((name) => { const probe = document.createElement('i'); probe.style.color = `var(--color-${name})`; document.body.appendChild(probe); const c = getComputedStyle(probe).color; probe.remove(); return c }, token)
  const track = () => payments.evaluate((el) => getComputedStyle(el).backgroundColor)
  // 포인터가 오면 트랙이 한 단 짙어진다(꺼짐 line3 · 켜짐 inv2), 켜지면 주 단추와 같은 무채색 반전 면(D733 · D742 6). 배경은 180ms 에 걸쳐 바뀐다 - 끝난 값을 기다린다
  await payments.hover()
  await expect.poll(track).toBe(await color('line3'))
  await payments.click()
  await expect.poll(track).toBe(await color('inv2'))
  await page.mouse.move(0, 0)
  await expect.poll(track).toBe(await color('inv'))
  // Settings 밖의 스위치는 전역 링(D118) 그대로 트랙 바깥 2px 다. 마우스로 누른 뒤의 스크립트 초점은 링을 그리지 않아 키를 하나 먼저 누른다
  await plant(page, '<button type="button" class="switch" role="switch" aria-checked="true" aria-label="Planted" id="planted-switch"></button>')
  const planted = page.locator('#planted-switch')
  await page.keyboard.press('Shift')
  await planted.focus()
  expect(await planted.evaluate((el) => { const s = getComputedStyle(el); return [el.matches(':focus-visible'), s.outlineStyle, s.outlineWidth, s.outlineOffset] }))
    .toEqual([true, 'solid', '2px', '2px'])
})

// ── UI 글꼴(D843) · 보조 글자(D197/D124) · 공용 부품 둘째 판(D662) · 단추 아이콘 · 아이콘 선. 소스로 재는 짝은 tests/governance/test_ui_foundation.py 다 ──

test('the UI font is Pretendard for Korean and English, and only the pieces on the screen are read', async ({ page }) => {
  await page.goto('/')
  await plant(page, '<span>에이전트 Agent</span>')
  // 한글과 라틴은 서로 다른 조각이다. 둘 다 앱이 실은 파일이어야 글꼴을 깔지 않은 PC 에서도 같다
  await page.evaluate(() => Promise.all(['에이전트', 'Agent'].map((text) => document.fonts.load('14px "Pretendard Variable"', text))))
  const got = await page.evaluate(() => {
    const named = (name) => [...document.fonts].filter((face) => face.family.replace(/["']/g, '') === name)
    const faces = named('Pretendard Variable')
    return {
      inter: named('Inter Variable').length,
      read: faces.filter((face) => face.status === 'loaded').length,
      all: faces.length,
      family: getComputedStyle(document.body).fontFamily.replace(/"/g, "'"),
    }
  })
  expect(got.inter).toBe(0)
  expect(got.read).toBeGreaterThanOrEqual(2)
  expect(got.read).toBeLessThan(got.all / 2)
  expect(got.family).toBe("'Pretendard Variable', -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, Roboto, Helvetica, Arial, sans-serif")
})

for (const [theme, mut] of [['light', 'rgb(72, 72, 78)'], ['dark', 'rgb(156, 165, 188)']]) {
  test(`secondary text uses the restored D197/D124 token in the ${theme} theme`, async ({ page }) => {
    await openThemeSample(page)
    await setTheme(page, theme)
    await plant(page, '<span id="mut" class="text-mut">Every minute</span>')
    expect(await page.evaluate(() => getComputedStyle(document.getElementById('mut')).color)).toBe(mut)
  })
}

test('the shared parts of the second pass: a 52px pane header, one menu, sentence-case group labels, settings rows and button icons', async ({ page }) => {
  await page.goto('/')
  await plant(page, `
    <div id="ph" class="pane-header" style="width:600px"><h1 class="pane-title">Repository</h1><button class="btn-secondary">Import</button></div>
    <div id="menu" class="menu" style="width:220px">
      <div id="ml" class="menu-label">Recent</div>
      <button id="mi" class="menu-item">${ICON} Duplicate</button>
      <button id="md" class="menu-item" aria-disabled="true">Export team</button>
      <div id="ms" class="menu-sep"></div>
      <button id="mx" class="menu-item danger">Delete</button>
    </div>
    <div id="gl" class="group-label">Used by</div>
    <div class="settings-group" style="width:420px"><div id="sr1" class="settings-row"><span class="settings-row-title">Theme</span></div><div id="sr2" class="settings-row"><span class="settings-row-title">Power</span></div></div>
    <button id="bi-md" class="btn-secondary">${ICON} Default</button>
    <button id="bi-sm" class="btn-secondary btn-sm">${ICON} Small</button>
    <div><button id="bi-lg" class="btn-primary btn-lg">${ICON} Large</button></div>`)
  const got = await page.evaluate(() => {
    const el = (id) => document.getElementById(id)
    const cs = (id) => getComputedStyle(el(id))
    const tone = (token) => { const probe = document.createElement('i'); probe.style.color = `var(--color-${token})`; document.body.appendChild(probe); const c = getComputedStyle(probe).color; probe.remove(); return c }
    const icon = (id) => { const r = el(id).querySelector('svg').getBoundingClientRect(); return [r.width, r.height] }
    return {
      header: el('ph').getBoundingClientRect().height, item: el('mi').getBoundingClientRect().height, radius: cs('mi').borderTopLeftRadius,
      disabled: cs('md').opacity, danger: cs('mx').color, err: tone('err'), surface: cs('menu').backgroundColor, panel: tone('panel'),
      label: [cs('ml').fontSize, cs('ml').fontWeight, cs('ml').textTransform, cs('ml').color],
      group: [cs('gl').fontSize, cs('gl').fontWeight, cs('gl').textTransform, cs('gl').color], mut: tone('mut'),
      row: [cs('sr1').paddingTop, cs('sr1').paddingLeft], dividers: [cs('sr1').borderTopWidth, cs('sr2').borderTopWidth],
      icons: { md: icon('bi-md'), sm: icon('bi-sm'), lg: icon('bi-lg') },
    }
  })
  expect(got.header).toBe(52)                                         // 채팅 엔진의 머리 줄 높이
  expect(got.item).toBe(28)
  expect(got.radius).toBe('4px')
  expect(got.disabled).toBe('0.64')
  expect(got.surface).toBe(got.panel)                                 // 메뉴 판은 하나 - panel 면
  expect(got.danger).toBe(got.err)
  for (const label of [got.label, got.group]) expect(label).toEqual(['12px', '500', 'none', got.mut])
  expect(got.row).toEqual(['12px', '16px'])
  expect(got.dividers).toEqual(['0px', '1px'])                        // 첫 줄 위에는 선이 없고 다음 줄부터 머리카락 선이 가른다
  expect(got.icons).toEqual({ md: [14, 14], sm: [12, 12], lg: [14, 14] })     // 단추 아이콘은 기본 · lg 14px, sm 12px(D733)
})

// D710 · D742 - 채팅 결의 공용 부품을 심어 잰다: 단추 · 입력칸 · 아이콘 단추의 모서리는 크기와 상관없이 8px, 단추의 좌우는 12 · 8 · 12px, 탭 머리는 아래 머리카락 선과
// 좌우 20px, 입력칸의 포커스는 파란 테두리 안쪽의 3px 띠다. 알약이던 부품은 크기의 모서리다(누르는 칩 6 · 뼈대 3 · 2px 막대 0 - 노드 낱말 · 캔버스 상태는 D749 부터 판 없는 글이다).
// 표지(`.chip`)도 D769 부터 판이 없다 - 면 · 테두리 · 여백 · 모서리가 모두 없는 흐린 낱말이고, 상태의 표지도 앞에 점이 없다(D786 - 볼 일은 본문색의 중간 굵기다)
test('the Chat-look parts: 8px controls, Chat padding, a pane header without a line, an inset focus band and no pill radii', async ({ page }) => {
  await page.goto('/')
  await plant(page, `
    <button id="b-md" class="btn-secondary">Default</button>
    <button id="b-sm" class="btn-secondary btn-sm">Small</button>
    <div><button id="b-lg" class="btn-primary btn-lg">Large</button></div>
    <input id="in" class="input" style="width:200px" aria-label="Name" />
    <button id="ib" class="icon-btn" aria-label="More">${ICON}</button>
    <div id="ph" class="pane-header" style="width:600px"><h1 class="pane-title">Agents</h1></div>
    <span id="chip" class="chip">Draft</span>
    <span id="chip-ok" class="chip chip-ok">Ready</span>
    <span id="chip-warn" class="chip chip-warn">Blocked</span>
    <span id="ink" class="text-ink">Ink</span>
    <span id="mut" class="text-mut">Muted</span>
    <button id="cb" class="chip-button">Review</button>
    <div id="sk" class="skeleton" style="width:80px;height:12px"></div>
    <div id="pg" class="progress" style="width:80px"><i style="width:40%"></i></div>`)
  const got = await page.evaluate(() => {
    const cs = (id, part) => getComputedStyle(document.getElementById(id), part)
    const label = cs('chip')
    return {
      label: [label.backgroundColor, label.borderTopWidth, label.borderTopLeftRadius, label.boxShadow, label.paddingLeft, label.paddingRight, label.paddingTop],
      labelColor: label.color === cs('mut').color,
      dots: ['chip', 'chip-ok', 'chip-warn'].map((id) => cs(id, '::before').content),
      attention: [cs('chip-warn').color === cs('ink').color, cs('chip-warn').fontWeight],
      radius: ['b-md', 'b-sm', 'b-lg', 'in', 'ib'].map((id) => cs(id).borderTopLeftRadius),
      padding: ['b-md', 'b-sm', 'b-lg'].map((id) => [cs(id).paddingLeft, cs(id).paddingRight]),
      header: [cs('ph').borderBottomWidth, cs('ph').boxShadow, cs('ph').paddingLeft, cs('ph').paddingRight],
      pills: ['cb', 'sk', 'pg'].map((id) => cs(id).borderTopLeftRadius),
    }
  })
  expect(got.radius).toEqual(['8px', '8px', '8px', '8px', '8px'])
  expect(got.padding).toEqual([['12px', '12px'], ['8px', '8px'], ['12px', '12px']])
  expect(got.header, 'a head and its page share one ground').toEqual(['0px', 'none', '20px', '20px'])
  expect(got.pills).toEqual(['6px', '3px', '0px'])
  expect(got.label).toEqual(['rgba(0, 0, 0, 0)', '0px', '0px', 'none', '0px', '0px', '0px'])
  expect(got.labelColor, 'a label is muted text').toBe(true)
  expect(got.dots).toEqual(['none', 'none', 'none'])
  expect(got.attention).toEqual([true, '500'])
  await page.locator('#in').focus()
  await expect.poll(() => page.locator('#in').evaluate((el) => getComputedStyle(el).boxShadow)).toMatch(/0px 0px 0px 3px inset|inset 0px 0px 0px 3px/)
})

test('icons draw with the chat engine stroke', async ({ page }) => {
  await page.goto('/')
  const nav = page.locator('aside nav[aria-label="Main"]')
  await expect(nav.locator('svg').first()).toBeVisible()
  expect(await nav.locator('svg').evaluateAll((svgs) => [...new Set(svgs.map((svg) => svg.getAttribute('stroke-width')))])).toEqual(['1.75'])
})
