import { CONSENT_VERSION, useChangeLocationConsent } from '@/features/locationConsent'
import { AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogTitle } from '@/shared/ui/base/alert-dialog'
import { Button } from '@/shared/ui/base/button'
import { FactList } from '@/shared/ui/FactList'

/** 문구를 바꾸면 CONSENT_VERSION도 올린다. 서버가 실제로 하는 일과 같아야 한다. */
const TERMS = [
  { label: '보내는 정보', value: '이 휴대폰의 현재 위치' },
  { label: '보는 사람', value: '이 화물을 맡긴 화주' },
  { label: '쓰는 곳', value: '운송 지도, 상차한 곳 확인' },
  { label: '보여 주는 때', value: '상차 완료부터 하차 완료까지' },
  { label: '보관', value: '서버에 저장하고, 동의를 거두면 지움' },
]

type Props = {
  onClose: () => void
  onAgreed?: () => void
  /** 출발하면서 물을 때만 있다. 동의하지 않아도 운송할 수 있다. */
  onDecline?: () => void
}

export function LocationConsentDialog({ onClose, onAgreed, onDecline }: Props) {
  const change = useChangeLocationConsent()
  const agree = () => change.mutate(true, { onSuccess: () => { onClose(); onAgreed?.() } })
  return (
    <AlertDialog open onOpenChange={(open) => !open && !change.isPending && onClose()}>
      <AlertDialogContent data-policy={CONSENT_VERSION}>
        <AlertDialogTitle className="text-xl font-bold tracking-tight">현재 위치를 화주에게 보여 줄까요?</AlertDialogTitle>
        <FactList className="mt-2.5" facts={TERMS} />
        <AlertDialogDescription className="mt-3 text-sm text-sub whitespace-pre-line">
          동의하지 않아도 운송할 수 있습니다.{'\n'}동의는 내 정보에서 언제든 거둘 수 있습니다.
        </AlertDialogDescription>
        <div className="mt-4 grid gap-2">
          <Button disabled={change.isPending} onClick={agree}>
            {change.isPending ? '보내는 중' : onDecline ? '동의하고 출발' : '동의하기'}
          </Button>
          <Button variant="outline" disabled={change.isPending} onClick={() => { onClose(); onDecline?.() }}>
            {onDecline ? '동의하지 않고 출발' : '닫기'}
          </Button>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  )
}
