import type { JobEvent } from '../api/types'

const STAGES: Record<NonNullable<JobEvent['stage']>, string> = {
  listing: '正在查看课程内容',
  downloading: '正在下载课件',
  extracting: '正在读取文字',
  reading: '正在阅读材料',
  mapping: '正在整理要点',
  writing: '正在撰写',
  checking: '正在核对引用',
  rendering: '正在生成 Word',
}

/** 例如「正在下载课件 3/12」；后端没有给出总量时不写数字。 */
export function stageText({ stage, done, total }: JobEvent): string {
  if (!stage) return '排队中'
  return total && done !== null ? `${STAGES[stage]} ${Math.min(done, total)}/${total}` : STAGES[stage]
}
