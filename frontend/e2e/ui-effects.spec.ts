import { expect, test, type Page } from '@playwright/test'

// 시각 효과 자체는 실제 운임·기사 데이터 없이 재현할 수 있다.
test.skip(process.env.E2E_MODE !== 'mock', '모의 자료를 사용하는 화면 효과 검증')

async function login(page: Page, username: string) {
  await page.goto('/login?reset')
  await page.locator('input[name="username"]').fill(username)
  await page.locator('input[name="password"]').fill('mock')
  await page.locator('button.ui-action-primary[type="submit"]').click()
  await expect(page.locator('.ui-shell')).toBeVisible()
}

const noHorizontalScroll = (page: Page) =>
  expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)

test('모바일 기사 화면은 조작 피드백과 모달 배치를 유지한다', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await login(page, 'd3')
  await page.goto('/driver/calls')
  const card = page.locator('a.ui-order-card').first()
  await expect(card).toBeVisible()
  await expect(page.locator('.ui-nav a[aria-current="page"]')).toHaveCSS('background-image', /linear-gradient/)
  await expect(card).toHaveCSS('box-shadow', /rgba?\(/)
  await noHorizontalScroll(page)
  await card.click()
  await page.locator('.ui-footer button.ui-action-primary').click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toBeVisible()
  await expect(dialog).toHaveCSS('animation-name', 'ui-dialog-rise')
  await expect.poll(async () => {
    const box = await dialog.boundingBox()
    return Math.round((box?.y ?? 0) + (box?.height ?? 0))
  }).toBe(844)
  await noHorizontalScroll(page)
})

test('모션 감소 설정은 진입·누름 동작을 끄지만 키보드 초점과 상태 구분을 유지한다', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/login?reset')
  await expect(page.locator('.ui-brand')).toHaveCSS('animation-name', 'none')
  const input = page.locator('input[name="username"]')
  await expect(input).toHaveCSS('transition-duration', '0s')
  await page.keyboard.press('Tab')
  await expect(input).toBeFocused()
  await expect(input).toHaveCSS('outline-style', 'solid')
  await expect(input).toHaveCSS('outline-width', '3px')
  const button = page.locator('button.ui-action-primary[type="submit"]')
  await expect(button).toHaveCSS('transition-duration', '0s')
  await noHorizontalScroll(page)
  await login(page, 'd3')
  await page.goto('/driver/calls')
  await page.locator('a.ui-order-card').first().click()
  await page.locator('.ui-footer button.ui-action-primary').click()
  await expect(page.getByRole('alertdialog')).toHaveCSS('animation-name', 'none')
  await noHorizontalScroll(page)
})

test('넓은 화주 화면은 입력 카드와 필터 시각 효과를 적용하고 가로 스크롤이 없다', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page, 'shipper')
  await page.goto('/shipper/requests/new')
  await expect(page.locator('form')).toBeVisible()
  await expect(page.locator('form')).toHaveCSS('box-shadow', /rgba?\(/)
  await expect(page.locator('.ui-filter[aria-pressed="true"]')).toHaveCSS('box-shadow', /rgba?\(/)
  await noHorizontalScroll(page)
})
