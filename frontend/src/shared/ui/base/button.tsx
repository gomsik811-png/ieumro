import type { ComponentProps } from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from 'cn'
import { Slot } from 'radix-ui'

// 노란색(default)은 지금 눌러야 할 버튼에만 쓴다.
const buttonVariants = cva(
  'ui-action inline-flex shrink-0 items-center justify-center rounded-[10px] border-[1.5px] font-bold disabled:cursor-not-allowed disabled:border-road disabled:bg-road disabled:text-[#5b6a65]',
  {
    variants: {
      variant: {
        default: 'ui-action-primary border-plate bg-plate text-[#1d1a08] hover:border-plate-deep hover:bg-plate-deep',
        outline: 'border-road-line bg-white text-ink hover:border-sub',
      },
      size: { default: 'min-h-13 px-4 text-[17px]', sm: 'min-h-11 px-3.5 text-[15px]' },
    },
    defaultVariants: { variant: 'default', size: 'default' },
  },
)

type ButtonProps = ComponentProps<'button'> & VariantProps<typeof buttonVariants> & { asChild?: boolean }

function Button({ className, variant, size, asChild = false, type = 'button', ...props }: ButtonProps) {
  const Comp = asChild ? Slot.Root : 'button'
  return <Comp type={asChild ? undefined : type} className={cn(buttonVariants({ variant, size, className }))} {...props} />
}

export { Button }
