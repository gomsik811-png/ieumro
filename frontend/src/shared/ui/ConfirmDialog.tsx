import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState, type ReactNode } from 'react'
import { AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogTitle } from './base/alert-dialog'
import { Button } from './base/button'

type Props = { trigger: (open: () => void) => ReactNode; title: string; description: string; confirm: string; onConfirm: () => void }

/** 되돌릴 수 없는 일을 하기 전에 한 번 더 묻는다. */
export function ConfirmDialog({ trigger, title, description, confirm, onConfirm }: Props) {
  const [open, setOpen] = useState(false)
  return (
    <>
      {trigger(() => setOpen(true))}
      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent>
          <AlertDialogTitle className="text-xl font-bold tracking-tight">{title}</AlertDialogTitle>
          <AlertDialogDescription className="mt-1.5 text-[15px] text-sub whitespace-pre-line">{sentenceLines(description)}</AlertDialogDescription>
          <div className="mt-5 grid grid-cols-[96px_1fr] gap-2">
            <Button variant="outline" onClick={() => setOpen(false)}>닫기</Button>
            <Button onClick={() => { setOpen(false); onConfirm() }}>{confirm}</Button>
          </div>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
