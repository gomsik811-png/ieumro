import type { ReactElement } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { BrowserRouter, MemoryRouter } from 'react-router'
import { Toaster } from 'sonner'
import { session } from '@/shared/api/session'
import { readDb, resetDb, writeDb, type StoredAssignment } from './db'

/** 모의 서버에 로그인한 상태로 화면을 띄운다. username이 null이면 로그인하지 않은 상태다. browser면 실제 앱처럼 주소창의 주소를 쓴다. */
export function renderAs(username: string | null, path: string, ui: ReactElement, browser = false) {
  resetDb()
  if (browser) window.history.replaceState(null, '', path)
  session.set(username === null ? null : { access: username, refresh: username })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retryDelay: 0, networkMode: 'always' } } })
  return render(
    <QueryClientProvider client={client}>
      {browser ? <BrowserRouter>{ui}</BrowserRouter> : <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>}
      <Toaster />
    </QueryClientProvider>,
  )
}

/** 기사 d3가 1041을 맡아 두 사람이 서명한 상태. renderAs 바로 뒤에 부르면 첫 조회부터 이 자료가 나온다. */
export function signedTrip(status: string) {
  const db = readDb()
  const request = db.requests.find((item) => item.request_id === '1041')!
  request.status = status
  db.assignments = [{
    assignment_id: 'asg-1041', trip_id: 'trip-1041', request_id: '1041', driver: 'd3', driver_name: '기사 D3', plate_no: '시연02가0002',
    contract_status: 'SIGNED', signed_roles: ['DRIVER', 'SHIPPER'], assigned_at: request.pickup_at, depart_at: request.pickup_at,
    expected_unload_at: request.pickup_at, loaded_at: null, in_transit_at: null, completed_at: null, proofs: [], is_next: true,
    terms: {
      fare_krw: request.fare_krw, expected_dropoff_at: request.pickup_at, driver: { name: '기사 D3', phone: null },
      vehicle: { plate_no: '시연02가0002', vehicle_type: 'DRY', capacity_kg: 3000 },
    } as unknown as StoredAssignment['terms'],
  }]
  writeDb(db)
}
