import js from '@eslint/js'
import reactHooks from 'eslint-plugin-react-hooks'
import globals from 'globals'
import tseslint from 'typescript-eslint'

// 레이어: 화면 → features → shared/api. 아래쪽은 위쪽을 모른다. (기능 명세서 5장)
const noApi = {
  group: ['**/shared/api/client', '**/shared/api/session', '**/shared/api/connection'],
  message: 'features/의 함수를 쓰세요.',
}
const noUpper = {
  group: ['**/features/*', '**/auth/*', '**/driver/*', '**/shipper/*'],
  message: 'shared는 화면과 기능을 몰라야 합니다.',
}
const noScreen = { group: ['**/auth/*', '**/driver/*', '**/shipper/*'], message: 'features는 화면을 몰라야 합니다.' }
const forbid = (...patterns) => ({ 'no-restricted-imports': ['error', { patterns }] })
const noFetch = { 'no-restricted-globals': ['error', { name: 'fetch', message: 'shared/api에서만 씁니다.' }] }

export default tseslint.config(
  { ignores: ['dist', 'src/mocks/public', 'src/shared/api/schema.d.ts', 'playwright-report', 'test-results'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  reactHooks.configs.flat['recommended-latest'],
  { languageOptions: { globals: globals.browser } },
  { rules: { '@typescript-eslint/no-unused-vars': ['error', { ignoreRestSiblings: true, argsIgnorePattern: '^_', varsIgnorePattern: '^_' }] } },
  { files: ['src/{auth,driver,shipper}/**', 'src/App.tsx'], rules: { ...forbid(noApi), ...noFetch } },
  { files: ['src/features/**'], rules: { ...forbid(noScreen), ...noFetch } },
  { files: ['src/shared/{ui,state}/**'], rules: { ...forbid(noApi, noUpper), ...noFetch } },
  { files: ['src/shared/api/**'], rules: forbid(noUpper, { group: ['**/shared/ui/**'], message: '통신은 화면 부품을 몰라야 합니다.' }) },
)
