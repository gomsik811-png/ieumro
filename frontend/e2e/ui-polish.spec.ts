import { expect, test, type Page } from '@playwright/test'

const password = process.env.DEMO_PASSWORD ?? 'mock'

async function login(page: Page, username: string) {
  await page.goto('/login')
  await page.getByLabel('아이디', { exact: true }).fill(username)
  await page.getByLabel('비밀번호', { exact: true }).fill(password)
  await page.getByRole('button', { name: '로그인', exact: true }).click()
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible()
}

async function fitsViewport(page: Page) {
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)
}

test('모션 줄이기와 키보드 초점은 로그인 화면에서 유지된다', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/login')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('아이디', { exact: true })).toBeFocused()
  const focus = await page.getByLabel('아이디', { exact: true }).evaluate((input) => {
    const style = getComputedStyle(input)
    return style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0
  })
  expect(focus).toBe(true)
  const animated = await page.evaluate(() => {
    return document.getAnimations().filter((animation) => {
      const timing = animation.effect?.getComputedTiming()
      return animation.playState === 'running' && timing && Number(timing.duration) > 50
    }).length
  })
  expect(animated).toBe(0)
  await fitsViewport(page)
})

test('기사 메뉴는 좁은 화면에서도 잘리고 겹치지 않는다', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 })
  await login(page, 'd3')
  const nav = page.getByRole('navigation', { name: '기사 메뉴' })
  await expect(nav).toBeVisible()
  const links = nav.getByRole('link')
  await expect(links).toHaveCount(5)
  const bounds = await links.evaluateAll((items) => items.map((item) => {
    const r = item.getBoundingClientRect()
    return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, height: r.height }
  }))
  for (let i = 0; i < bounds.length; i++) {
    const b = bounds[i]!
    expect(b.height).toBeGreaterThanOrEqual(44)
    expect(b.left).toBeGreaterThanOrEqual(0)
    expect(b.right).toBeLessThanOrEqual(360)
    expect(b.bottom).toBeLessThanOrEqual(780)
    if (i > 0) expect(b.left).toBeGreaterThanOrEqual(bounds[i - 1]!.right - 1)
  }
  await fitsViewport(page)
  await page.goto('/driver/me')
  await expect(nav.locator('[aria-current="page"]')).toHaveCount(1)
  await expect(nav.locator('[aria-current="page"]')).toHaveAttribute('href', '/driver/me')
  await fitsViewport(page)
})

test('화주 등록 화면은 모바일과 넓은 화면에서 주요 조작을 유지한다', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page, 'shipper')
  await page.goto('/shipper/requests/new')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await expect(page.getByLabel('중량(kg)', { exact: true })).toBeVisible()
  await expect(page.getByLabel('운임(원)', { exact: true })).toBeVisible()
  await fitsViewport(page)
  await page.setViewportSize({ width: 1280, height: 900 })
  await expect(page.getByRole('navigation', { name: '요청 목록' })).toBeVisible()
  await expect(page.getByLabel('중량(kg)', { exact: true })).toBeVisible()
  await fitsViewport(page)
})
