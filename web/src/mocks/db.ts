import type * as T from '../api/types'
import { COURSES, type CourseContent } from './content'
import { seedRollup, type MockRollup } from './rollup'
import { examMarkdown, guideMarkdown, OLD_REVIEW, weekMarkdown } from './samples'

/** place：不属于某一周时，它在 Canvas 上原来的位置 */
export type MockSource = T.Source & { place?: Pick<T.CourseModuleGroup, 'name' | 'kind'> }
/** 类型、备考指路、解析状态、关联附件都由课程数据现算 */
export type MockAssignment = Omit<T.AssignmentDetail, 'group' | 'guide' | 'sources' | 'suggestions' | 'assessment_kind' | 'scope_guide'> & { linked: number[] }

export interface MockDb {
  settings: T.SettingsResponse
  courses: T.Course[]
  sources: MockSource[]
  docs: (T.StudyDoc & { source_ids: number[] })[]
  assignments: MockAssignment[]
  jobs: T.Job[]
  /** 以课程编号为键 */
  rollups: Record<number, MockRollup>
  /** 首次自动生成时留着没写的历史周；以课程编号为键 */
  deferred: Record<number, number[]>
  unclaimed: { directory: string; count: number; pending: Partial<T.Source>[] }[]
  nextId: number
}

export type Scenario = 'demo' | 'first-run'

const STORE = 'canvas-kb:mock-db:v7'

/** 后端写进文件名的叫法 */
export const DOC_FILE: Record<T.StudyDocKind, { folder: string; name: string }> = {
  preview: { folder: '02_课前预习', name: '课前预习' },
  review: { folder: '03_课后复习', name: '课后复习' },
  lecture: { folder: '04_老师上课讲什么', name: '老师上课讲什么' },
  guide: { folder: '05_作业解析', name: '作业解析' },
}

