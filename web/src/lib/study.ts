import type { CourseWeek, SourceKind, SourceSummary, StudyDocKind, WeekDoc, WeeklyKind } from '../api/types'

/** 每周三份文档的纯逻辑：叫什么、缺什么、现在该显示什么。 */

export const KINDS: WeeklyKind[] = ['preview', 'review', 'lecture']
export const KIND_NAME: Record<StudyDocKind, string> = {
  preview: '课前预习',
  review: '课后复习',
  lecture: '老师讲了啥',
  guide: '作业解析',
}
/** 契约上限：一批最多 30 份。 */
export const BATCH_LIMIT = 30

/** 缺了就写不成的材料。复习有录音会调整详略，没有也能写。 */
export const NEED = { preview: 'slide', review: 'slide', lecture: 'transcript' } as const satisfies Record<WeeklyKind, SourceKind>

/** 与后端一致：八成以上页面没有文字就当作扫描件。 */
export const isScan = (item: Pick<SourceSummary, 'text_status' | 'page_count' | 'empty_pages'>) =>
  item.text_status === 'no_text' || (item.page_count != null && item.page_count > 0 && item.empty_pages.length >= 0.8 * item.page_count)

/** 旧响应可能省略上一版 ID，只有明确 ready 时才可打开当前文档。 */
export const readyId = (doc: WeekDoc) => doc.ready_doc_id ?? (doc.state === 'ready' ? doc.doc_id : null)

/** 课程页的三段，与地址里的写法一致 */
export type Segment = 'slides' | 'review' | 'lecture'
export const SEGMENTS: { key: Segment; label: string; kind: WeeklyKind }[] = [
  { key: 'slides', label: '课件与预习', kind: 'preview' },
  { key: 'review', label: '课后复习', kind: 'review' },
  { key: 'lecture', label: '老师讲了啥', kind: 'lecture' },
]
export const segmentOf = (value: string | undefined) => SEGMENTS.find(({ key }) => key === value) ?? SEGMENTS[0]!

export type Missing = 'reading' | 'scan' | 'slide' | 'transcript' | 'missing_text'

/** 现在写不了的原因；能写时为 null。 */
export function missingFor(entry: CourseWeek, kind: WeeklyKind): Missing | null {
  if (entry[kind].blocked_reason === 'missing_text') return 'missing_text'
  const need = NEED[kind]
  const files = entry.sources.filter((item) => !item.missing && !item.excluded)
  const needed = files.filter((item) => item.kind === need)
  // 复习会用到录音，字幕还在读取时先等，免得抢先写出一份没有录音的。
  const waiting = files.some((item) => item.text_status === 'pending' && (kind === 'review' || item.kind === need))
  if (waiting) return 'reading'
  const chars = need === 'slide' ? entry.slide_chars : entry.transcript_chars
  if (entry[kind].state !== 'blocked' && (chars ?? 0) > 0) return null
  if (need === 'slide' && needed.some(isScan)) return 'scan'
  return need === 'slide' ? 'slide' : 'transcript'
}

export type DocView =
  | { show: 'doc'; id: number; note: 'rewriting' | 'failed' | 'stale' | null }
  | { show: 'writing' }
  | { show: 'failed'; id: number | null }
  | { show: 'missing'; why: Missing }
  | { show: 'empty' }

/** 有写好的就一直给看写好的；重写和失败只在旁边说一句。 */
export function docView(entry: CourseWeek, kind: WeeklyKind): DocView {
  const { state, doc_id, stale } = entry[kind]
  const ready_doc_id = readyId(entry[kind])
  if (ready_doc_id !== null) {
    const note = state === 'generating' ? 'rewriting' : state === 'failed' ? 'failed' : stale ? 'stale' : null
    return { show: 'doc', id: ready_doc_id, note }
  }
  if (state === 'generating') return { show: 'writing' }
  const why = missingFor(entry, kind)
  if (why) return { show: 'missing', why }
  return state === 'failed' ? { show: 'failed', id: doc_id } : { show: 'empty' }
}

/** 此刻能写、又还没写的几份。 */
export const unwritten = (entry: CourseWeek): WeeklyKind[] =>
  KINDS.filter((kind) => ['empty', 'failed'].includes(docView(entry, kind).show))

/** 没有任何一份写好、但材料已经够写的周，供周次面板里一次补齐。 */
export const untouchedWeeks = (weeks: CourseWeek[]): CourseWeek[] =>
  weeks.filter((entry) => unwritten(entry).length > 0 && KINDS.every((kind) => readyId(entry[kind]) === null && entry[kind].state !== 'generating'))

/** [1, 2, 3, 5] → 第 1–3、5 周 */
export function weeksText(weeks: number[]): string {
  const runs: [number, number][] = []
  for (const week of [...new Set(weeks)].sort((a, b) => a - b)) {
    const last = runs.at(-1)
    if (last && week === last[1] + 1) last[1] = week
    else runs.push([week, week])
  }
  return `第 ${runs.map(([from, to]) => (from === to ? from : `${from}–${to}`)).join('、')} 周`
}

/** 周次面板与「移到其他周」的格子数：一学期通常 12 周，更长时跟着走。 */
export const weekCount = (weeks: Pick<CourseWeek, 'week'>[]) => Math.max(12, ...weeks.map(({ week }) => week))

/* ---------- 每周主题 ---------- */

/** 「Week 5 - Binary Search Trees.pptx」→「Binary Search Trees」；只剩编号时为空。 */
export function topicOfFile(title: string): string {
  return title
    .replace(/\.[a-z0-9]{1,8}$/i, '')
    .replace(/_+/g, ' ')
    .replace(/^\s*(?:[a-z]{2,5}\d{3,5}\s*[-–:]?\s*)?(?:(?:week|wk|lecture|lec|topic|module|seminar|chapter|ch|w|l)\s*\.?\s*\d+|第\s*\d+\s*[周讲章])\s*[-–—:：.]*\s*/i, '')
    .trim()
}

/** 汇总里已经提炼出的主题最准；没有时借课件的文件名；都没有就不写。 */
export function weekTopics(weeks: CourseWeek[], rollup: string | null | undefined): Map<number, { text: string; written: boolean }> {
  const topics = new Map<number, { text: string; written: boolean }>()
  for (const { week, sources } of weeks) {
    const slide = sources.filter(({ kind }) => kind === 'slide').find(({ title }) => !/tutorial|lab|reading|overview|worksheet|workshop/i.test(title))
    const text = slide ? topicOfFile(slide.title) : ''
    if (text) topics.set(week, { text, written: false })
  }
  for (const [, week, text] of (rollup ?? '').matchAll(/^##\s+W(\d+)\s*[｜|]\s*(.+)$/gm)) {
    if (!/不完整|暂无/.test(text!)) topics.set(Number(week), { text: text!.trim(), written: true })
  }
  return topics
}
