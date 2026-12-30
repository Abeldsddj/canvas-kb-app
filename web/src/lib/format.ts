const DAY = 86_400_000

/** 'YYYY-MM-DD' 按本地零点解析，避免被当作 UTC 而差一天。 */
export function parseDate(value: string): Date {
  const [year = 1970, month = 1, day = 1] = value.split('-').map(Number)
  return new Date(year, month - 1, day)
}

export function toDateInput(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/** 该日期所在周的周一；周日归入前一个周一。 */
export function mondayOf(value: string): string {
  const date = parseDate(value)
  date.setDate(date.getDate() - ((date.getDay() + 6) % 7))
  return toDateInput(date)
}

export function monthDay(value: string): string {
  const date = parseDate(value)
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日`
}

export function daysUntil(value: string): number {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  return Math.round((parseDate(value).getTime() - today.getTime()) / DAY)
}

export const weekCode = (week: number) => `W${String(week).padStart(2, '0')}`
