import { useEffect, useState } from 'react'
import { cn } from 'cn'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router'
import { useConnection } from '@/features/connection'
import { useRequests } from '@/features/requests'
import { useLogout, useMe } from '@/features/session'
import { serverNow } from '@/shared/api/clock'
import { dayClock, kg, vehicleType, won } from '@/shared/state/format'
import { shipperGroup, shipperView, type ShipperGroup } from '@/shared/state/shipperView'
import { Button } from '@/shared/ui/base/button'
import { OfflineBanner } from '@/shared/ui/OfflineBanner'
import { RouteSign } from '@/shared/ui/RouteSign'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'

const ORDER: ShipperGroup[] = ['todo', 'finding', 'moving', 'done', 'cancelled']
const FILTERS: Record<string, ShipperGroup[]> = {
  전체: ORDER,
  '할 일': ['todo'],
  '진행 중': ['todo', 'finding', 'moving'],
  완료: ['done'],
  취소: ['cancelled'],
}
const TONE: Record<ShipperGroup, string> = {
  todo: 'bg-brake-tint text-brake',
  finding: 'bg-cold-tint text-cold',
  moving: 'bg-sign-tint text-sign-deep',
  done: 'bg-road text-ink',
  cancelled: 'bg-road text-sub',
}

/** 넓은 화면은 목록, 지금 할 일, 진행과 서류의 3열이다. 좁은 화면에서는 목록과 상세를 나눠 보여 준다. */
export function ShipperLayout() {
  const me = useMe()
  const logout = useLogout()
  const connection = useConnection()
  const home = useLocation().pathname.replace(/\/$/, '') === '/shipper'
  return (
    <div className="ui-shell ui-shipper flex min-h-dvh flex-col">
      <header className="ui-header flex min-h-16 items-center gap-4 border-b border-road-line bg-white px-4 lg:px-6">
        <Link to="/shipper" className="text-xl font-bold tracking-tight">이음로</Link>
        <span className="ml-auto truncate text-[15px] text-sub">{me.data?.display_name}</span>
        <Button variant="outline" size="sm" onClick={() => logout.mutate()}>로그아웃</Button>
      </header>
      <OfflineBanner {...connection} />
      <div className="grid flex-1 lg:grid-cols-[320px_1fr]">
        <aside className={cn('ui-sidebar border-road-line bg-white p-4 lg:block lg:border-r', !home && 'hidden')}>
          <RequestList />
        </aside>
        <div className={cn('ui-shipper-content', home && 'max-lg:hidden')}>
          {!home && <Link to="/shipper" className="block px-4 pt-3 font-semibold text-sign lg:hidden">요청 목록</Link>}
          <Outlet />
        </div>
      </div>
    </div>
  )
}

/** SH01 요청 목록 */
function RequestList() {
  const requests = useRequests()
  const [filter, setFilter] = useState('전체')
  const rows = (requests.data ?? [])
    .map((request) => {
      const view = shipperView(request, serverNow())
      return { request, view, group: shipperGroup(view) }
    })
    .filter(({ group }) => FILTERS[filter]?.includes(group))
    // 같은 묶음 안에서는 서버가 준 순서(최근 등록 먼저)를 지킨다.
    .toSorted((a, b) => ORDER.indexOf(a.group) - ORDER.indexOf(b.group))

  return (
    <nav aria-label="요청 목록" className="ui-list grid content-start gap-2.5">
      <Button asChild variant="outline"><Link to="/shipper/requests/new">새 화물 등록</Link></Button>
      <div className="grid grid-cols-5 gap-1" role="group" aria-label="요청 상태 필터">
        {Object.keys(FILTERS).map((name) => (
          <button
            key={name}
            type="button"
            aria-pressed={name === filter}
            onClick={() => setFilter(name)}
            className="ui-filter min-h-11 rounded-lg text-sm font-medium text-sub aria-pressed:bg-ink aria-pressed:font-bold aria-pressed:text-white"
          >
            {name}
          </button>
        ))}
      </div>
      {requests.isPending && <Loading />}
      {requests.isError && !requests.data && <LoadFailed message={requests.error.message} onRetry={() => void requests.refetch()} />}
      {requests.data && rows.length === 0 && (
        <p className="px-1 py-6 text-center text-[15px] text-sub">
          {filter === '전체' ? '등록한 화물이 없습니다.' : `'${filter}' 요청이 없습니다.`}
        </p>
      )}
      {rows.map(({ request, view, group }) => (
        <NavLink
          key={request.request_id}
          to={`/shipper/requests/${request.request_id}`}
          className={({ isActive }) => cn('ui-list-item block rounded-xl border-2 border-transparent p-1.5 hover:bg-[#f4f7f5]', isActive && 'border-ink bg-[#f4f7f5]')}
        >
          {({ isActive }) => (
            <>
              <RouteSign order={request} size="s" tone={isActive ? 'solid' : 'plain'} />
              <span className="flex items-center justify-between px-1.5 pt-1.5 text-sm">
                <b className="text-[15px]">요청 {request.request_id}</b>
                <span className={cn('rounded-md px-2 py-0.5 font-semibold', TONE[group])}>{view.label}</span>
              </span>
              <span className="block truncate px-1.5 pt-0.5 pb-0.5 text-sm text-sub">
                {dayClock(request.pickup_at)} · {vehicleType(request.required_type)} {kg(request.weight_kg)} · {won(request.fare_krw)}
              </span>
            </>
          )}
        </NavLink>
      ))}
    </nav>
  )
}

/** 넓은 화면의 첫 화면은 최근 요청이다. 요청이 없으면 등록 화면을 연다. */
export function ShipperHome() {
  const requests = useRequests()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const latest = requests.data?.[0]
  const first = latest ? `/shipper/requests/${latest.request_id}` : '/shipper/requests/new'
  const ready = !!requests.data && matchMedia('(min-width: 1024px)').matches
  useEffect(() => {
    // 링크를 누르면 주소가 먼저 바뀌고 화면은 조금 뒤에 바뀐다. 그 사이에 이동하면 방금 누른 화면을 덮어쓴다.
    if (ready && window.location.pathname === pathname) void navigate(first, { replace: true })
  }, [ready, first, pathname, navigate])
  return null
}
