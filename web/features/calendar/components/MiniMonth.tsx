'use client'

import { useState } from 'react'
import { ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import Tooltip from '@/shared/ui/Tooltip'
import {
  addMonths,
  dateKey,
  daysBetween,
  formatDate,
  formatMonthTitle,
  formatWeekday,
  monthWeeks,
  startOfMonth,
} from '../model/dates'

const MONTHS = Array.from({ length: 12 }, (_, i) => i)

/** Compact month & 12-year drill-down picker used by both the toolbar and mini calendar. */
export function MonthYearPicker({
  activeYear,
  activeMonth,
  today,
  locale,
  onSelect,
}: {
  activeYear: number
  activeMonth: number
  today: Date
  locale: string
  onSelect: (year: number, month: number) => void
}) {
  const { t } = useTranslation()
  const [year, setYear] = useState(activeYear)
  const [followedYear, setFollowedYear] = useState(activeYear)
  const [pickingYear, setPickingYear] = useState(false)
  const [yearStart, setYearStart] = useState(activeYear - 4)
  if (activeYear !== followedYear) {
    setFollowedYear(activeYear)
    setYear(activeYear)
    setYearStart(activeYear - 4)
  }
  const todayYear = today.getFullYear()
  const todayMonth = today.getMonth()
  const yearRange = `${yearStart} – ${yearStart + 11}`
  return (
    <div className="dt-cal-ym-picker">
      <div className="dt-cal-ym-head">
        <button
          type="button"
          aria-label={t(pickingYear ? 'Previous' : 'Previous year')}
          className="dt-cal-icon-button"
          onClick={() => (pickingYear ? setYearStart(s => s - 12) : setYear(y => y - 1))}
        >
          <ChevronLeft size={15} strokeWidth={1.8} />
        </button>
        <button
          type="button"
          className="dt-cal-ym-year"
          aria-expanded={pickingYear}
          onClick={() => {
            if (!pickingYear) setYearStart(year - 4)
            setPickingYear(open => !open)
          }}
        >
          <span>{pickingYear ? yearRange : year}</span>
          <ChevronDown size={13} strokeWidth={1.8} aria-hidden />
        </button>
        <button
          type="button"
          aria-label={t(pickingYear ? 'Next' : 'Next year')}
          className="dt-cal-icon-button"
          onClick={() => (pickingYear ? setYearStart(s => s + 12) : setYear(y => y + 1))}
        >
          <ChevronRight size={15} strokeWidth={1.8} />
        </button>
      </div>
      {pickingYear ? (
        <div className="dt-cal-ym-grid" role="group" aria-label={yearRange}>
          {MONTHS.map(offset => {
            const y = yearStart + offset
            return (
              <button
                key={y}
                type="button"
                className="dt-cal-ym-month"
                aria-pressed={y === year}
                aria-current={y === todayYear ? 'date' : undefined}
                onClick={() => {
                  setYear(y)
                  setPickingYear(false)
                }}
              >
                {y}
              </button>
            )
          })}
        </div>
      ) : (
        <div className="dt-cal-ym-grid" role="group" aria-label={String(year)}>
          {MONTHS.map(m => (
            <button
              key={m}
              type="button"
              className="dt-cal-ym-month"
              aria-pressed={year === activeYear && m === activeMonth}
              aria-current={year === todayYear && m === todayMonth ? 'date' : undefined}
              onClick={() => onSelect(year, m)}
            >
              {formatDate(new Date(year, m, 1), locale, { month: 'short' })}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

/** A small month to jump around in; the shown range is shaded. */
export function MiniMonth({
  cursor,
  range,
  weekStart,
  today,
  onPick,
}: {
  cursor: Date
  range: [string, string]
  weekStart: number
  today: Date
  onPick: (day: Date) => void
}) {
  const narrow = daysBetween(range[0], range[1]) <= 7
  const { t, i18n } = useTranslation()
  const locale = i18n.language
  const [shown, setShown] = useState(() => startOfMonth(cursor))
  const [followed, setFollowed] = useState(dateKey(startOfMonth(cursor)))
  const [pickingMonth, setPickingMonth] = useState(false)
  // Follow the main view when it leaves the month on display.
  const cursorMonth = dateKey(startOfMonth(cursor))
  if (cursorMonth !== followed) {
    setFollowed(cursorMonth)
    setShown(startOfMonth(cursor))
  }
  const weeks = monthWeeks(shown, weekStart)
  const todayKey = dateKey(today)
  return (
    <div className="dt-cal-mini">
      <div className="dt-cal-mini-head">
        <button
          type="button"
          className="dt-cal-mini-title"
          aria-expanded={pickingMonth}
          onClick={() => setPickingMonth(open => !open)}
        >
          <span>{formatMonthTitle(shown, locale)}</span>
          <ChevronDown size={13} strokeWidth={1.8} aria-hidden />
        </button>
        <Tooltip label={t('Previous month')}>
          <button
            type="button"
            aria-label={t('Previous month')}
            className="dt-cal-icon-button"
            onClick={() => setShown(month => addMonths(month, -1))}
          >
            <ChevronLeft size={15} strokeWidth={1.8} />
          </button>
        </Tooltip>
        <Tooltip label={t('Next month')}>
          <button
            type="button"
            aria-label={t('Next month')}
            className="dt-cal-icon-button"
            onClick={() => setShown(month => addMonths(month, 1))}
          >
            <ChevronRight size={15} strokeWidth={1.8} />
          </button>
        </Tooltip>
      </div>
      {pickingMonth ? (
        <MonthYearPicker
          activeYear={shown.getFullYear()}
          activeMonth={shown.getMonth()}
          today={today}
          locale={locale}
          onSelect={(year, month) => {
            setShown(new Date(year, month, 1))
            setPickingMonth(false)
          }}
        />
      ) : (
        <div className="dt-cal-mini-grid" role="grid" aria-label={formatMonthTitle(shown, locale)}>
        <div role="row" className="dt-cal-mini-row">
          {weeks[0].map(day => (
            <span key={day.getDay()} role="columnheader" className="dt-cal-mini-weekday">
              {formatWeekday(day, locale, 'narrow')}
            </span>
          ))}
        </div>
        {weeks.map(week => (
          <div key={dateKey(week[0])} role="row" className="dt-cal-mini-row">
            {week.map(day => {
              const key = dateKey(day)
              // Shading a whole month in a month picker says nothing; mark a week or a day.
              const inRange = narrow && key >= range[0] && key < range[1]
              return (
                <button
                  key={key}
                  type="button"
                  role="gridcell"
                  aria-label={formatDate(day, locale, {
                    year: 'numeric',
                    month: 'long',
                    day: 'numeric',
                  })}
                  aria-current={key === todayKey ? 'date' : undefined}
                  data-outside={day.getMonth() !== shown.getMonth() || undefined}
                  data-in-range={inRange || undefined}
                  className="dt-cal-mini-day"
                  onClick={() => onPick(day)}
                >
                  {day.getDate()}
                </button>
              )
            })}
          </div>
        ))}
        </div>
      )}
    </div>
  )
}
