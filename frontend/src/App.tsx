import { lazy, Suspense, type ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { LoginPage } from './auth/LoginPage'
import { SignupPage } from './auth/SignupPage'
import { useLoggedIn, useLogout, useMe } from './features/session'
import type { Role } from './shared/api/types'
import { Button } from './shared/ui/base/button'
import { Loading, LoadFailed } from './shared/ui/StatePanel'

// 기사 앱에 화주 화면이, 화주 웹에 기사 화면이 함께 내려가지 않도록 나눠 불러온다.
const DriverRoutes = lazy(() => import('./driver/routes'))
const ShipperRoutes = lazy(() => import('./shipper/routes'))

const HOME: Record<Role, string> = { DRIVER: '/driver', SHIPPER: '/shipper' }

export function App() {
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        <Route path="/login" element={<GuestOnly page={<LoginPage />} />} />
        <Route path="/signup" element={<GuestOnly page={<SignupPage />} />} />
        <Route path="/driver/*" element={<Only role="DRIVER"><DriverRoutes /></Only>} />
        <Route path="/shipper/*" element={<Only role="SHIPPER"><ShipperRoutes /></Only>} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    </Suspense>
  )
}

/** 로그인하지 않은 사람만 보는 화면. 로그인했으면 역할에 맞는 첫 화면으로 보낸다. */
function GuestOnly({ page }: { page: ReactNode }) {
  const loggedIn = useLoggedIn()
  const from = (useLocation().state as { from?: string } | null)?.from
  if (!loggedIn) return page
  return <Member>{(role) => <Navigate to={from?.startsWith(HOME[role]) ? from : HOME[role]} replace />}</Member>
}

function Only({ role, children }: { role: Role; children: ReactNode }) {
  const loggedIn = useLoggedIn()
  const { pathname } = useLocation()
  if (!loggedIn) return <Navigate to="/login" state={{ from: pathname }} replace />
  return <Member>{(mine) => (mine === role ? children : <Navigate to={HOME[mine]} replace />)}</Member>
}

function Member({ children }: { children: (role: Role) => ReactNode }) {
  const me = useMe()
  const logout = useLogout()
  if (me.data) return children(me.data.role)
  if (me.isPending) return <Loading />
  return (
    <main className="mx-auto grid max-w-[430px] gap-3 p-4">
      <LoadFailed message={me.error.message} onRetry={() => void me.refetch()} />
      <Button variant="outline" size="sm" onClick={() => logout.mutate()}>로그아웃</Button>
    </main>
  )
}
