import { expect, test } from '@playwright/test'
import type { components } from '../src/shared/api/schema'

test.skip(process.env.E2E_MODE === 'mock', '실제 운임 비교와 적재 검사 서버를 사용합니다.')

test('화물 크기·수량을 바꿔도 세 운임과 등록 전 미리보기가 같은 적재 조건을 사용한다', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/login')
  await page.getByLabel('아이디').fill('shipper')
  await page.getByLabel('비밀번호').fill(process.env.DEMO_PASSWORD ?? 'mock')
  await page.getByRole('button', { name: '로그인' }).click()
  await page.getByRole('link', { name: '새 화물 등록' }).click()
  await page.getByRole('combobox', { name: '상차지' }).selectOption('DJ')
  await page.getByRole('combobox', { name: '하차지' }).selectOption('BS')
  const pickup = page.getByLabel('희망 상차 시각')
  const at = (await pickup.inputValue()).slice(0, 10) + 'T11:00'
  await pickup.fill(at)
  await page.getByLabel('최종 상차 허용 시각').fill(at)
  await page.getByLabel('차종').selectOption('COLD')
  await page.getByLabel('중량(kg)').fill('800')
  await page.getByLabel('받는 사람', { exact: true }).fill('김인수')
  await page.getByLabel('받는 사람 휴대폰').fill('010-1234-5678')
  await page.getByLabel('화물 종류').selectOption('CHILLED_FOOD')
  const amount = page.getByLabel('운임(원)')
  await amount.fill('312000')
  await page.getByLabel('배차 방식').selectOption('AUTO')
  const mode = page.getByLabel('화물 크기 입력')
  await mode.selectOption('DIMENSIONS')
  const length = page.getByLabel('가로(cm)')
  const quantity = page.getByLabel('수량(개)')
  await length.fill('250')
  await page.getByLabel('세로(cm)').fill('100')
  await page.getByLabel('높이(cm)').fill('50')
  await quantity.fill('2')
  await page.getByRole('button', { name: '추천 운임 보기' }).click()
  await page.getByLabel('비교용 적재함').selectOption('BOX')
  await page.getByLabel('비교용 톤급').selectOption('T1')
  const panel = page.getByRole('region', { name: '운임별 추천 비교' })
  const custom = panel.getByLabel('추가 비교액(원, 선택)')
  const apply = panel.getByRole('button', { name: '추가 비교액 적용' })
  await custom.fill('364000')

  // 앞선 1042 수락 여부에 따라 남은 기사 수가 달라지므로 같은 시각의 독립 조회와 비교한다.
  async function compare(
    size: { length_cm: string; quantity: number } | { volume_m3: string },
    reason?: 'CARGO_DIMENSIONS' | 'CAPACITY' | 'CARGO_PLACEMENT_REVIEW',
  ) {
    await expect(apply).toHaveCount(0)
    await expect(page.getByText(/적격 기사 \d+명/)).toHaveCount(0)
    await expect(custom).toHaveValue('364000')
    // 브라우저가 복제한 Request 본문을 노출하지 않아도 입력과 실제 두 API의 결과를 대조할 수 있다.
    if ('length_cm' in size) {
      await expect(length).toHaveValue(size.length_cm)
      await expect(quantity).toHaveValue(String(size.quantity))
      await expect(page.getByLabel('부피(m³)')).toHaveCount(0)
    } else {
      await expect(page.getByLabel('부피(m³)')).toHaveValue(size.volume_m3)
      await expect(length).toHaveCount(0)
    }
    const preview = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/requests/slots/preview/'))
    await page.getByRole('button', { name: '등록 전 후보 수 확인' }).click()
    const single = await preview
    expect(single.status()).toBe(200)
    const { slots }: components['schemas']['UnregisteredSlots'] = await single.json()
    expect(slots).toHaveLength(1)
    const slot = slots[0]!
    if (reason) {
      expect(slot.eligible_count).toBe(0)
      expect(slot.reason_codes).toEqual([reason])
    } else {
      expect(slot.eligible_count).toBeGreaterThan(0)
    }
    const pending = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/requests/fare/compare/'))
    await panel.getByRole('button', { name: '운임별 추천 비교하기' }).click()
    const response = await pending
    expect(response.status()).toBe(200)
    const { scenarios }: components['schemas']['FareCompare'] = await response.json()
    expect(scenarios.map(row => row.source)).toEqual(['CURRENT', 'MODEL', 'CUSTOM'])
    expect(scenarios[0]!.slots).toEqual(slots)
    for (const row of scenarios) {
      expect(row.slots).toMatchObject([{
        pickup_at: slot.pickup_at, eligible_count: slot.eligible_count, reason_codes: slot.reason_codes,
      }])
    }
    await expect(panel.getByText(slot.eligible_count + '명', { exact: true })).toHaveCount(3)
    await expect(amount).toHaveValue('312000')
    if (reason) {
      await expect(panel).toContainText(reason === 'CARGO_DIMENSIONS'
        ? '화물의 크기 또는 수량이 적재함에 맞지 않습니다' : reason === 'CARGO_PLACEMENT_REVIEW'
          ? '적층이나 복합 배치를 확인해야 합니다' : '중량 또는 부피가 적재 한도를 초과합니다')
    }
  }

  await compare({ length_cm: '250', quantity: 2 }, 'CARGO_PLACEMENT_REVIEW')
  await panel.screenshot({ path: info.outputPath('fare-load-review.png'), animations: 'disabled' })
  await page.getByLabel('세로(cm)').fill('75')
  await compare({ length_cm: '250', quantity: 2 })
  await panel.screenshot({ path: info.outputPath('fare-load-fit.png'), animations: 'disabled' })
  await length.fill('250.1') // 총 2.501m³이지만 적재함보다 1mm 길다.
  await compare({ length_cm: '250.1', quantity: 2 }, 'CARGO_DIMENSIONS')
  await panel.screenshot({ path: info.outputPath('fare-load-length.png'), animations: 'disabled' })
  await length.fill('250')
  await compare({ length_cm: '250', quantity: 2 })
  await page.getByLabel('세로(cm)').fill('100')
  await quantity.fill('4') // 단품은 통과하지만 4개 합계가 5m³다.
  await compare({ length_cm: '250', quantity: 4 }, 'CAPACITY')
  await mode.selectOption('VOLUME')
  const volume = page.getByLabel('부피(m³)')
  await volume.fill('4.8001')
  await compare({ volume_m3: '4.8001' }, 'CAPACITY')
  await volume.fill('4.8')
  await compare({ volume_m3: '4.8' })
  await apply.click()
  await expect(amount).toHaveValue('364000')
  await expect(mode).toHaveValue('VOLUME')
  await expect(volume).toHaveValue('4.8')
  await expect(apply).toHaveCount(0)
})
