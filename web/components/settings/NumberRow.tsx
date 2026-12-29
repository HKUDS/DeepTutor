'use client'

import { useId, useState } from 'react'

import { SettingRow, inputClass } from './shared'

/**
 * One whole number (or, with `isFloat`, any number) within a range.
 *
 * Only a value inside the range is reported while typing: "1" on the way to
 * "1200" is not a choice yet. Leaving the field settles on the nearest allowed
 * value, so the page never holds a number the server would refuse.
 */
export function NumberRow({
  label,
  help,
  value,
  onChange,
  min,
  max,
  step = 1,
  isFloat = false,
  disabled = false,
}: {
  label: string
  help?: string
  value: number
  onChange: (n: number) => void
  min: number
  max: number
  step?: number
  isFloat?: boolean
  disabled?: boolean
}) {
  const descriptionId = useId()
  const [typed, setTyped] = useState<string | null>(null)

  const parse = (raw: string) => {
    const number = raw.trim() ? Number(raw) : NaN
    if (!Number.isFinite(number)) return null
    return isFloat ? number : Math.trunc(number)
  }
  const within = (number: number) => Math.min(max, Math.max(min, number))

  return (
    <SettingRow
      title={label}
      description={help}
      descriptionId={descriptionId}
      control={
        <div className="w-32 max-w-full">
          <input
            type="number"
            aria-label={label}
            aria-describedby={help ? descriptionId : undefined}
            disabled={disabled}
            value={typed ?? value}
            min={min}
            max={max}
            step={step}
            onChange={event => {
              const number = parse(event.target.value)
              const usable = number !== null && within(number) === number
              setTyped(usable ? null : event.target.value)
              if (usable) onChange(number)
            }}
            onBlur={() => {
              const number = typed === null ? null : parse(typed)
              setTyped(null)
              if (number !== null) onChange(within(number))
            }}
            className={`${inputClass} text-right tabular-nums`}
          />
        </div>
      }
    />
  )
}
