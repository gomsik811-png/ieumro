import type { ComponentProps } from 'react'
import { cn } from 'cn'

const control =
  'ui-control h-12 w-full rounded-lg border-[1.5px] border-[#8c9c95] bg-white px-3 font-normal text-ink aria-invalid:border-brake'

function Input({ className, ...props }: ComponentProps<'input'>) {
  return <input className={cn(control, className)} {...props} />
}

function NativeSelect({ className, ...props }: ComponentProps<'select'>) {
  return <select className={cn(control, className)} {...props} />
}

export { Input, NativeSelect }
