import { expect, test, type BrowserContext, type Page } from '@playwright/test'

// 새 시연 DB에서 seed_demo --add-ons 로 준비한다. 기사 G의 운행에는 화물 세 건이 있고, 시험에서 다른 화주의 1061을 더 싣는다.
test.skip(process.env.E2E_ADD_ONS !== '1', '혼적 시연 자료가 필요합니다.')

async function login(context: BrowserContext, username: string) {
  const page = await context.newPage()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/login')
  await page.getByLabel('아이디').fill(username)
  await page.getByLabel('비밀번호').fill(process.env.DEMO_PASSWORD ?? '')
  await page.getByRole('button', { name: '로그인' }).click()
  await expect(page.getByRole('button', { name: '로그아웃' })).toBeVisible()
  return page
}

/** 버튼이 많은 준비 단계는 화면과 같은 API로 처리한다. */
const send = (page: Page, method: string, path: string, body?: object) =>
  page.evaluate(async ([method, path, body]) => {
    const { access } = JSON.parse(sessionStorage.getItem('ieumro.session')!) as { access: string }
    const headers = { Authorization: `Bearer ${access}`, 'Content-Type': 'application/json' }
    const response = await fetch(`/api${path}`, { method, headers, body: body && JSON.stringify(body) })
    if (!response.ok) throw new Error(`${path} ${response.status} ${await response.text()}`)
    return response.json() as Promise<unknown>
  }, [method, path, body] as const)

test('함께 실은 화물을 들르는 순서대로 싣고 내린다', async ({ context }) => {
  test.setTimeout(100_000)
  const g = await login(context, 'g')
  const shipper = await login(context, 'shipper')
  const other = await login(context, 'shipper2')
  type Trip = { assignment_id: string; trip_id: string; request: { request_id: string } }
  const [{ trip_id }] = (await send(g, 'GET', '/assignments/')) as [Trip]
  await send(g, 'POST', `/trips/${trip_id}/add-ons/`, {})
  const offers = (await send(g, 'GET', `/offers/?trip_id=${trip_id}`)) as { offer_id: string; request_id: string }[]
  await send(g, 'POST', `/offers/${offers.find((o) => o.request_id === '1061')!.offer_id}/respond/`, { response: 'ACCEPTED' })
  const trips = (await send(g, 'GET', '/assignments/')) as Trip[]
  expect(trips).toHaveLength(4)
  const ownerOf = (id: string) => (id === '1061' ? other : shipper)
  for (const { assignment_id, request } of trips) {
    const owner = ownerOf(request.request_id)
    for (const page of [g, owner]) {
      const { content_sha256 } = (await send(page, 'GET', `/assignments/${assignment_id}/contract/`)) as { content_sha256: string }
      await send(page, 'POST', `/assignments/${assignment_id}/contract/sign/`, { content_sha256 })
    }
    await send(owner, 'PUT', `/requests/${request.request_id}/receiver/`, { receiver_name: '김인수', receiver_phone: '010-1234-5678' })
  }
  // 판정 불가 응답만 모의한다. 새로고침부터는 다시 실제 서버의 확정 순서를 따른다.
  const list = '**/api/assignments/'
  await g.route(list, async (route) => {
    const response = await route.fetch()
    const rows = await response.json() as Trip[]
    await route.fulfill({ response, json: rows.map((row) => ({ ...row, is_next: false })) })
  })
  await g.goto('/driver/trip')
  const retry = g.getByRole('button', { name: '순서 다시 확인' })
  await expect(retry).toBeVisible()
  await expect(g.getByRole('button', { name: /상차 완료|먼저 처리/ })).toHaveCount(0)
  await g.screenshot({ path: test.info().outputPath('order-hold.png'), animations: 'disabled' })
  await g.unroute(list)
  await retry.click()
  await expect(retry).toHaveCount(0)
  const waiting = (id: string) => g.getByRole('group', { name: `요청 ${id}` })
  const start = g.getByRole('button', { name: '상차 완료하고 출발' })

  await expect(start).toBeVisible()
  await expect(g.getByText(/현재 위치를 화주에게 보여 줍니다/)).toBeVisible()
  await expect(g.getByText(/기존 제안을 확인하고/)).toHaveCount(0)
  await g.screenshot({ path: test.info().outputPath('order-resumed.png'), animations: 'disabled' })

  // 서울 → 천안 → 대전에서 차례로 싣는다. 앞 화물을 내리지 않아도 다음 화물을 실을 수 있어야 한다.
  for (const [now, next] of [['1051', '1052'], ['1052', '1061'], ['1061', '1053']] as const) {
    await expect(waiting(next)).toBeVisible()
    await expect(waiting(now)).toHaveCount(0)
    await start.click()
    await g.getByRole('button', { name: '동의하지 않고 출발' }).click()
    await expect(waiting(now)).toBeVisible()
  }
  await start.click()
  await g.getByRole('button', { name: '동의하지 않고 출발' }).click()

  // 가장 먼저 내리는 곳은 1052의 대구다. 순서가 아닌 화물은 고를 수 없고 서버도 막는다.
  await expect(g.getByText('대구 하차지로 이동 중입니다')).toBeVisible()
  await expect(waiting('1053')).toBeVisible()
  await expect(g.getByRole('button', { name: /먼저 처리/ })).toHaveCount(0)

  // 화주에게도 기사와 같은 지금 예정 시각을 보여 준다.
  const { expected_unload_at } = (await send(g, 'GET', `/assignments/${trips.find((t) => t.request.request_id === '1051')!.assignment_id}/`)) as { expected_unload_at: string }
  const { assignment } = (await send(shipper, 'GET', '/requests/1051/')) as { assignment: { expected_unload_at: string } }
  expect(assignment.expected_unload_at).toBe(expected_unload_at)

  for (const [id, left] of [['1052', 3], ['1061', 2], ['1051', 1], ['1053', 0]] as const) {
    await expect(waiting(id)).toHaveCount(0)
    await g.getByRole('button', { name: '하차지 도착' }).click()
    await g.getByRole('button', { name: '도착했습니다' }).click()
    await expect(g.getByRole('heading', { name: '인수 번호 확인' })).toBeVisible()
    const [message] = (await send(ownerOf(id), 'GET', `/requests/${id}/receiver-messages/`)) as { body: string }[]
    await g.getByLabel('인수 번호 6자리').fill(/인수 번호 (\d{3} \d{3})/.exec(message!.body)![1]!)
    await g.getByRole('button', { name: '확인하고 하차 완료' }).click()
    await expect(g.getByText('하차를 완료했습니다')).toBeVisible()
    await g.getByRole('link', { name: '내 운송으로 가기' }).click()
    if (left) await expect(g.getByRole('button', { name: '하차지 도착' })).toBeVisible()
  }
  await expect(g.getByText('진행 중인 운송이 없습니다')).toBeVisible()
})