const DAY = 86_400_000
const iso = (date: Date) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`

function addDays(date: Date, days: number): Date {
  const next = new Date(date)
  next.setDate(next.getDate() + days)
  return next
}

function source(partial: Partial<MockSource> & Pick<T.Source, 'id' | 'course_id' | 'kind' | 'title'>): MockSource {
  return {
    origin: partial.kind === 'transcript' ? 'echo' : 'canvas',
    bytes: 1_800_000, page_count: null, duration_s: null, recorded_on: null, week: null, week_hint: null,
    assigned_by: 'rule', text_status: 'ok', empty_pages: [], missing: false,
    ...partial,
  }
}

/** 编号：课程 1 第 5 周的第 2 份文件是 1052 */
const sourceId = (course: number, week: number, order: number) => course * 1000 + week * 10 + order
const KIND_ORDER: Record<T.WeeklyKind, number> = { preview: 1, review: 2, lecture: 3 }
export const docIdOf = (course: number, week: number, kind: T.WeeklyKind) => course * 1000 + week * 10 + KIND_ORDER[kind]

export function seed(scenario: Scenario): MockDb {
  const now = Date.now()
  const base: MockDb = {
    settings: {
      output_dir: '~/Canvas-KB', echo_dir: '~/Downloads/EchoTranscripts', calendar: null, canvas_base_url: null,
      llm_base_url: null, llm_model: null, context_length: null, auto_generate: true, llm_mode: 'api',
      canvas_token: { configured: false, expires_on: null }, llm_api_key: { configured: false },
    },
    courses: [], sources: [], docs: [], assignments: [], jobs: [], rollups: {}, deferred: {}, unclaimed: [], nextId: 100_000,
  }
  if (scenario === 'first-run') return base

  Object.assign(base.settings, {
    canvas_base_url: 'https://canvas.example.edu',
    canvas_token: { configured: true, expires_on: iso(addDays(new Date(), 9)) },
    llm_base_url: 'https://api.deepseek.com/v1', llm_model: 'deepseek-chat', llm_api_key: { configured: true },
  })
  const synced = new Date(now - 10 * 60_000).toISOString()
  COURSES.forEach((content, index) => seedCourse(base, index + 1, content, synced))

  /* ---- 少数几处特意安排的状态 ---- */
  const at = (id: number) => base.sources.find((item) => item.id === id)!
  // CS101：第 5 周文件多一些；第 1 周的复习是旧版本写的，照样能读；第 5 周的录音还没进汇总
  base.sources.push(
    source({ id: 1054, course_id: 1, kind: 'slide', title: 'Week 5 - Deletion and Traversal.pptx', week: 5, page_count: 18 }),
    source({ id: 1059, course_id: 1, kind: 'transcript', title: '答疑课录音', week_hint: 9, duration_s: 3120 }),
  )
  // 第 2 门课第 5 周：Canvas 上常见的下划线长文件名
  at(sourceId(2, 5, 1)).title = 'Week5_Lecture5_DEMO9001_2026_2.pdf'
  at(sourceId(2, 5, 2)).title = 'Week5_Tutorial4_Questions_DEMO9001_2026_2.pdf'
  docOf(base, 1, 1, 'review')!.markdown = OLD_REVIEW
  docOf(base, 1, 5, 'review')!.warnings = [{ code: 'unread_pages', message: 'Week 5 - Tutorial.pdf：第 3 页无文字，未读取。' }]
  seedRollup(base, 1, 4, new Date(now - 6 * DAY).toISOString())
  // ECON202：第 2 周录音残缺，汇总里只留说明；第 5 周的录音还没到
  at(sourceId(2, 2, 3)).text_status = 'no_text'
  base.sources = base.sources.filter(({ id }) => id !== sourceId(2, 5, 3))
  removeDocs(base, (doc) => doc.course_id === 2 && ((doc.week === 2 || doc.week === 5) && doc.kind === 'lecture'))
  seedRollup(base, 2, 5, new Date(now - DAY).toISOString())
  // STAT105：还没汇总过；第 2 周课件是扫描件；第 4 周的复习上次没写成
  Object.assign(at(sourceId(3, 2, 1)), { title: 'Week 2 - Handwritten Notes.pdf', text_status: 'no_text', page_count: 12, empty_pages: Array.from({ length: 12 }, (_, i) => i + 1) })
  base.sources = base.sources.filter(({ id }) => id !== sourceId(3, 2, 2))
  removeDocs(base, (doc) => doc.course_id === 3 && doc.week === 2 && doc.kind !== 'lecture')
  removeDocs(base, (doc) => doc.course_id === 3 && doc.week === 4 && doc.kind === 'lecture')
  Object.assign(docOf(base, 3, 4, 'review')!, { status: 'failed', markdown: null, docx_path: null, job_id: 201, error_code: 'llm_rate_limit' })
  base.jobs.push({
    id: 201, kind: 'generate', ref_id: docIdOf(3, 4, 'review'), status: 'failed', stage: 'writing', done: null, total: null, result: null,
    error_code: 'llm_rate_limit', error_message: 'AI 服务繁忙或额度不足，请稍后重试。', created_at: synced, finished_at: synced,
  })
  // MGMT301：首次同步只写了较新的几周，第 1–2 周还没整理
  removeDocs(base, (doc) => doc.course_id === 4 && doc.week! <= 2)
  base.deferred = { 4: [1, 2] }
  seedRollup(base, 4, 12, new Date(now - DAY).toISOString())
  seedWork(base)

  base.unclaimed = [{
    directory: 'Semester 2 Statistics', count: 2,
    pending: [
      { title: '置信区间（补录）', week: 4, week_hint: 4, duration_s: 2100 },
      { title: '日期未知的录音', week: null, week_hint: 0, duration_s: 3300 },
    ],
  }]
  return base
}

const docOf = (db: MockDb, course: number, week: number, kind: T.WeeklyKind) => db.docs.find(({ id }) => id === docIdOf(course, week, kind))
const removeDocs = (db: MockDb, match: (doc: MockDb['docs'][number]) => boolean) => {
  db.docs = db.docs.filter((doc) => !match(doc))
}

/** 每周两份课件、一份录音，三份文档都写好。 */
function seedCourse(db: MockDb, id: number, { code, name, modules, weeks }: CourseContent, synced: string): void {
  db.courses.push({ id, canvas_id: 90_000 + id, code, name, time_zone: null, active: true, last_synced_at: synced })
  weeks.forEach(({ topic, english }, index) => {
    const week = index + 1
    db.sources.push(
      source({ id: sourceId(id, week, 1), course_id: id, kind: 'slide', title: `Week ${week} - ${english}.pptx`, week, week_hint: week, page_count: 28 }),
      source({ id: sourceId(id, week, 2), course_id: id, kind: 'slide', title: `Week ${week} - Tutorial.pdf`, week, week_hint: week, page_count: 6 }),
      source({ id: sourceId(id, week, 3), course_id: id, kind: 'transcript', title: `第 ${week} 讲 ${topic}`, week, week_hint: week, duration_s: 6120 }),
    )
    for (const kind of ['preview', 'review', 'lecture'] as const) {
      const { folder, name: file } = DOC_FILE[kind]
      db.docs.push({
        id: docIdOf(id, week, kind), course_id: id, week, assignment_id: null, kind, mode: 'api', status: 'ready',
        markdown: weekMarkdown(code, week, kind), raw_markdown: null,
        docx_path: `~/Canvas-KB/${code}/${folder}/W${String(week).padStart(2, '0')}_${file}.docx`,
        warnings: [], bundle: null, job_id: null, error_code: null,
        source_ids: [1, 2, 3].map((order) => sourceId(id, week, order)).filter((_, at) => kind === 'review' || (kind === 'lecture') === (at === 2)),
      })
    }
  })
  modules.forEach(([module, files], group) => files.forEach((title, order) => db.sources.push(source({
    id: id * 1000 + 500 + group * 10 + order, course_id: id, title,
    kind: /brief|problem set|starter/i.test(title) ? 'task' : 'slide',
    text_status: /\.(zip|csv)$/i.test(title) ? 'unsupported' : 'ok',
    page_count: 4, place: { kind: 'module', name: module },
  }))))
}

/* ---------- 作业、测验、考试 ---------- */

function seedWork(db: MockDb): void {
  const due = (days: number, hour = 23, minute = 59) => {
    const date = addDays(new Date(), days)
    date.setHours(hour, minute, 0, 0)
    return date.toISOString()
  }
  const work = (id: number, course_id: number, title: string, due_at: string | null, points: number | null, extra: Partial<MockAssignment> = {}) => {
    db.assignments.push({
      id, canvas_id: 70_000 + id, course_id, title, due_at, points, submission_state: 'unsubmitted', done_override: null,
      html_url: `https://canvas.example.edu/courses/${90_000 + course_id}/assignments/${70_000 + id}`,
      group_name: '', group_weight: null, submission_types: ['online_upload'], omit_from_final_grade: false, offline: false,
      week: null, module_name: null, description: '', rubric: [], allowed_extensions: [], linked: [], ...extra,
    })
  }
  const brief = (text: string) => ({ description: `<p>${text}</p>` })
  // 每次小测各占 1%；题目在外部工具里，Canvas 上没有题干，不用 AI 就能写好路标
  const quizzes = (count: number, weight: number) =>
    ({ group_name: 'Quizzes', group_weight: count * weight, submission_types: ['external_tool'] })
  const alone = (group_name: string, group_weight: number) => ({ group_name, group_weight })
  const paper = { submission_types: ['on_paper'], offline: true }

  work(11, 1, 'Assignment 2：实现一棵二叉搜索树', due(11), 100, { ...alone('Assignment 2', 20), week: 5, ...brief('Implement a binary search tree and write a two page report.'), linked: [1511] })
  work(12, 1, 'Final Examination', due(53, 9, 0), 100, { ...alone('Final Exam', 60), ...paper, ...brief('Two hours, closed book.') })
  work(13, 1, 'Assignment 1：链表工具箱', due(-10), 100, { ...alone('Assignment 1', 16), week: 3, ...brief('Write three linked list operations.'), linked: [1510] })
  for (const [index, days] of [[5, 4], [4, -3], [3, -10], [2, -17]] as const) {
    work(10 + index + 10, 1, `Week ${index} Quiz`, due(days, 17, 0), 10, { ...quizzes(4, 1), week: index })
  }
  work(26, 1, 'Reading Log（自愿）', null, null, { submission_types: ['none'], offline: true, omit_from_final_grade: true, html_url: '' })

  work(31, 2, 'Problem Set 3：竞争市场中的厂商', due(1), 15, { group_name: 'Problem Sets', group_weight: 15, week: 5, ...brief('Answer both questions and show your working.'), linked: [2512] })
  work(32, 2, 'Midterm Examination', due(16, 14, 0), 100, { ...alone('Midterm', 30), ...paper, ...brief('Ninety minutes, closed book.') })
  work(33, 2, 'Problem Set 2：弹性与税收', due(-12), 15, { group_name: 'Problem Sets', group_weight: 15, week: 3, ...brief('Two questions.'), linked: [2511] })
  work(34, 2, 'Problem Set 1：供给与需求', due(-26), 15, { group_name: 'Problem Sets', group_weight: 15, week: 1, ...brief('Two questions.'), linked: [2510] })

  // 没有占比数据，卡片退回满分
  work(41, 3, 'Project Proposal：选题与抽样方案', due(18), 20, { ...brief('Groups of three. Two pages as PDF.'), linked: [3510] })
  work(42, 3, 'Final Examination', due(51, 14, 0), 100, { ...alone('Final Exam', 50), ...paper, ...brief('Two hours.') })
  for (const [index, days] of [[4, 3], [3, -4], [2, -11]] as const) {
    work(40 + index + 2, 3, `Week ${index} Quiz`, due(days, 20, 0), 10, { ...quizzes(3, 2), week: index })
  }

  work(51, 4, 'Group Report：一次失败的变革', due(6), 100, { ...alone('Group Report', 25), week: 12, ...brief('2500 words. Apply at least two theories to Case B.'), linked: [4511] })
  work(52, 4, 'Final Examination', due(9, 9, 0), 100, { ...alone('Final Exam', 40), ...paper, ...brief('Two hours, one case.') })
  work(53, 4, 'Case Memo：Northwind Cafe', due(-38), 100, { ...alone('Case Memo', 25), week: 6, ...brief('1000 words.'), linked: [4510] })
  // 每周一次小测，共 10 次，都已结束
  for (let index = 11; index >= 2; index--) work(60 + index, 4, `Week ${index} Quiz`, due(-3 - (11 - index) * 7, 17, 0), 10, { ...quizzes(10, 1), week: index })

  // 早先写好的几份 Word；其余点一下才开始整理
  const guide = (assignment: number, exam: boolean) => {
    const item = db.assignments.find(({ id }) => id === assignment)!
    const code = COURSES[item.course_id - 1]!.code
    db.docs.push({
      id: 90_000 + assignment, course_id: item.course_id, week: null, assignment_id: assignment, kind: 'guide', mode: 'api', status: 'ready',
      markdown: exam ? examMarkdown(`占总成绩 ${item.group_weight}%`, ['Sample Final Exam.pdf']) : guideMarkdown(), raw_markdown: null,
      docx_path: `~/Canvas-KB/${code}/05_作业解析/${item.title}_作业解析.docx`,
      warnings: [], bundle: null, job_id: null, error_code: null, source_ids: [...item.linked],
    })
  }
  for (const id of [11, 13, 31, 33, 53]) guide(id, false)
  guide(12, true)
}

/** 演示数据保存在当前标签页，刷新后仍在；中断的任务按后端规则改为失败。 */
export function load(): MockDb {
  const saved = sessionStorage.getItem(STORE)
  if (!saved) return seed('demo')
  const db = JSON.parse(saved) as MockDb
  for (const job of db.jobs) {
    if (job.status !== 'running' && job.status !== 'queued') continue
    Object.assign(job, { status: 'failed', error_code: 'interrupted', error_message: '应用中途关闭，任务没有完成', finished_at: new Date().toISOString() })
    const target = db.docs.find((item) => item.job_id === job.id)
    if (target) Object.assign(target, { status: 'failed', error_code: 'interrupted' })
    const rollup = Object.values(db.rollups).find((item) => item.job_id === job.id)
    if (rollup) Object.assign(rollup, { status: 'failed', error_message: job.error_message })
  }
  return db
}

export function save(db: MockDb): void {
  sessionStorage.setItem(STORE, JSON.stringify(db))
}
