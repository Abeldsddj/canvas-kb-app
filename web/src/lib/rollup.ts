import type { JobEvent, RecordingRollupResponse } from '../api/types'
import { isActive } from './live'

/** 全课录播汇总：把后端写好的 Markdown 拆成按周的行，后面接期末复习主线。 */

export interface RollupRow {
  week: number
  title: string
  points: string
  stresses: string
  /** 录音残缺的周只有一句说明 */
  note: string
}

export interface RollupPage {
  rows: RollupRow[]
  /** 期末复习主线及之后的内容 */
  review: string
}

export function parseRollup(markdown: string): RollupPage {
  const rows: RollupRow[] = []
  const rest: string[] = []
  for (const part of markdown.split(/^(?=##\s)/m)) {
    const [head = '', ...lines] = part.split('\n')
    const body = lines.join('\n').trim()
    const week = head.match(/^##\s+W(\d+)\s*[｜|:：–—-]?\s*(.*)$/)
    if (!week) {
      if (/^##\s/.test(head)) rest.push(/期末复习主线/.test(head) ? body : part.trim())
      continue
    }
    const row: RollupRow = { week: Number(week[1]), title: week[2]!.trim(), points: '', stresses: '', note: '' }
    for (const block of body.split(/^(?=###\s)/m)) {
      const [title = '', ...text] = block.split('\n')
      const content = text.join('\n').trim()
      if (!/^###\s/.test(title)) row.note += block.trim()
      else if (/核心知识点/.test(title)) row.points = content
      else if (/考点|强调/.test(title)) row.stresses = content
      else row.note += content
    }
    rows.push(row)
  }
  return { rows: rows.sort((a, b) => a.week - b.week), review: rest.join('\n\n') }
}

/** 汇总页顶上那行小字；内容已是最新时为 null。 */
export function rollupNote({ stale, pending_weeks }: Pick<RecordingRollupResponse, 'stale' | 'pending_weeks'>): string | null {
  if (!stale) return null
  return pending_weeks.length > 0 ? `有 ${pending_weeks.length} 周新录音` : '录音有变动'
}

/** 生成中的一句话进度。任务只报做完了几周，不报正在做哪一周。 */
export function rollupProgress(job: JobEvent | undefined): string {
  if (!job) return '正在汇总'
  if (!isActive(job)) return '正在收尾'
  switch (job.stage) {
    case null:
      return '正在排队'
    case 'reading':
      return '正在读录音字幕'
    case 'mapping':
      return job.total ? `正在逐周提炼，已完成 ${Math.min(job.done ?? 0, job.total)}/${job.total} 周` : '正在逐周提炼'
    case 'writing':
      return '正在串联期末复习主线'
    case 'checking':
      return '正在核对内容'
    default:
      return '正在生成 Word'
  }
}
