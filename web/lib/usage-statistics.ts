import type { components } from '@/contracts/generated/api'
import { requestJson } from '@/shared/api/client'

export type UsageStatistics = components['schemas']['UsageStatistics']
export type DailyUsage = components['schemas']['DailyUsage']
export type ServiceUsage = components['schemas']['ServiceUsage']

/** What one kind of call used, in the order the Usage page lists it. */
export const SERVICE_UNITS = ['tokens', 'characters', 'items', 'images', 'videos', 'bytes'] as const

const compact = (language: string) =>
  new Intl.NumberFormat(language, { notation: 'compact', maximumFractionDigits: 1 })

/** A count in the reader's language; from ten thousand on, "12.5K" style. */
export function shortCount(value: number, language: string): string {
  return Math.round(value) >= 10_000
    ? compact(language).format(Math.round(value))
    : Math.round(value).toLocaleString(language)
}

/**
 * What one service used, one amount per unit, largest kind first: "2.1 MB".
 *
 * A unit is a noun with no plural forms ("images 1", "tokens 5,120"), so the
 * same label reads correctly whatever the count, in every language.
 */
export function serviceAmounts(
  units: Readonly<Record<string, number>>,
  language: string,
  label: (unit: string) => string
): string[] {
  return SERVICE_UNITS.filter(unit => (units[unit] ?? 0) > 0).map(unit => {
    const value = units[unit]
    if (unit === 'bytes')
      return value >= 1_048_576
        ? `${(value / 1_048_576).toFixed(1)} MB`
        : `${Math.max(1, Math.round(value / 1_024))} KB`
    return `${label(unit)} ${shortCount(value, language)}`
  })
}

/** The counted kinds of call as one sentence list in the reader's language. */
export function countedServices(
  measured: readonly string[],
  language: string,
  name: (id: string) => string
): string {
  try {
    return new Intl.ListFormat(language, { type: 'conjunction' }).format(measured.map(name))
  } catch (RangeError) {
    return measured.map(name).join(', ') // a language Intl does not know
  }
}

export async function fetchUsageStatistics(
  year: number,
  signal?: AbortSignal
): Promise<UsageStatistics> {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  const query = new URLSearchParams({ year: String(year), timezone })
  return requestJson<UsageStatistics>(`/api/settings/usage?${query}`, { signal, scope: 'settings' })
}

export function usageYear(value: string | null, current: number): number {
  const year = Number(value)
  return Number.isInteger(year) && year >= 1970 && year <= current ? year : current
}

/** UTC calendar arithmetic avoids DST gaps; the API already bins in local time. */
export function activityCalendar(days: readonly DailyUsage[], year: number) {
  const byDate = new Map(days.map(day => [day.date, day]))
  const start = new Date(Date.UTC(year, 0, 1))
  const offset = (start.getUTCDay() + 6) % 7
  const dates: DailyUsage[] = []
  for (
    let day = new Date(start);
    day.getUTCFullYear() === year;
    day.setUTCDate(day.getUTCDate() + 1)
  ) {
    const date = day.toISOString().slice(0, 10)
    dates.push(
      byDate.get(date) ?? { date, total_tokens: 0, total_calls: 0, turns: 0, tracked_turns: 0 }
    )
  }
  const weeks: (DailyUsage | null)[][] = []
  for (let week = 0; week < Math.ceil((offset + dates.length) / 7); week++) {
    weeks.push(
      Array.from({ length: 7 }, (_, weekday) => dates[week * 7 + weekday - offset] ?? null)
    )
  }
  return { weeks, dates, offset }
}
