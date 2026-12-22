let offset = 0

/** 응답의 Date 헤더로 서버와 기기의 시각 차이를 맞춘다. */
export function syncClock(date: string | null) {
  const server = date ? Date.parse(date) : Number.NaN
  if (!Number.isNaN(server)) offset = server - Date.now()
}

export const serverNow = () => new Date(Date.now() + offset)
