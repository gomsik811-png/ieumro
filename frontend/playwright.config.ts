import { defineConfig } from '@playwright/test'

// E2E_MODE=mock이면 모의 서버로, 아니면 API_TARGET의 백엔드로 시험한다.
const mock = process.env.E2E_MODE === 'mock'
export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 12_000 },
  use: { launchOptions: process.env.PLAYWRIGHT_CHROMIUM_PATH ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_PATH } : {}, baseURL: 'http://localhost:5174', locale: 'ko-KR', timezoneId: 'America/New_York', trace: 'retain-on-failure' },
  webServer: {
    command: `npm run ${mock ? 'dev:mock' : 'dev'} -- --port 5174`,
    url: 'http://localhost:5174',
    env: { API_TARGET: process.env.API_TARGET ?? '' },
  },
})
