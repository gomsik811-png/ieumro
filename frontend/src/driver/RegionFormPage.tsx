import { sentenceLines } from '@/shared/ui/sentenceLines'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { useConnection } from '@/features/connection'
import { usePreferredRegions, useRegions, useSavePreferredRegions } from '@/features/regions'
import type { Region } from '@/shared/api/types'
import { Button } from '@/shared/ui/base/button'
import { Loading, LoadFailed } from '@/shared/ui/StatePanel'
import { DriverPage } from './DriverLayout'

const back = <Link to="/driver/me" className="inline-flex min-h-10 items-center font-semibold text-sign">내 정보로</Link>

/** DR10 선호 지역 고르기. 여러 곳을 고르고 한 번에 저장한다. */
export function RegionFormPage() {
  const regions = useRegions()
  const chosen = usePreferredRegions()
  if (regions.data && chosen.data) return <RegionForm regions={regions.data} chosen={chosen.data} />
  const failed = [regions, chosen].find((query) => query.isError)
  return (
    <DriverPage title="선호 지역" back={back}>
      {failed?.error
        ? <LoadFailed message={failed.error.message} onRetry={() => { void regions.refetch(); void chosen.refetch() }} />
        : <Loading rows={2} />}
    </DriverPage>
  )
}

function RegionForm({ regions, chosen }: { regions: Region[]; chosen: Region[] }) {
  const [codes, setCodes] = useState(() => chosen.map(({ code }) => code))
  const save = useSavePreferredRegions()
  const { online } = useConnection()
  // 목록에서 숨겨진 지역도 이미 골랐다면 보여 주어, 지우거나 그대로 둘 수 있게 한다.
  const options = [...regions, ...chosen.filter(({ code }) => !regions.some((region) => region.code === code))]

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate(codes)
  }

  return (
    <DriverPage
      title="선호 지역"
      back={back}
      foot={<Button type="submit" form="regions" className="w-full" disabled={save.isPending || !online}>저장</Button>}
    >
      <form id="regions" onSubmit={submit} className="grid gap-3 rounded-xl bg-white p-4">
        <fieldset aria-describedby="regions-hint">
          <legend className="text-[17px] font-bold">선호하는 운행 지역을 선택해 주세요</legend>
          <p id="regions-hint" className="mt-1 text-[15px] text-sub whitespace-pre-line">
            상차지와 하차지의 선호 지역 일치 여부는 새 자동 추천 점수에 반영됩니다.{'\n'}선택하지 않은 지역의 콜도 받을 수 있습니다.
          </p>
          <div className="mt-3 grid grid-cols-2 gap-2">
            {options.map((region) => (
              <label
                key={region.code}
                className="flex min-h-12 cursor-pointer items-center gap-2.5 rounded-lg border-[1.5px] border-road-line px-3 font-medium has-checked:border-sign has-checked:bg-sign-tint has-checked:font-bold has-focus-visible:outline-2"
              >
                <input
                  type="checkbox"
                  className="size-5.5 shrink-0 accent-sign"
                  checked={codes.includes(region.code)}
                  onChange={(event) =>
                    setCodes((before) => event.target.checked ? [...before, region.code] : before.filter((code) => code !== region.code))}
                />
                {region.name}
              </label>
            ))}
          </div>
        </fieldset>
        {save.isError && <p role="alert" className="text-[15px] font-medium text-brake whitespace-pre-line">{sentenceLines(save.error.message)}</p>}
      </form>
    </DriverPage>
  )
}
