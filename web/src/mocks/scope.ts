import type * as T from '../api/types'
import { weekCode } from '../lib/format'
import { weeksText } from '../lib/study'
import { readableAttachment } from '../lib/work'
import type { MockAssignment, MockDb } from './db'

/** 演示用的备考指路：规则是后端 study/scope.py 的精简版，结果同样只来自课程里现有的资料。 */

const EXAM_FILE = /\b(exams?|revision|midterm)\b|样卷|复习|试卷/i
const SAMPLE = /\b(sample|past|practice|mock)\b|样卷|往年/i

export function assessmentKind({ title, group_name }: Pick<MockAssignment, 'title' | 'group_name'>): T.AssessmentKind {
  const text = `${title} ${group_name}`
  if (/\b(exams?|examinations?|mid-?terms?)\b|期[中末]考/i.test(text)) return 'exam'
  return /\b(quiz(zes)?|mcqs?|tests?)\b|测验|小测/i.test(text) ? 'quiz' : 'assignment'
}

const amount = (value: number) => String(Number(value.toFixed(1)))

function weightSummary(db: MockDb, item: MockAssignment): string | null {
  const group = db.assignments.filter((other) => other.course_id === item.course_id && other.group_name === item.group_name)
  const parts = item.points === null ? [] : [`满分 ${amount(item.points)}`]
  if (item.omit_from_final_grade) parts.push('本项不计入总评')
  else if (item.group_weight !== null && group.length > 1) {
    const total = group.reduce((sum, { points }) => sum + (points ?? 0), 0)
    const share = total > 0 && item.points !== null ? item.points / total : 1 / group.length
    parts.push(`所属分组 ${item.group_name} 占 ${amount(item.group_weight)}%（共 ${group.length} 项，单次约占 ${amount(item.group_weight * share)}%）`)
  } else if (item.group_weight !== null) parts.push(`占总成绩 ${amount(item.group_weight)}%`)
  return parts.join(' · ') || null
}

export const hasBrief = (item: MockAssignment) => Boolean(item.description || item.rubric.length > 0)

/** 没有题干也没有可读附件的测验：就地写好，不经过 AI。 */
export const isLocal = (db: MockDb, item: MockAssignment) =>
  assessmentKind(item) === 'quiz' && !hasBrief(item) && !db.sources.some((source) => item.linked.includes(source.id) && readableAttachment(source))

export function scopeGuide(db: MockDb, item: MockAssignment): T.AssignmentScopeGuide | null {
  const kind = assessmentKind(item)
  if (kind === 'assignment') return null
  const files = db.sources.filter((source) => source.course_id === item.course_id && !source.missing && source.kind !== 'transcript')
  const slides = files.filter((source) => source.kind === 'slide' && source.week !== null)
  const taught = [...new Set(slides.map(({ week }) => week!))].sort((a, b) => a - b)
  const ready = (doc: T.WeeklyKind) => new Set(db.docs
    .filter((entry) => entry.course_id === item.course_id && entry.kind === doc && entry.status === 'ready')
    .map(({ week }) => week))
  const written = { review: ready('review'), lecture: ready('lecture') }

  let weeks = taught
  if (kind === 'quiz' && item.week != null) {
    // 「Week 5 - Quiz 4」考的是上一周讲完的内容，两周都要看
    const number = Number(item.title.match(/\b(?:quiz|test)\s*(\d{1,2})\b/i)?.[1])
    const before = item.week - 1
    const real = taught.includes(before) || written.review.has(before) || written.lecture.has(before)
    weeks = number === before && real ? [before, item.week] : [item.week]
  }
  const inScope = slides.filter(({ week }) => weeks.includes(week!)).sort((a, b) => a.week! - b.week! || a.id - b.id)
  const papers = files.filter(({ title }) => EXAM_FILE.test(title)).sort((a, b) => Number(SAMPLE.test(b.title)) - Number(SAMPLE.test(a.title)))
  const picked = kind === 'exam' ? [...papers, ...inScope.filter((source) => source.week === weeks.at(-1) && !papers.includes(source))] : inScope
  const suggestion = weeks.length > 0 ? `建议先复习${weeksText(weeks)}的授课内容` : '暂未匹配到教学周'
  return {
    weeks,
    weight_summary: weightSummary(db, item),
    recommended_slides: picked.slice(0, 12).map(({ id, week, title }) => ({ source_id: id, week, title })),
    has_rollup: Boolean(db.rollups[item.course_id]?.markdown),
    review_weeks: weeks.filter((week) => written.review.has(week)),
    lecture_weeks: weeks.filter((week) => written.lecture.has(week)),
    note: `${hasBrief(item) ? '' : 'Canvas 未提供单独题干，'}${suggestion}，实际范围请以课程公告和老师说明为准。`,
  }
}

/** 无题干测验的一页路标，全部由程序拼成。 */
export function quizGuide(db: MockDb, item: MockAssignment): string {
  const scope = scopeGuide(db, item)!
  const links = [
    scope.review_weeks.length > 0 && `${weeksText(scope.review_weeks)}「课后复习」`,
    scope.lecture_weeks.length > 0 && `${weeksText(scope.lecture_weeks)}「老师讲了啥」`,
  ].filter(Boolean)
  return [
    '## 基本信息',
    `- ${scope.weight_summary ?? '满分和占比待确认'}`,
    '- Canvas 截止时间 · 以 Canvas 页面显示的时间为准',
    '- 作答方式 · 外部工具',
    '## 考试范围与建议查看的 PPT',
    `- ${scope.note}`,
    ...scope.recommended_slides.map(({ week, title }) => `- ${week === null ? '' : `${weekCode(week)} · `}${title}`),
    '## 复习指路',
    ...(scope.has_rollup ? ['- 先看「全课录播汇总」，标出需要回看的主题。'] : []),
    links.length > 0
      ? `- 按上方文件名翻阅课件，回看${links.join('、')}，核对没听懂的部分。`
      : '- 按上方文件名翻阅课件，可在课程页按周生成「课后复习」或「老师讲了啥」补缺。',
  ].join('\n\n')
}
