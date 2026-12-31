import { expect, test, type BrowserContext } from '@playwright/test'

// A22 → A23 → A06 / A07. 새 시연 DB에서만 실행한다.
test.skip(process.env.E2E_MODE === 'mock', '실제 추천 서버와 DB 검증')
const password = process.env.DEMO_PASSWORD ?? 'mock'

async function login(context: BrowserContext, username: string) {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('아이디').fill(username)
  await page.getByLabel('비밀번호').fill(password)
  await page.getByRole('button', { name: '로그인' }).click()
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible()
  return page
}

test('1042 시간대 비교와 자동 추천 콜 일시 중단·수락', async ({context}) => {
  const shipper = await login(context, 'shipper')
  const driver = await login(context, 'a')
  await shipper.goto('/shipper/requests/1042')
  await expect(shipper.getByText('적격 기사 0명')).toBeVisible()
  await expect(shipper.getByText('적격 기사 1명')).toBeVisible()
  await expect(shipper.getByText('적격 기사 2명')).toBeVisible()
  await expect(shipper.getByText('상차 시각까지 도착 불가')).toBeVisible()
  await shipper.getByRole('heading',{name:'시간대별 배차 가능 기사'}).locator('..').screenshot({path:test.info().outputPath('1042-slots.png')})
  await shipper.getByText('적격 기사 1명').locator('..').getByRole('button', {name:'이 시각으로 찾기'}).click()
  await expect(shipper.getByText('추천 콜을 공개하고 있습니다')).toBeVisible()
  await driver.goto('/driver/offers')
  await expect(driver.getByRole('button', {name:'수락', exact:true})).toBeVisible()
  await driver.screenshot({path:test.info().outputPath('1042-offer.png')})
  await driver.getByRole('switch').click()
  await expect(driver.getByText('콜 받기가 꺼져 있습니다.')).toBeVisible()
  await expect(driver.getByRole('button', {name:'수락', exact:true})).toHaveCount(0)
  await expect(shipper.getByRole('heading',{name:'추천 콜을 일시 보류했습니다'})).toBeVisible()
  await expect(shipper.getByText(/복원 대기 기한/)).toBeVisible()
  await expect(shipper.getByRole('button',{name:'현재 시각으로 다시 찾기'})).toHaveCount(0)
  await shipper.screenshot({path:test.info().outputPath('1042-paused.png')})
  await driver.getByRole('switch').click()
  await expect(driver.getByRole('button', {name:'수락', exact:true})).toBeVisible()
  await expect(shipper.getByText('추천 콜을 공개하고 있습니다')).toBeVisible()
  driver.once('dialog', dialog => dialog.accept())
  await driver.getByRole('button', {name:'수락', exact:true}).click()
  await expect(driver).toHaveURL(/driver\/trip/)
  await expect(shipper.getByText('서명 필요', {exact:true}).first()).toBeVisible()
})

test('1043 배차 보류: 막힌 이유를 보고 콜 목록에 올려 기다릴 수 있다', async ({ context }) => {
  const shipper = await login(context, 'shipper')
  await shipper.goto('/shipper/requests/1043')
  await shipper.getByRole('button', { name: '현재 시각으로 다시 찾기' }).click()
  await expect(shipper.getByRole('heading', { name: '가능한 기사가 없어 배차를 보류했습니다' })).toBeVisible()
  await expect(shipper.getByText('광주 북구 → 강릉 구간을 운행하는 기사가 없습니다.')).toBeVisible()
  await expect(shipper.getByRole('link', { name: /요청 1043/ })).toContainText('배차 보류')
  await shipper.getByRole('link', { name: '콜 목록에 올려 기다리기' }).click()
  await expect(shipper.getByLabel('배차 방식')).toHaveValue('DIRECT')
  await expect(shipper.getByLabel('운임(원)')).toHaveValue('500000')
})
