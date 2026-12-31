import { expect, test, type BrowserContext, type Page } from '@playwright/test'

// 화주와 기사를 한 브라우저의 다른 탭에서 함께 연다. 시연 자료(seed_demo)를 새로 넣은 상태에서 시작한다.
const mock = process.env.E2E_MODE === 'mock'
const password = process.env.DEMO_PASSWORD ?? 'mock'

async function login(context: BrowserContext, username: string, mobile = false) {
  const page = await context.newPage()
  if (mobile) await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/login')
  await page.getByLabel('아이디').fill(username)
  await page.getByLabel('비밀번호').fill(password)
  await page.getByRole('button', { name: '로그인' }).click()
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible()
  return page
}

const noSideScroll = (page: Page) =>
  expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)

test('로그인이 틀리면 서버 문구를 보여 준다', async ({ page }) => {
  await page.goto('/driver/calls')
  await expect(page).toHaveURL(/login/)
  await page.getByLabel('아이디').fill('nobody')
  await page.getByLabel('비밀번호').fill('wrong')
  await page.getByRole('button', { name: '로그인' }).click()
  await expect(page.getByRole('alert')).toHaveText('아이디나 비밀번호가 맞지 않습니다.')
})

test('화물 등록부터 정산까지 두 화면이 같은 요청을 따라간다', async ({ context }) => {
  // 두 화면의 자동 조회(5초)를 단계마다 기다리므로 기본 60초로는 여유가 없다.
  test.setTimeout(120_000)
  const shipper = await login(context, 'shipper')
  const d1 = await login(context, 'd1', true)
  const d3 = await login(context, 'd3', true)

  await test.step('적재 한도를 넘는 기사는 이유를 보고 누를 수 없다', async () => {
    await expect(d1.getByRole('article', { name: '요청 1041, 받을 수 없음' })).toContainText('적재 한도를 넘습니다.')
    await noSideScroll(d1)
  })

  let requestId = ''
  await test.step('화주가 등록하면 한 건만 생기고 기사 콜 목록에 나타난다', async () => {
    await shipper.getByRole('link', { name: '새 화물 등록' }).click()
    await shipper.getByRole('combobox', { name: '상차지' }).selectOption('DJ')
    await shipper.getByRole('combobox', { name: '하차지' }).selectOption('HS')
    // 1041의 상차일을 그대로 쓴다. 기사의 운행 정보가 시연일에만 있다.
    const day = await d3.evaluate(async () => {
      const { access } = JSON.parse(sessionStorage.getItem('ieumro.session')!) as { access: string }
      const calls = (await (await fetch('/api/calls/', { headers: { Authorization: `Bearer ${access}` } })).json()) as { pickup_at: string }[]
      return new Date(Date.parse(calls[0]!.pickup_at) + 9 * 3_600_000).toISOString().slice(0, 10)
    })
    await shipper.getByLabel('희망 상차 시각').fill(`${day}T09:30`)
    await shipper.getByLabel('최종 상차 허용 시각').fill(`${day}T09:30`)
    await shipper.getByLabel('중량(kg)').fill('500')
    await shipper.getByLabel('화물 종류').selectOption('AMBIENT_FOOD')
    await shipper.getByLabel('품명 (선택)').fill('식품')
    await shipper.getByLabel('운임(원)').fill('90000')
    await shipper.getByLabel('받는 사람', { exact: true }).fill('김받음')
    await shipper.getByLabel('받는 사람 휴대폰').fill('010-0000-0000')
    if (mock) {
      await shipper.getByRole('button', { name: '콜 목록에 올리기' }).click()
      await expect(shipper.getByRole('alert').filter({ hasText: '아직 거리와 주행 시간이 등록되지 않은 구간입니다.' })).toBeVisible()
    } else {
      // 시연 자료에 없는 구간은 실제 도로 조회 대상이다. API 키 없이 실행하는 현장 시험에서는
      // ROUTE_UNAVAILABLE을 받아야 하며, 거리·주행 시간 임의 입력으로 화물을 만들면 안 된다.
      const [response] = await Promise.all([
        shipper.waitForResponse((r) => r.url().endsWith('/api/requests/') && r.request().method() === 'POST'),
        shipper.getByRole('button', { name: '콜 목록에 올리기' }).click(),
      ])
      expect(response.status()).toBe(503)
      expect(await response.json()).toMatchObject({ code: 'ROUTE_UNAVAILABLE' })
      await expect(shipper.getByRole('alert').filter({ hasText: /^도로 거리를 확인하지 못했습니다\.\s*잠시 뒤 다시 시도해 주세요\.$/ })).toBeVisible()
      await expect(shipper.getByRole('alert').filter({ hasText: '연결이 끊겼습니다.' })).toHaveCount(0)
      await expect(shipper.getByRole('button', { name: '콜 목록에 올리기' })).toBeEnabled()
    }
    await expect(shipper.getByRole('navigation', { name: '요청 목록' }).getByText(/^요청 2\d+$/)).toHaveCount(0)
    await shipper.getByRole('combobox', { name: '상차지' }).selectOption('YI')
    await shipper.getByRole('button', { name: '콜 목록에 올리기' }).dblclick()
    await expect(shipper.getByRole('heading', { name: '기사가 수락하기를 기다리고 있습니다' })).toBeVisible()
    requestId = shipper.url().split('/').at(-1)!
    await expect(shipper.getByRole('navigation', { name: '요청 목록' }).getByText(/^요청 2\d+$/)).toHaveCount(1)
    await expect(d3.getByRole('link', { name: `요청 ${requestId} 자세히 보기` })).toBeVisible()
  })

  await test.step('확인 창을 연 사이 화주가 취소하면 수락할 수 없다', async () => {
    await d3.getByRole('link', { name: `요청 ${requestId} 자세히 보기` }).click()
    await expect(d3.getByRole('article', { name: `요청 ${requestId}` })).toContainText('90,000원')
    await d3.getByRole('button', { name: '수락하기' }).click()
    await shipper.getByRole('button', { name: '요청 취소' }).click()
    await shipper.getByRole('button', { name: '요청 취소하기' }).click()
    await expect(shipper.getByRole('heading', { name: '취소한 요청입니다' })).toBeVisible()
    await expect(d3.getByRole('alertdialog')).toContainText('이미 마감된 콜입니다.')
    await expect(d3.getByRole('button', { name: '수락 확정' })).toBeDisabled()
    await d3.getByRole('button', { name: '닫기' }).click()
    await expect(d3.getByText('마감되었거나 찾을 수 없는 콜입니다')).toBeVisible()
    await d3.getByRole('link', { name: '콜 목록으로 돌아가기' }).click()
  })

  await test.step('수락 응답이 끊겨도 배차가 확정되고 화주의 늦은 취소는 막힌다', async () => {
    await shipper.goto('/shipper/requests/1041')
    await shipper.getByRole('button', { name: '요청 취소' }).click()
    // 화주 화면이 먼저 갱신되면 취소 버튼이 사라진다. 요청을 먼저 보내고 실제 서버 도착만 늦춘다.
    const cancelUrl = '**/api/requests/1041/cancel/'
    let releaseCancel!: () => void
    const accepted = new Promise<void>((resolve) => { releaseCancel = resolve })
    if (!mock) {
      await shipper.route(cancelUrl, async (route) => {
        await accepted
        await route.continue()
      }, { times: 1 })
      await Promise.all([
        shipper.waitForRequest(cancelUrl),
        shipper.getByRole('button', { name: '요청 취소하기' }).click(),
      ])
    }
    await d3.getByRole('link', { name: '요청 1041 자세히 보기' }).click()
    await d3.getByRole('button', { name: '수락하기' }).click()
    let lost = 0
    if (!mock)
      await d3.route('**/api/calls/1041/accept/', async (route) => {
        const response = await route.fetch()
        if (lost++ === 0) {
          expect(response.status()).toBe(201)
          return route.abort()
        }
        expect(response.status()).toBe(200)
        return route.fulfill({ response })
      })
    await d3.getByRole('button', { name: '수락 확정' }).click()
    if (!mock) await expect(d3.getByRole('alertdialog')).toContainText('수락 결과를 확인하고 있습니다.')
    await expect(d3.getByRole('heading', { name: '계약서 확인' })).toBeVisible()
    if (!mock) expect(lost).toBe(2)
    if (mock) await shipper.getByRole('button', { name: '요청 취소하기' }).click()
    else {
      const cancelled = shipper.waitForResponse(cancelUrl)
      releaseCancel()
      expect((await cancelled).status()).toBe(409)
    }
    await expect(shipper.getByText('배차가 확정된 요청은 취소할 수 없습니다.')).toBeVisible()
    await expect(shipper.getByRole('heading', { name: '먼저 수락한 기사에게 배차가 확정되었습니다' })).toBeVisible()
    await expect(shipper.getByRole('link', { name: /요청 1041/ })).toContainText('서명 필요')
    await expect(d3.getByRole('article')).toContainText('요청 1041')
  })

  await test.step('기기 시간대와 관계없이 계약서에 한국 시각이 보인다', async () => {
    for (const page of [shipper, d3]) await expect(page.getByRole('article').last()).toContainText('일 09:00용인시농협')
    await expect(shipper.getByRole('main')).toContainText('연락처 없음')
  })

  await test.step('한 명만 서명하면 상차할 수 없고, 둘 다 서명하면 열린다', async () => {
    await d3.getByRole('button', { name: '계약서에 서명하기' }).click()
    await d3.getByRole('link', { name: '내 운송으로 가기' }).click()
    await expect(d3.getByRole('button', { name: '상차 완료하고 출발' })).toBeDisabled()
    await expect(d3.getByText('화주와 기사가 모두 서명해야 상차를 완료할 수 있습니다.')).toBeVisible()
    await shipper.getByRole('button', { name: '계약서에 서명하기' }).click()
    await expect(shipper.getByRole('heading', { name: '화주와 기사 모두 서명했습니다. 상차를 기다립니다' })).toBeVisible()
    await expect(d3.getByText('08:45까지 출발하세요')).toBeVisible()
  })

  await test.step('콜 받기를 꺼도 운송은 이어지고 두 화면의 단계가 같다', async () => {
    await d3.getByRole('switch', { name: '콜 받기' }).click()
    await expect(d3.getByRole('switch', { name: '콜 받기' })).toHaveAttribute('aria-checked', 'false')
    await d3.getByRole('button', { name: '상차 완료하고 출발' }).click()
    await d3.getByRole('button', { name: '동의하지 않고 출발' }).click()
    await expect(shipper.getByRole('heading', { name: '하차지로 이동하고 있습니다' })).toBeVisible()
    await d3.reload()
    await expect(d3.getByText('화성 하차지로 이동 중입니다')).toBeVisible()
  })

  await test.step('받는 사람에게 간 번호를 기사가 입력해야 하차가 완료된다', async () => {
    if (!mock) {
      // seed_demo의 1041에는 받는 사람이 없다. 화주가 운송 중에도 등록할 수 있어야 한다.
      await shipper.getByRole('button', { name: '받는 사람 등록' }).click()
      await shipper.getByLabel('받는 사람', { exact: true }).fill('김인수')
      await shipper.getByLabel('받는 사람 휴대폰').fill('01012345678')
      await shipper.getByRole('button', { name: '저장' }).click()
      await expect(shipper.getByText('김인수, 010-1234-5678')).toBeVisible()
    }
    await shipper.getByRole('button', { name: '받는 사람 휴대폰 보기 (시연)' }).click()
    const receiver = shipper.getByRole('region', { name: '받는 사람 휴대폰' })
    await expect(receiver.getByText('기사가 하차지에 도착하면 메시지가 옵니다.')).toBeVisible()
    await d3.getByRole('button', { name: '하차지 도착' }).click()
    await d3.getByRole('button', { name: '도착했습니다' }).click()
    await expect(d3.getByRole('heading', { name: '인수 번호 확인' })).toBeVisible()
    await noSideScroll(d3)
    const message = receiver.getByText(/인수 번호 \d{3} \d{3}/)
    await expect(message).toBeVisible()
    const code = (await message.innerText()).match(/인수 번호 (\d{3} \d{3})/)![1]!
    await expect(d3.getByRole('main')).not.toContainText(code)
    await expect(shipper.getByRole('heading', { name: '기사가 하차지에 도착했습니다' })).toBeVisible()

    await d3.getByLabel('인수 번호 6자리').fill(code === '000 000' ? '111 111' : '000 000')
    await d3.getByRole('button', { name: '확인하고 하차 완료' }).click()
    await expect(d3.getByRole('alert')).toContainText('4번 더 입력할 수 있습니다.')
    await d3.getByLabel('인수 번호 6자리').fill(code)
    await d3.getByRole('button', { name: '확인하고 하차 완료' }).click()
    await expect(d3.getByText('하차를 완료했습니다')).toBeVisible()
    await d3.getByRole('link', { name: '내 운송으로 가기' }).click()
    await expect(d3.getByText('진행 중인 운송이 없습니다')).toBeVisible()
    await expect(shipper.getByRole('heading', { name: '운송을 마쳤습니다' })).toBeVisible()
    await expect(d3.getByRole('switch', { name: '콜 받기' })).toHaveAttribute('aria-checked', 'false')
  })

  await test.step('기사가 올린 대기료를 화주가 승인하고 결제하면 정산이 끝난다', async () => {
    await d3.getByRole('link', { name: '정산', exact: true }).click()
    await d3.getByRole('link', { name: '요청 1041 정산' }).click()
    await expect(d3.getByText('화주 결제를 기다립니다')).toBeVisible()
    await d3.getByRole('link', { name: '추가 비용 올리기' }).click()
    await d3.getByRole('radio', { name: '대기료' }).check()
    await d3.getByLabel('금액(원)').fill('20000')
    await d3.getByLabel('사유').fill('상차지에서 1시간 대기')
    await d3.getByRole('button', { name: '화주에게 보내기' }).click()
    await expect(d3.getByText('승인 대기', { exact: true })).toBeVisible()
    await noSideScroll(d3)

    await shipper.getByRole('button', { name: '대기료 승인하기' }).click()
    const list = shipper.getByRole('navigation', { name: '요청 목록' })
    await expect(list.getByRole('link', { name: '요청 1041' })).toContainText('결제 필요')
    // 운임 110,000원 + 대기료 20,000원 + 수수료 5%
    const pay = shipper.getByRole('button', { name: '136,500원 결제하기' })
    await shipper.getByRole('radio', { name: '거절되는 카드' }).check()
    await pay.click()
    await expect(shipper.getByRole('alert')).toContainText('카드사에서 승인을 거절했습니다.')
    await shipper.getByRole('radio', { name: '응답이 없는 카드' }).check()
    await pay.click()
    await expect(shipper.getByRole('heading', { name: '결제 결과를 확인하고 있습니다' })).toBeVisible()
    await shipper.reload()
    await shipper.getByRole('button', { name: '결제 결과 확인하기' }).click()
    await expect(shipper.getByRole('heading', { name: '정산을 마쳤습니다' })).toBeVisible()
    await expect(list.getByRole('link', { name: '요청 1041' })).toContainText('정산 완료')

    await expect(d3.getByText(/^정산 완료/)).toBeVisible()
    await expect(d3.getByRole('main')).toContainText('130,000원')
    await expect(d3.getByRole('link', { name: '추가 비용 올리기' })).toHaveCount(0)
  })
})

