import type * as T from '../api/types'
import { weekCode } from '../lib/format'
import type { MockDb, MockSource } from './db'
import { rollupLine, rollupWeek } from './samples'

/** 全课录播汇总的演示后端：周次与过期判断都照真实后端的规则。 */

const CROSS = '## 期末复习主线（跨周串联）'
const INCOMPLETE = '录音转录不完整\n\n### 说明\n\n原始转录不完整，暂以课件为准。补录完整字幕后，可更新汇总，补充本周重点。'

/** key 对应材料版本；body 从主题写起，不含「W05｜」 */
interface Note {
  key: string
  ready: boolean
  body: string
}

export interface MockRollup {
  status: T.RecordingRollupStatus
  covered: number[]
  notes: Record<number, Note>
  cross: string
  markdown: string | null
  docx_path: string | null
  warnings: T.WarningItem[]
  updated_at: string | null
  job_id: number | null
  error_message: string | null
}

export class RollupError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message)
  }
}

export const emptyRollup = (): MockRollup => ({
  status: 'idle', covered: [], notes: {}, cross: '', markdown: null, docx_path: null, warnings: [], updated_at: null, job_id: null, error_message: null,
})

const readable = ({ text_status }: MockSource) => text_status === 'ok' || text_status === 'partial'

interface Snapshot {
  code: string
  row: MockRollup
  /** 有录音的周 → 材料版本 */
  keys: Map<number, string>
  available: number[]
  incomplete: number[]
  pending: number[]
  /** 与当前录音仍然一致的提炼结果 */
  cached: Map<number, Note>
}

function snapshot(db: MockDb, courseId: number): Snapshot {
  const course = db.courses.find(({ id }) => id === courseId)
  if (!course) throw new RollupError(404, 'not_found', '没有找到，可能已被移除')
  const row = (db.rollups[courseId] ??= emptyRollup())
  const weeks = new Map<number, MockSource[]>()
  for (const item of db.sources) {
    if (item.course_id !== courseId || item.kind !== 'transcript' || !item.week || item.missing || item.excluded) continue
    weeks.set(item.week, [...(weeks.get(item.week) ?? []), item])
  }
  const numbers = [...weeks.keys()].sort((a, b) => a - b)
  const available = numbers.filter((week) => weeks.get(week)!.some(readable))
  const keys = new Map(numbers.map((week) => {
    const items = weeks.get(week)!
    // 多出一份读不了的字幕，不影响已经能读的那一周。
    const inputs = items.some(readable) ? items.filter(readable) : items
    return [week, inputs.map(({ id, text_status }) => `${id}:${text_status}`).join()]
  }))
  const cached = new Map<number, Note>()
  for (const week of numbers) {
    const note = row.notes[week]
    if (note && note.key === keys.get(week) && note.ready === available.includes(week)) cached.set(week, note)
  }
  return {
    code: course.code, row, keys, available, cached,
    incomplete: numbers.filter((week) => !available.includes(week)),
    pending: available.filter((week) => !cached.has(week)),
  }
}

function assemble(code: string, notes: Map<number, Note>, cross: string): string {
  const weeks = [...notes.keys()].sort((a, b) => a - b)
  return [
    `# ${code} 录播重点提炼汇总（${weekCode(weeks[0]!)}–${weekCode(weeks.at(-1)!)}）`,
    '仅据已归类的课程录音整理，按教学周更新。转录不完整的周次仅保留说明。',
    ...weeks.map((week) => `## ${weekCode(week)}｜${notes.get(week)!.body}`),
    ...(cross ? [CROSS, cross] : []),
  ].join('\n\n')
}

export function rollupStatus(db: MockDb, courseId: number): T.RecordingRollupResponse {
  const { code, row, keys, available, incomplete, pending, cached } = snapshot(db, courseId)
  const weeks = [...keys.keys()].join()
  return {
    course_id: courseId,
    status: row.status,
    covered_weeks: row.covered,
    ready_weeks: available.filter((week) => cached.has(week)),
    incomplete_weeks: incomplete,
    pending_weeks: pending,
    stale: weeks !== row.covered.join() || weeks !== [...cached.keys()].join() ||
      (cached.size > 0 && assemble(code, cached, row.cross) !== row.markdown),
    transcript_week_count: keys.size,
    markdown: row.markdown,
    docx_path: row.docx_path,
    warnings: row.warnings,
    updated_at: row.updated_at,
    job_id: row.status === 'generating' ? row.job_id : null,
    error_message: row.error_message,
  }
}

function publish(db: MockDb, courseId: number, updates: Map<number, string>, cross: string): void {
  const { code, row, keys, cached, incomplete } = snapshot(db, courseId)
  const notes = new Map(cached)
  for (const week of incomplete) notes.set(week, { key: keys.get(week)!, ready: false, body: INCOMPLETE })
  for (const [week, body] of updates) notes.set(week, { key: keys.get(week)!, ready: true, body })
  Object.assign(row, {
    status: 'ready',
    covered: [...notes.keys()].sort((a, b) => a - b),
    notes: Object.fromEntries(notes),
    cross,
    markdown: assemble(code, notes, cross),
    docx_path: `${db.settings.output_dir}/${code}/04_老师上课讲什么/00_${code}_Recording重点提炼汇总.docx`,
    warnings: incomplete.map((week) => ({ code: 'incomplete_transcript', message: `${weekCode(week)} 转录不完整，暂以课件为准。` })),
    updated_at: new Date().toISOString(),
    job_id: null,
    error_message: null,
  } satisfies MockRollup)
}

/** 开始前的检查，返回这次要提炼几周。 */
export function rollupTargets(db: MockDb, courseId: number, force: boolean): number[] {
  const { row, keys, available, pending } = snapshot(db, courseId)
  if (keys.size === 0) throw new RollupError(422, 'no_transcript', '本课程还没有已归类的录音字幕。')
  if (row.status === 'generating') throw new RollupError(409, 'already_generating', '该课程的录播汇总正在生成或已排队。')
  if (!db.settings.llm_model) throw new RollupError(422, 'llm_not_configured', '还没有配置 AI 接口，请先到设置里填写')
  return force ? available : pending
}

export function finishRollup(db: MockDb, courseId: number, targets: number[]): void {
  const { code, available } = snapshot(db, courseId)
  publish(db, courseId, new Map(targets.map((week) => [week, rollupWeek(code, week)])), available.length > 0 ? rollupLine(code) : '')
}

/** 种子数据：前几周已经汇总好，之后又来了新录音。 */
export function seedRollup(db: MockDb, courseId: number, through: number, updated_at: string): void {
  const later = db.sources.filter((item) => item.course_id === courseId && (item.week ?? 0) > through)
  const all = db.sources
  db.sources = all.filter((item) => !later.includes(item))
  finishRollup(db, courseId, snapshot(db, courseId).available)
  db.sources = all
  db.rollups[courseId]!.updated_at = updated_at
}
