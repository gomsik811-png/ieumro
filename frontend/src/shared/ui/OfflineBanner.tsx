import { clock } from '@/shared/state/format'

export function OfflineBanner({ online, lastReplyAt }: { online: boolean; lastReplyAt: Date | null }) {
  if (online) return null
  return (
    <p role="alert" className="bg-brake px-4 py-2 text-center text-[15px] font-medium text-white whitespace-pre-line">
      연결이 끊겼습니다.{lastReplyAt && `\n${clock(lastReplyAt)}에 받은 내용입니다.`}
    </p>
  )
}