test('번호를 받지 못하면 화주가 사진을 보고 승인해야 하차가 끝난다', async ({ context }) => {
  // 실제 서버에서는 앞 시험이 1041을 이미 끝냈다.
  test.skip(!mock, '모의 서버에서만 확인한다.')
  const shipper = await login(context, 'shipper')
  const d3 = await login(context, 'd3', true)
  await d3.getByRole('link', { name: '요청 1041 자세히 보기' }).click()
  await d3.getByRole('button', { name: '수락하기' }).click()
  await d3.getByRole('button', { name: '수락 확정' }).click()
  await d3.getByRole('button', { name: '계약서에 서명하기' }).click()
  await shipper.goto('/shipper/requests/1041')
  await shipper.getByRole('button', { name: '계약서에 서명하기' }).click()
  await d3.getByRole('link', { name: '내 운송으로 가기' }).click()
  await d3.getByRole('button', { name: '상차 완료하고 출발' }).click()
  await d3.getByRole('button', { name: '동의하지 않고 출발' }).click()
  await d3.getByRole('button', { name: '하차지 도착' }).click()
  await d3.getByRole('button', { name: '도착했습니다' }).click()

  await d3.getByRole('button', { name: '인수 번호를 받지 못했나요?' }).click()
  await d3.getByRole('radio', { name: '받는 사람이 없음' }).check()
  await d3.getByLabel('내린 화물 사진').setInputFiles({ name: 'box.png', mimeType: 'image/png', buffer: await d3.screenshot() })
  await d3.getByRole('button', { name: '화주에게 보내기' }).click()
  await expect(d3.getByText('화주의 승인을 기다리고 있습니다')).toBeVisible()
  await noSideScroll(d3)

  await expect(shipper.getByRole('img', { name: '기사가 올린 하차 사진' })).toBeVisible()
  await expect(shipper.getByRole('link', { name: /요청 1041/ })).toContainText('하차 승인 필요')
  await shipper.getByRole('button', { name: '승인하고 하차 완료' }).click()
  await shipper.getByRole('button', { name: '하차 승인' }).click()
  await expect(shipper.getByRole('heading', { name: '운송을 마쳤습니다' })).toBeVisible()
  await expect(d3.getByText('하차를 완료했습니다')).toBeVisible()
})

test('서버가 답하지 않으면 콜이 없다고 하지 않는다', async ({ context }) => {
  test.skip(mock, '모의 서버의 응답은 가로챌 수 없다')
  const d3 = await login(context, 'd3', true)
  const api = (url: URL) => url.pathname.startsWith('/api/')
  await d3.route(api, (route) => route.abort())
  await d3.reload()
  await expect(d3.getByRole('alert').first()).toContainText('불러오지 못했습니다')
  await expect(d3.getByText('등록된 콜이 없습니다')).toHaveCount(0)
  await d3.unroute(api)
  await d3.getByRole('button', { name: '다시 불러오기' }).click()
  await expect(d3.getByRole('heading', { name: '콜 목록' })).toBeVisible()
})
