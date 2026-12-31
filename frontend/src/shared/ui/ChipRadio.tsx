import { sentenceLines } from '@/shared/ui/sentenceLines'
/** 목록에서 하나 고르기. 고를 것이 적을 때 한눈에 보이도록 칩으로 늘어놓는다. */
export function ChipRadio({
  label,
  name,
  options,
  value,
  onChange,
  error,
}: {
  label: string
  name: string
  options: { code: string; name: string }[]
  value: string
  onChange: (code: string) => void
  error?: string
}) {
  const errorId = `${name}-error`
  return (
    <fieldset className="min-w-0" aria-describedby={error ? errorId : undefined}>
      <legend className="mb-1.5 text-[15px] font-semibold">{label}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map((option) => (
          <label
            key={option.code}
            className="ui-chip relative inline-flex min-h-11 cursor-pointer items-center rounded-full border-[1.5px] border-[#8c9c95] bg-white px-4 text-[15px] font-medium has-checked:border-sign has-checked:bg-sign has-checked:text-white has-focus-visible:outline-3 has-focus-visible:outline-offset-2 has-focus-visible:outline-sign"
          >
            <input
              type="radio"
              className="absolute inset-0 cursor-pointer opacity-0"
              name={name}
              value={option.code}
              checked={value === option.code}
              onChange={() => onChange(option.code)}
              required
            />
            {option.name}
          </label>
        ))}
      </div>
      {error && <span id={errorId} role="alert" className="mt-1.5 block text-sm font-medium text-brake whitespace-pre-line">{sentenceLines(error)}</span>}
    </fieldset>
  )
}
