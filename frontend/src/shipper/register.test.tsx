import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { RequestCreate } from '@/shared/api/types'
import ShipperRoutes from './routes'

vi.stubGlobal('matchMedia', () => ({ matches: true }))
const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

async function fill() {
  renderAs('shipper', '/shipper/requests/new', <Routes><Route path="/shipper/*" element={<ShipperRoutes />} /></Routes>)
  await userEvent.selectOptions(await screen.findByLabelText('상차지'), 'YI')
  await userEvent.selectOptions(screen.getByLabelText('하차지'), 'HS')
  fireEvent.change(screen.getByLabelText('희망 상차 시각'), { target: { value: '2026-12-24T09:00' } })
  await userEvent.type(screen.getByLabelText('중량(kg)'), '500')
  await userEvent.type(screen.getByLabelText('화물 종류'), '식품')
  await userEvent.type(screen.getByLabelText('운임(원)'), '110000')
}
const submit = () => userEvent.click(screen.getByRole('button', { name: '콜 목록에 올리기' }))

it('응답이 없으면 같은 번호로, 내용을 고치면 새 번호로 보낸다', async () => {
  const sent: RequestCreate[] = []
  server.use(http.post('*/api/requests/', async ({ request }) => { sent.push((await request.json()) as RequestCreate); return HttpResponse.error() }))
  await fill()
  await submit()
  expect(await screen.findByText(/서버에 연결하지 못했습니다/)).toBeTruthy()
  // 자동으로 두 번 더 보낸 것도 모두 같은 번호다.
  expect(sent).toHaveLength(3)
  expect(new Set(sent.map((body) => body.submission_id)).size).toBe(1)
  expect(sent[0]).toMatchObject({ preferred_at: '2026-12-24T09:00:00+09:00', weight_kg: 500, dispatch_mode: 'DIRECT', load_min: 15 })
  expect(sent[0]).not.toHaveProperty('volume_m3')

  // 연결이 돌아오면 버튼이 열린다.
  await waitFor(() => expect(screen.getByRole('button', { name: '콜 목록에 올리기' })).toHaveProperty('disabled', false), { timeout: 12_000 })
  await userEvent.type(screen.getByLabelText('화물 종류'), ' 상자')
  await submit()
  await waitFor(() => expect(sent.length).toBeGreaterThan(3))
  expect(sent.at(-1)!.submission_id).not.toBe(sent[0]!.submission_id)
}, 20_000)

it('서버의 입력 오류를 해당 칸 아래에 보여 주고 입력값을 유지한다', async () => {
  const fields = { latest_at: ['희망 시각보다 빠를 수 없습니다.'] }
  server.use(http.post('*/api/requests/', () => HttpResponse.json({ code: 'INVALID_INPUT', message: '입력값을 확인해 주세요.', fields }, { status: 400 })))
  await fill()
  await submit()
  expect((await screen.findByText('희망 시각보다 빠를 수 없습니다.')).closest('label')?.textContent).toContain('늦어도 이때까지')
  expect(screen.getByLabelText('중량(kg)')).toHaveProperty('value', '500')
})

it('혼적을 허용하면 부피와 배송 마감을 입력해야 한다', async () => {
  await fill()
  expect(screen.queryByLabelText('부피(m³)')).toBeNull()
  await userEvent.click(screen.getByRole('checkbox'))
  expect(screen.getByLabelText('부피(m³)')).toHaveProperty('required', true)
  expect(screen.getByLabelText('배송 마감')).toHaveProperty('required', true)
})
