import type { ComponentProps } from 'react'
import { cn } from 'cn'
import { AlertDialog as Primitive } from 'radix-ui'

const AlertDialog = Primitive.Root
const AlertDialogTitle = Primitive.Title
const AlertDialogDescription = Primitive.Description

/** 휴대폰에서는 아래에서 올라오는 창, 넓은 화면에서는 가운데 창으로 보인다. */
function AlertDialogContent({ className, ...props }: ComponentProps<typeof Primitive.Content>) {
  return (
    <Primitive.Portal>
      <Primitive.Overlay className="ui-dialog-overlay fixed inset-0 z-40 bg-ink/55" />
      <Primitive.Content
        className={cn(
          'ui-dialog fixed inset-x-0 bottom-0 z-50 mx-auto max-h-[92dvh] w-full max-w-[430px] overflow-y-auto rounded-t-[20px] bg-white px-4 pt-5 pb-4',
          'lg:top-1/2 lg:bottom-auto lg:-translate-y-1/2 lg:rounded-[20px]',
          className,
        )}
        {...props}
      />
    </Primitive.Portal>
  )
}

export { AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogTitle }
