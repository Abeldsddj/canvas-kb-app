import { useEffect, useReducer } from 'react'
import type { AssessmentKind, AssignmentItem, SourceSummary } from '../api/types'
import { isScan, readyId } from './study'

/** 作业、测验、考试：卡片上只有名称、截止时间、占总评多少。这里决定怎么分层、怎么说。 */

const HOUR = 3_600_000
const DAY = 24 * HOUR

export const kindOf = (item: Pick<AssignmentItem, 'assessment_kind'>): AssessmentKind => item.assessment_kind ?? 'assignment'
export const guideName = (item: Pick<AssignmentItem, 'assessment_kind'>) =>
  ({ assignment: '作业解析', quiz: '备考路标', exam: '考试路标' })[kindOf(item)]

type Dated = Pick<AssignmentItem, 'due_at' | 'id'>

/** 列表和倒计时用同一时刻。后台计时器可能暂停，回到前台立即校准。 */
export function useNow(items?: Dated[]) {
  const [, update] = useReducer((tick: number) => tick + 1, 0)
  const now = Date.now()
  const next = items?.reduce((time, item) => {
    const due = item.due_at ? Date.parse(item.due_at) : NaN
    return due >= now ? Math.min(time, due + 1) : time
  }, now + 60_000) ?? now + 60_000
  useEffect(() => {
    document.addEventListener('visibilitychange', update)
    window.addEventListener('focus', update)
    return () => {
      document.removeEventListener('visibilitychange', update)
      window.removeEventListener('focus', update)
    }
  }, [])
  useEffect(() => {
    const timer = window.setTimeout(update, Math.max(0, next - Date.now()))
    return () => window.clearTimeout(timer)
  }, [next])
  return now
}

export const isPast = ({ due_at }: Pick<Dated, 'due_at'>, now: number) => due_at !== null && Date.parse(due_at) < now
/** 48 小时内才上暖色 */
export const isHot = ({ due_at }: Pick<Dated, 'due_at'>, now: number) =>
  due_at !== null && Date.parse(due_at) >= now && Date.parse(due_at) - now <= 48 * HOUR

export const byDue = (a: Dated, b: Dated) =>
  (a.due_at ? Date.parse(a.due_at) : Infinity) - (b.due_at ? Date.parse(b.due_at) : Infinity) || a.id - b.id

export interface WorkLayers {
  /** 大作业与考试 */
  main: AssignmentItem[]
  /** 眼下的一两次小测 */
  quizzes: AssignmentItem[]
  laterQuizzes: AssignmentItem[]
  pastQuizzes: AssignmentItem[]
  /** 已截止的大作业与考试 */
  closed: AssignmentItem[]
}

/** 全部截止时直接铺开大作业与考试，不留一页空的折叠行。 */
export function workLayers(items: AssignmentItem[], now: number): WorkLayers {
  const sorted = [...items].sort(byDue)
  const open = (item: AssignmentItem) => !isPast(item, now)
  const big = sorted.filter((item) => kindOf(item) !== 'quiz')
  const quiz = sorted.filter((item) => kindOf(item) === 'quiz')
  const upcoming = quiz.filter(open)
  const ended = !sorted.some(open)
  return {
    main: ended ? big : big.filter(open),
    quizzes: upcoming.slice(0, 2),
    laterQuizzes: upcoming.slice(2),
    pastQuizzes: quiz.filter((item) => !open(item)).reverse(),
    closed: ended ? [] : big.filter((item) => !open(item)).reverse(),
  }
}

const amount = (value: number) => String(Number(value.toFixed(value < 1 ? 1 : 0)))
const exact = (value: number) => String(Number(value.toFixed(2)))

/**
 * 占总评多少。分组里不止一项时，分组占比不是这一项的，按分值摊开，说「约」。
 * 没有占比数据时退回满分。
 */
