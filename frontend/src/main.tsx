import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router'
import { Toaster } from 'sonner'
import '@fontsource/ibm-plex-sans-kr/400.css'
import '@fontsource/ibm-plex-sans-kr/500.css'
import '@fontsource/ibm-plex-sans-kr/600.css'
import '@fontsource/ibm-plex-sans-kr/700.css'
import './index.css'
import { App } from './App'
import { isNoReply } from './shared/api/error'

const queryClient = new QueryClient({
  defaultOptions: {
    // 거절(4xx)은 다시 보내도 같으므로 연결 문제일 때만 다시 조회한다.
    queries: { networkMode: 'always', retry: (count, error) => isNoReply(error) && count < 2, staleTime: 1_000 },
    mutations: { networkMode: 'always' },
  },
})

if (import.meta.env.VITE_API_MODE === 'mock') {
  const { startMock } = await import('./mocks/browser')
  await startMock()
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
      <Toaster position="top-center" duration={6000} toastOptions={{ style: { fontFamily: 'inherit', fontSize: 15, whiteSpace: 'pre-line' } }} />
    </QueryClientProvider>
  </StrictMode>,
)
