import { useI18n } from 'vue-i18n'

const UNITS = ['KB', 'MB', 'GB', 'TB']

/** Dates, numbers and sizes in the selected language. */
export function useFormat() {
  const { locale } = useI18n()
  const tag = () => (locale.value === 'en' ? 'en-US' : 'de-DE')

  /** Server times carry no zone; they are shown as they are, not converted. */
  function dateTime(value: string | null | undefined): string {
    if (!value) return '–'
    const date = new Date(value.replace(' ', 'T'))
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString(tag())
  }

  function number(value: number): string {
    return value.toLocaleString(tag())
  }

  /** A share between 0 and 1. */
  function percent(share: number): string {
    return share.toLocaleString(tag(), { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })
  }

  function fileSize(bytes: number): string {
    if (bytes < 1024) return `${number(bytes)} B`
    let size = bytes
    let unit = -1
    while (size >= 1024 && unit < UNITS.length - 1) {
      size /= 1024
      unit++
    }
    const digits = unit >= 2 ? 2 : 1
    return `${size.toLocaleString(tag(), { minimumFractionDigits: digits, maximumFractionDigits: digits })} ${UNITS[unit]}`
  }

  return { dateTime, number, percent, fileSize }
}
