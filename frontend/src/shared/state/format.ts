const seoul = (options: Intl.DateTimeFormatOptions) => {
  const formatter = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', ...options })
  return (iso: string | Date) => formatter.format(new Date(iso))
}

/** 09:00. 기기의 시간대와 관계없이 한국 시각으로 보여 준다. */
export const clock = seoul({ hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
/** 12월 24일 */
export const day = seoul({ month: 'long', day: 'numeric' })
export const dayClock = (iso: string) => `${day(iso)} ${clock(iso)}`

export const won = (krw: number) => `${krw.toLocaleString('ko-KR')}원`
export const kg = (value: number) => `${value.toLocaleString('ko-KR')}kg`
export const km = (value: number | null) => (value === null ? '거리 미정' : `${value.toLocaleString('ko-KR')}km`)
export const vehicleType = (type: string) => (type === 'COLD' ? '냉장' : '일반')

/** 휴대폰 번호 입력칸의 형식. 받는 사람에게 메시지를 보내므로 휴대폰만 받는다. */
export const MOBILE = '01[016789][ \\-]?[0-9]{3,4}[ \\-]?[0-9]{4}'
export const digits = (value: string) => value.replace(/\D/g, '')
/** 01012345678 → 010-1234-5678 */
export const phone = (value: string) => digits(value).replace(/^(\d{3})(\d{3,4})(\d{4})$/, '$1-$2-$3')

/** 90 → 1시간 30분 */
export function duration(minutes: number) {
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return [hours && `${hours}시간`, rest && `${rest}분`].filter(Boolean).join(' ') || '0분'
}

/** datetime-local 입력값은 한국 시각으로 본다. */
export const fromLocalInput = (value: string) => `${value}:00+09:00`
export function toLocalInput(date: Date) {
  return new Date(date.getTime() + 9 * 3_600_000).toISOString().slice(0, 16)
}

/** 중복 등록을 막는 번호. crypto.randomUUID는 http로 연 휴대폰에서 쓸 수 없다. */
export const newId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('')