export function shareText(item: AssignmentItem, siblings: AssignmentItem[] = []): string | null {
  if (item.omit_from_final_grade) return '不计入总评'
  const summary = item.scope_guide?.weight_summary ?? ''
  if (summary.includes('不计入总评')) return '不计入总评'
  const single = summary.match(/占总成绩\s*([\d.]+)%/)
  if (single) return `占总评 ${exact(Number(single[1]))}%`
  const about = summary.match(/约占\s*([\d.]+)%/) ?? summary.match(/标题标注\s*([\d.]+)%/)
  if (about) return `约占总评 ${amount(Number(about[1]))}%`

  const count = item.group?.count ?? 1
  if (item.group_weight) {
    if (count <= 1) return `占总评 ${exact(item.group_weight)}%`
    const group = siblings.filter((other) => other.group_name === item.group_name && !other.omit_from_final_grade)
    const total = group.reduce((sum, { points }) => sum + (points ?? 0), 0)
    const known = group.length === count && total > 0 && item.points !== null
    const share = item.group_weight * (known ? item.points! / total : 1 / count)
    return `约占总评 ${amount(share)}%`
  }
  return item.points === null ? null : `满分 ${exact(item.points)}`
}

/* ---------- 截止时间 ---------- */

const LOCAL_ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone

function partsIn(date: Date, timeZone: string | null | undefined) {
  const read = (zone: string) =>
    Object.fromEntries(new Intl.DateTimeFormat('zh-CN', {
      timeZone: zone, year: 'numeric', month: 'numeric', day: 'numeric', weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(date).map(({ type, value }) => [type, value])) as Record<string, string>
  try {
    return read(timeZone || LOCAL_ZONE)
  } catch {
    return read(LOCAL_ZONE)
  }
}

/** 相差几个日历天，按学校时区数。 */
function daysApart(due: Date, now: Date, zone: string | null | undefined): number {
  const day = (date: Date) => {
    const { year, month, day: value } = partsIn(date, zone)
    return Date.UTC(Number(year), Number(month) - 1, Number(value))
  }
  return Math.round((day(due) - day(now)) / DAY)
}

export interface Due {
  /** 10 月 30 日 周五 23:59 */
  date: string
  /** 还剩多久；已截止时为 null */
  left: string | null
  past: boolean
  hot: boolean
  /** 本机时区与学校不同时的本机时间，放在悬停提示里 */
  local: string | null
}

export function dueOf(due_at: string | null, zone: string | null | undefined, now: number): Due | null {
  if (!due_at) return null
  const due = new Date(due_at)
  const write = (timeZone: string | null | undefined) => {
    const { month, day, weekday, hour, minute } = partsIn(due, timeZone)
    return `${month} 月 ${day} 日 ${weekday} ${hour}:${minute}`
  }
  const date = write(zone)
  const local = write(null)
  const past = due.getTime() < now
  const days = daysApart(due, new Date(now), zone)
  const left = past ? null : days <= 0 ? '今天' : days === 1 ? '明天' : days === 2 ? '后天' : days < 21 ? `${days} 天后` : `还有 ${Math.round(days / 7)} 周`
  return { date, left, past, hot: isHot({ due_at }, now), local: local === date ? null : local }
}

/** 作业附件只有可读且参与生成的才算题干，字幕不按页面判为扫描件。 */
export const readableAttachment = (source: SourceSummary) =>
  !source.missing && !source.excluded &&
  (source.text_status === 'ok' || source.text_status === 'partial') &&
  (source.kind === 'transcript' || !isScan(source))

/**
 * 没有独立题干的测验：后端就地写好路标，不经过 AI。
 * 列表里没有说明正文，「有没有题干」只体现在后端写的 note 里。
 */
export const isLocalQuiz = (item: AssignmentItem): boolean =>
  kindOf(item) === 'quiz' &&
  Boolean(item.scope_guide?.note.startsWith('Canvas 未提供单独题干')) &&
  !item.rubric?.length &&
  !item.sources?.some(readableAttachment)

/** 点一下就能打开本地 Word：已经写好，或当场就能写好。 */
export const opensAtOnce = (item: AssignmentItem) => readyId(item.guide) !== null || isLocalQuiz(item)
