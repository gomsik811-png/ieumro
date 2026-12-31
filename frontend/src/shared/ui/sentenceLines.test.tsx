import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { sentenceLines } from './sentenceLines'
import { Field } from './Field'
import { StatePanel } from './StatePanel'

afterEach(cleanup)

it('한국어 문장 사이에서만 줄을 바꾸고 원본을 유지한다', () => {
  const source = '배차가 확정되었습니다.  계약서를 확인해 주세요.'
  expect(sentenceLines(source)).toBe('배차가 확정되었습니다.\n계약서를 확인해 주세요.')
  expect(source).toBe('배차가 확정되었습니다.  계약서를 확인해 주세요.')
})

it('소수점, URL, 영문 약어와 아이디 허용 기호의 공백은 보존한다', () => {
  const source = '3.14km · https://example.com/a.b · No. 5 · @ . + - _'
  expect(sentenceLines(source)).toBe(source)
})

it('이미 있는 줄바꿈과 한 문장 또는 빈 문구는 유지한다', () => {
  for (const source of ['확인했습니다.\n다시 시도해 주세요.', '등록 완료', '']) {
    expect(sentenceLines(source)).toBe(source)
  }
})

it('입력 조건과 서버 오류는 줄을 바꾸되 라벨과 원본 오류는 유지한다', () => {
  const error = '입력을 확인해 주세요. 다시 시도해 주세요.'
  render(<Field label="아이디" hint={{ id: 'hint', text: '영문을 입력해 주세요. 최대 150자입니다.' }} error={error}><input /></Field>)
  const alert = screen.getByRole('alert')
  expect(alert.textContent).toBe('입력을 확인해 주세요.\n다시 시도해 주세요.')
  expect(alert.classList.contains('whitespace-pre-line')).toBe(true)
  expect(screen.getByLabelText('아이디')).toBeTruthy()
  expect(error).toBe('입력을 확인해 주세요. 다시 시도해 주세요.')
})

it('조회 실패와 빈 화면에 표시되는 동적 문구도 두 줄로 나눈다', () => {
  render(<StatePanel title="확인 필요">서버 응답이 없습니다. 다시 확인해 주세요.</StatePanel>)
  const body = screen.getByText('서버 응답이 없습니다. 다시 확인해 주세요.')
  expect(body.textContent).toBe('서버 응답이 없습니다.\n다시 확인해 주세요.')
  expect(body.classList.contains('whitespace-pre-line')).toBe(true)
})
