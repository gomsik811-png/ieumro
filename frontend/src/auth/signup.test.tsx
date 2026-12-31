import { cleanup, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw/http'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, expect, it } from 'vitest'
import { App } from '@/App'
import { handlers } from '@/mocks/handlers'
import { renderAs } from '@/mocks/testing'
import type { Signup } from '@/shared/api/types'

const server = setupServer(...handlers)
beforeAll(() => server.listen())
afterEach(() => { cleanup(); server.resetHandlers() })
afterAll(() => server.close())

const open = () => renderAs(null, '/login', <App />)

async function fill(values: { username: string; password: string; again?: string; name: string }) {
  await userEvent.type(screen.getByLabelText('아이디'), values.username)
  await userEvent.type(screen.getByLabelText('비밀번호'), values.password)
  await userEvent.type(screen.getByLabelText('비밀번호 확인'), values.again ?? values.password)
  await userEvent.type(screen.getByRole('textbox', { name: /이름|상호/ }), values.name)
}
const submit = () => userEvent.click(screen.getByRole('button', { name: '가입' }))

it('로그인에서 가입으로 가고, 화주를 고르면 이름 칸이 상호로 바뀐다', async () => {
  open()
  await userEvent.click(await screen.findByRole('link', { name: '회원가입' }))
  expect(screen.getByLabelText('이름')).toBeTruthy()
  // 서버가 검사하는 조건을 입력 전에 보여 주고, 칸의 설명으로도 읽힌다.
  const description = (label: string) => document.getElementById(screen.getByLabelText(label).getAttribute('aria-describedby')!)?.textContent
  expect(description('아이디')).toMatch(/영문, 숫자/)
  expect(description('비밀번호')).toMatch(/8자 이상/)
  await userEvent.click(within(screen.getByRole('group', { name: '가입 유형' })).getByRole('button', { name: '화주' }))
  expect(screen.getByLabelText('상호')).toBeTruthy()
  expect(screen.queryByLabelText('이름')).toBeNull()
})

it('가입하면 아이디를 채운 로그인 화면으로 돌아가고, 그 계정으로 로그인한다', async () => {
  const sent: Signup[] = []
  server.events.on('request:start', async ({ request }) => {
    if (request.url.endsWith('/api/auth/signup/')) sent.push((await request.clone().json()) as Signup)
  })
  open()
  await userEvent.click(await screen.findByRole('link', { name: '회원가입' }))
  await fill({ username: 'newdriver', password: 'road-2026!', name: '김이음' })
  await userEvent.type(screen.getByLabelText('연락처 (선택)'), '010-1234-5678')
  await submit()

  expect(await screen.findByText('가입이 완료되었습니다. 로그인해 주세요.')).toBeTruthy()
  expect(screen.getByLabelText('아이디')).toHaveProperty('value', 'newdriver')
  expect(sent).toEqual([{ role: 'DRIVER', username: 'newdriver', password: 'road-2026!', display_name: '김이음', phone: '010-1234-5678' }])

  await userEvent.type(screen.getByLabelText('비밀번호'), 'road-2026!')
  await userEvent.click(screen.getByRole('button', { name: '로그인' }))
  // 새 기사는 콜 받기가 꺼진 채로 기사 화면에 들어간다.
  expect(await screen.findByText('김이음')).toBeTruthy()
  expect(screen.getByRole('switch', { name: '콜 받기' }).getAttribute('aria-checked')).toBe('false')
  server.events.removeAllListeners()
})

it('이미 있는 아이디와 서버의 비밀번호 오류를 해당 칸 아래에 보여 주고 입력값을 유지한다', async () => {
  open()
  await userEvent.click(await screen.findByRole('link', { name: '회원가입' }))
  await fill({ username: 'd3', password: 'road-2026!', name: '김이음' })
  await submit()
  expect((await screen.findByText('이미 사용 중인 아이디입니다.')).parentElement?.textContent).toContain('아이디')
  expect(screen.getByLabelText('이름')).toHaveProperty('value', '김이음')
  // 오류가 떠도 칸의 이름은 그대로라 다시 고쳐 쓸 수 있다.
  expect(screen.getByLabelText('아이디')).toHaveProperty('value', 'd3')

  server.use(http.post('*/api/auth/signup/', () =>
    HttpResponse.json({ code: 'INVALID_INPUT', message: '입력값을 확인해 주세요.', fields: { password: ['너무 흔히 사용되는 비밀번호입니다.'] } }, { status: 400 })))
  await submit()
  expect((await screen.findByText('너무 흔히 사용되는 비밀번호입니다.')).parentElement?.textContent).toContain('비밀번호')
  expect(screen.queryByText('이미 사용 중인 아이디입니다.')).toBeNull()
})

it('비밀번호 확인이 다르면 보내지 않는다', async () => {
  let called = false
  server.use(http.post('*/api/auth/signup/', () => { called = true; return HttpResponse.json({}, { status: 201 }) }))
  open()
  await userEvent.click(await screen.findByRole('link', { name: '회원가입' }))
  await fill({ username: 'newdriver', password: 'road-2026!', again: 'road-2027!', name: '김이음' })
  await submit()
  expect(await screen.findByText('비밀번호가 일치하지 않습니다.')).toBeTruthy()
  expect(called).toBe(false)
})

const toSignup = async () => {
  open()
  await userEvent.click(await screen.findByRole('link', { name: '회원가입' }))
}
const checkButton = () => screen.getByRole('button', { name: '중복 확인' })

it('중복 확인으로 쓸 수 있는 아이디를 알려 주고, 아이디를 고치면 결과를 지운다', async () => {
  await toSignup()
  expect(checkButton()).toHaveProperty('disabled', true)
  await userEvent.type(screen.getByLabelText('아이디'), 'newdriver')
  await userEvent.click(checkButton())
  expect(await screen.findByText('사용할 수 있는 아이디입니다.')).toBeTruthy()
  await userEvent.type(screen.getByLabelText('아이디'), '2')
  expect(screen.queryByText('사용할 수 있는 아이디입니다.')).toBeNull()
})

it('이미 있는 아이디는 가입하기 전에 칸 아래에 알린다', async () => {
  await toSignup()
  await userEvent.type(screen.getByLabelText('아이디'), 'd3')
  await userEvent.click(checkButton())
  expect((await screen.findByText('이미 사용 중인 아이디입니다.')).parentElement?.textContent).toContain('아이디')
  expect(screen.getByLabelText('아이디').getAttribute('aria-invalid')).toBe('true')
  expect(screen.queryByText('사용할 수 있는 아이디입니다.')).toBeNull()
})

it('형식이 틀린 아이디는 서버에 묻지 않는다', async () => {
  let asked = false
  server.use(http.get('*/api/auth/username-check/', () => { asked = true; return HttpResponse.json({ available: true }) }))
  await toSignup()
  await userEvent.type(screen.getByLabelText('아이디'), '이음 로')
  await userEvent.click(checkButton())
  expect(asked).toBe(false)
  expect(screen.queryByText('사용할 수 있는 아이디입니다.')).toBeNull()
})

it('서버가 거절하면 그 이유를 아이디 칸 아래에 보여 준다', async () => {
  await toSignup()
  await userEvent.type(screen.getByLabelText('아이디'), 'newdriver')
  server.use(http.get('*/api/auth/username-check/', () =>
    HttpResponse.json({ code: 'INVALID_INPUT', message: '입력값을 확인해 주세요.', fields: { username: ['150자 이하로 입력해 주세요.'] } }, { status: 400 })))
  await userEvent.click(checkButton())
  expect(await screen.findByText('150자 이하로 입력해 주세요.')).toBeTruthy()

  server.use(http.get('*/api/auth/username-check/', () =>
    HttpResponse.json({ code: 'THROTTLED', message: '요청이 너무 많습니다. 잠시 뒤 다시 시도해 주세요.' }, { status: 429 })))
  await userEvent.click(checkButton())
  expect(await screen.findByText('요청이 너무 많습니다. 잠시 뒤 다시 시도해 주세요.')).toBeTruthy()
})
