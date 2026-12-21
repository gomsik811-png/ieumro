import type { ReactElement } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { Toaster } from 'sonner'
import { session } from '@/shared/api/session'
import { resetDb } from './db'

/** 모의 서버에 로그인한 상태로 화면을 띄운다. */
export function renderAs(username: string, path: string, ui: ReactElement) {
  resetDb()
  session.set({ access: username, refresh: username })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retryDelay: 0, networkMode: 'always' } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
      <Toaster />
    </QueryClientProvider>,
  )
}
