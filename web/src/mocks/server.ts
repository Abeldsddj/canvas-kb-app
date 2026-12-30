import type { EventHandlers } from '../api/events'
import type { ApiRequest } from '../api/http'
import type * as T from '../api/types'
import { isScan, KIND_NAME, NEED } from '../lib/study'
import { readableAttachment } from '../lib/work'
import { DOC_FILE, load, save, seed, type MockAssignment, type MockDb, type MockSource, type Scenario } from './db'
import { finishRollup, RollupError, rollupStatus, rollupTargets } from './rollup'
import { examMarkdown, guideMarkdown, weekMarkdown } from './samples'
import { assessmentKind, isLocal, quizGuide, scopeGuide } from './scope'

let db = load()
const listeners = new Set<EventHandlers>()
const timers = new Map<number, number>()
/** 与后端一致：生成任务逐个执行，其余排队。 */
const queued = new Map<number, () => void>()

export function subscribeMock(handlers: EventHandlers): () => void {
  listeners.add(handlers)
  return () => listeners.delete(handlers)
}

export function resetMock(scenario: Scenario): void {
  db = seed(scenario)
  save(db)
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

class MockError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message)
  }
}

function found<V>(value: V | undefined): V {
  if (value === undefined) throw new MockError(404, 'not_found', '没有找到，可能已被移除')
  return value
}

const changed = (scope: T.ChangedScope, course_id: number | null = null) =>
  listeners.forEach((handler) => handler.onChanged({ scope, course_id }))

function emit(job: T.Job): void {
  const { id, kind, ref_id, status, stage, done, total } = job
  listeners.forEach((handler) => handler.onJob({ id, kind, ref_id, status, stage, done, total }))
}

function needAi(): void {
  const { llm_model, llm_base_url, llm_api_key } = db.settings
  if (llm_model && (llm_api_key.configured || llm_base_url?.includes('127.0.0.1'))) return
  throw new MockError(422, 'llm_not_configured', '还没有配置 AI 接口，请先到设置里填写')
}

/* ---------- 任务 ---------- */

interface Step {
  stage: NonNullable<T.Job['stage']>
  ms: number
  done?: number
  total?: number
}

function startJob(kind: T.JobKind, ref_id: number | null, steps: Step[], onEnd: () => void): T.Job {
  const job: T.Job = {
    id: db.nextId++,
    kind,
    ref_id,
    status: 'queued',
    stage: null,
    done: null,
    total: null,
    result: null,
    error_code: null,
    error_message: null,
    created_at: new Date().toISOString(),
    finished_at: null,
  }
  db.jobs.push(job)
  const run = (index: number) => {
    const step = steps[index]
    if (step) {
      Object.assign(job, { status: 'running', stage: step.stage, done: step.done ?? null, total: step.total ?? null })
      timers.set(job.id, window.setTimeout(() => run(index + 1), step.ms))
    } else {
      timers.delete(job.id)
      Object.assign(job, { status: 'succeeded', done: null, total: null, finished_at: new Date().toISOString() })
      onEnd()
      if (kind === 'generate') runNext()
    }
    save(db)
    emit(job)
  }
  const begin = () => void timers.set(job.id, window.setTimeout(() => run(0), 400))
  const busy = kind === 'generate' && db.jobs.some((item) => item.kind === 'generate' && timers.has(item.id))
  if (busy) queued.set(job.id, begin)
  else begin()
  return job
}

function runNext(): void {
  const [next] = queued
  if (!next) return
  queued.delete(next[0])
  next[1]()
}

function cancelJobs(ids: number[]): T.BatchCancelResponse {
  const live = ids.filter((id) => queued.has(id) || timers.has(id))
  // 先清掉排队的，免得取消运行中的任务时又放出下一个。
  for (const id of live) queued.delete(id)
  for (const id of live) {
    window.clearTimeout(timers.get(id))
    timers.delete(id)
    const job = found(db.jobs.find((item) => item.id === id))
    Object.assign(job, { status: 'cancelled', finished_at: new Date().toISOString() })
    // 取消的那次不留痕迹，页面回到上一版或“可生成”。
    db.docs = db.docs.filter((item) => item.job_id !== id)
    emit(job)
    for (const [course, rollup] of Object.entries(db.rollups)) {
      if (rollup.job_id !== id) continue
      Object.assign(rollup, { status: 'failed', job_id: null, error_message: '生成已取消。' })
      changed('recording_rollup', Number(course))
    }
  }
  if (live.length > 0) {
    changed('study_docs')
    if (!db.jobs.some((item) => item.kind === 'generate' && timers.has(item.id))) runNext()
  }
  return { cancelled: live, unchanged: ids.filter((id) => !live.includes(id)) }
}

function startSync(courseIds: number[] | null | undefined): T.Job {
  const active = db.jobs.find((job) => job.kind === 'sync' && timers.has(job.id))
  if (active) return active
  if (!db.settings.canvas_token.configured || !db.settings.canvas_base_url) {
    throw new MockError(422, 'canvas_not_configured', '还没有连接 Canvas，请先到设置里填写学校网址和令牌')
  }
  const steps: Step[] = [
    { stage: 'listing', ms: 1800 },
    ...Array.from({ length: 7 }, (_, i): Step => ({ stage: 'downloading', ms: 420, done: i, total: 7 })),
    { stage: 'extracting', ms: 1600 },
  ]
  const job = startJob('sync', null, steps, () => {
    job.result = {
      skipped_count: 0,
      skipped_items: [],
    }
    const now = new Date().toISOString()
    for (const course of db.courses) {
      if (course.canvas_id !== null && course.active && (!courseIds || courseIds.includes(course.id))) {
        course.last_synced_at = now
      }
    }
    changed('courses')
    changed('sources')
    changed('assignments')
  })
  return job
}

/* ---------- 汇总视图 ---------- */

const readable = (source: T.Source) =>
  source.text_status === 'ok' || source.text_status === 'partial'
const usable = (source: T.Source) => !source.excluded && !source.missing && (readable(source) || source.text_status === 'no_text')

const charsOf = (source: T.Source) =>
  !readable(source)
    ? 0
    : source.kind === 'transcript'
      ? Math.round((source.duration_s ?? 3000) * 13.6)
      : ((source.page_count ?? 10) - source.empty_pages.length) * 420

function weekChars(courseId: number, week: number | null, kind: T.SourceKind): number {
  return db.sources
    .filter((item) => item.course_id === courseId && item.week === week && item.kind === kind && usable(item))
    .reduce((sum, item) => sum + charsOf(item), 0)
}

const STATES: Record<T.StudyDocStatus, T.WeekDocState> = {
  queued: 'generating',
  running: 'generating',
  awaiting_paste: 'awaiting_paste',
  ready: 'ready',
  failed: 'failed',
}

function weekDoc(courseId: number, week: number | null, kind: T.WeeklyKind): T.WeekDoc {
  const sources = db.sources.filter((item) => item.course_id === courseId && item.week === week && usable(item))
  const docs = db.docs.filter((item) => item.course_id === courseId && item.week === week && item.kind === kind)
  const latest = docs.at(-1)
  if (latest) {
    // 预习只看课件，「老师上课讲什么」只看录音，复习两样都看。
    const relevant = sources.filter((item) => kind === 'review' || item.kind === NEED[kind])
    // 只有出现新材料才算“有更新”；学生主动取消勾选的不算。
    const newest = Math.max(0, ...latest.source_ids)
    const used = (item: T.Source) => latest.source_ids.includes(item.id)
    // 没有录音时写的复习，后来有了录音就算更新，哪怕是从“未归类”移过来的旧录音。
    const firstRecording = kind === 'review' && !db.sources.some((item) => item.kind === 'transcript' && used(item))
    const stale = latest.status === 'ready' &&
      relevant.some((item) => !used(item) && (item.id > newest || (firstRecording && item.kind === 'transcript')))
    return {
      state: STATES[latest.status],
      doc_id: latest.id,
      ready_doc_id: docs.findLast((item) => item.status === 'ready')?.id ?? null,
      stale,
      blocked_reason: null,
    }
  }
  const reason = sources.some((item) => item.kind === NEED[kind]) ? null : MISSING[NEED[kind]]
  return { state: reason ? 'blocked' : 'available', doc_id: null, ready_doc_id: null, stale: false, blocked_reason: reason }
}

const MISSING: Record<T.SourceKind, string> = { slide: 'no_slides', transcript: 'no_transcript', task: 'no_brief' }

const ref = ({ id, code, name }: T.Course): T.CourseRef => ({ id, code, name })

/** 与后端一致：只有真有材料或文档的周。 */
function filledWeeks(courseId: number): number[] {
  const found = [...db.sources, ...db.docs].filter((item) => item.course_id === courseId).map((item) => item.week)
  return [...new Set(found.filter((week) => week !== null))].sort((a, b) => a - b)
}

function overview(): T.OverviewResponse {
  const courses = db.courses.filter((course) => course.active).map((course): T.OverviewCourse => {
    const weeks = filledWeeks(course.id)
    const focus = weeks.at(-1) ?? null
    const sources = db.sources.filter((item) => item.course_id === course.id && focus !== null && item.week === focus)
    return {
      course: ref(course),
      focus_week: focus,
      week_count: weeks.length,
      max_week: weeks.at(-1) ?? null,
      slide_count: sources.filter((item) => item.kind === 'slide').length,
      transcript_count: sources.filter((item) => item.kind === 'transcript').length,
      preview: weekDoc(course.id, focus, 'preview'),
      review: weekDoc(course.id, focus, 'review'),
      lecture: weekDoc(course.id, focus, 'lecture'),
    }
  })
  const focused = courses.map((item) => item.focus_week).filter((week) => week !== null)
  const expires = db.settings.canvas_token.expires_on
  const days = expires ? Math.ceil((Date.parse(expires) - Date.now()) / 86_400_000) : null
  const soon = Date.now() + 7 * 86_400_000
  return {
    week: focused.length > 0 ? Math.max(...focused) : null,
    week_start: null,
    week_end: null,
    last_synced_at: db.courses.map((item) => item.last_synced_at).filter((item) => item !== null).sort().at(-1) ?? null,
    courses,
    assignments: db.assignments
      .filter((item) => item.due_at && Date.parse(item.due_at) >= Date.now() && Date.parse(item.due_at) <= soon)
      .sort((a, b) => (a.due_at ?? '').localeCompare(b.due_at ?? ''))
      .map(assignmentItem),
    unclaimed: db.unclaimed.map(({ directory, count }) => ({ directory, count })),
    warnings: [
      ...courses.flatMap(({ course: { id, code } }) => {
        const started = new Set(db.docs.filter((doc) => doc.course_id === id && doc.status !== 'failed').map(({ week }) => week))
        const left = (db.deferred[id] ?? []).filter((week) => !started.has(week)).length
        return left > 0 ? [{ code: 'auto_generate_summary', message: `${code} 首次自动生成仅处理最新一周，另有 ${left} 个历史周可按需补齐。` }] : []
      }),
      ...(days !== null && days <= 14 ? [{ code: 'canvas_token_expiring', message: `Canvas 令牌还有 ${days} 天到期，请提前生成新的` }] : []),
    ],
  }
}

const summary = ({ id, kind, title, text_status, empty_pages, page_count, duration_s, week_hint, assigned_by, missing, excluded = false }: MockSource): T.SourceSummary =>
  ({ id, kind, title, text_status, empty_pages, page_count, duration_s, week_hint, assigned_by, missing, excluded })

const GROUP_ORDER: T.CourseModuleGroup['kind'][] = ['module', 'assignment', 'page', 'unsorted']

function moduleGroups(courseId: number): T.CourseModuleGroup[] {
  const groups = new Map<string, T.CourseModuleGroup>()
  for (const item of db.sources) {
    if (item.course_id !== courseId || item.week !== null) continue
    const { kind, name } = item.place ?? { kind: 'unsorted' as const, name: '未归类' }
    const key = kind === 'module' ? `module:${name}` : kind
    if (!groups.has(key)) groups.set(key, { key, name, kind, sources: [] })
    groups.get(key)!.sources.push(summary(item))
  }
  return [...groups.values()].sort((a, b) => GROUP_ORDER.indexOf(a.kind) - GROUP_ORDER.indexOf(b.kind))
}

function courseWeeks(id: number): T.CourseWeeksResponse {
  const course = found(db.courses.find((item) => item.id === id))
  return {
    course: ref(course),
    weeks: filledWeeks(id).map((week) => ({
      week,
      sources: db.sources.filter((item) => item.course_id === id && item.week === week).map(summary),
      slide_chars: weekChars(id, week, 'slide'),
      transcript_chars: weekChars(id, week, 'transcript'),
      preview: weekDoc(id, week, 'preview'),
      review: weekDoc(id, week, 'review'),
      lecture: weekDoc(id, week, 'lecture'),
    })),
    module_groups: moduleGroups(id),
  }
}

/* ---------- 作业 ---------- */

const publicSource = ({ place: _place, ...source }: MockSource): T.Source => source
const linkedSources = (item: MockAssignment) => db.sources.filter((source) => item.linked.includes(source.id))

function guideDoc(item: MockAssignment): T.WeekDoc {
  const readableIds = linkedSources(item).filter(readableAttachment).map(({ id }) => id)
  // 测验与考试总能给出路标，不会因为缺说明而卡住
  const brief = Boolean(assessmentKind(item) !== 'assignment' || item.description || item.rubric.length > 0 || readableIds.length > 0)
  const docs = db.docs.filter((doc) => doc.assignment_id === item.id)
  const latest = docs.at(-1)
  const ready = docs.findLast((doc) => doc.status === 'ready')
  const current = latest?.status === 'failed' && ready ? ready : latest
  return {
    state: latest ? STATES[latest.status] : brief ? 'available' : 'blocked',
    doc_id: latest?.id ?? null,
    ready_doc_id: ready?.id ?? null,
    stale: current !== undefined && [...current.source_ids].sort().join() !== [...readableIds].sort().join(),
    blocked_reason: brief ? null : 'no_brief',
  }
}

function assignmentItem(item: MockAssignment): T.AssignmentItem {
  const { description: _d, allowed_extensions: _a, linked: _l, ...rest } = item
  const count = db.assignments.filter((other) => other.course_id === item.course_id && other.group_name === item.group_name).length
  return {
    ...rest,
    group: item.group_name ? { name: item.group_name, weight: item.group_weight, count } : null,
    guide: guideDoc(item),
    assessment_kind: assessmentKind(item),
    scope_guide: scopeGuide(db, item),
    sources: linkedSources(item).map(publicSource),
  }
}

function assignmentDetail(item: MockAssignment): T.AssignmentDetail {
  return {
    ...assignmentItem(item),
    description: item.description,
    allowed_extensions: item.allowed_extensions,
    sources: linkedSources(item).map(publicSource),
    rubric: item.rubric,
    suggestions: [],
  }
}

function createGuide(id: number, mode: T.StudyDocMode): Response {
  const item = found(db.assignments.find((assignment) => assignment.id === id))
  const course = found(db.courses.find(({ id }) => id === item.course_id))
  const { state, blocked_reason } = guideDoc(item)
  if (blocked_reason) throw new MockError(422, 'no_brief', '请先上传或关联有可读文字的作业说明文件。')
  if (state === 'generating') throw new MockError(409, 'already_generating', '该作业的解析正在生成或已排队')
  const doc = newDoc({ course_id: item.course_id, week: null, assignment_id: id, kind: 'guide', mode },
    linkedSources(item).filter(readableAttachment).map((source) => source.id))
  if (isLocal(db, item)) {
    // 两种模式都一样：不排队、不用 Key，当场写好
    db.docs.push(doc)
    Object.assign(doc, { mode: 'api', status: 'ready', docx_path: docxPath(course, doc), markdown: quizGuide(db, item) })
    changed('study_docs', course.id)
    return json({ id: doc.id, status: 'ready', docx_path: doc.docx_path, warnings: [] })
  }
  needAi()
  return generateDoc(course, doc, [], () => ({
    markdown: assessmentKind(item) === 'assignment' ? guideMarkdown() : assessmentKind(item) === 'exam' ? examMarkdown(scopeGuide(db, item)?.weight_summary ?? '占比待确认', scopeGuide(db, item)?.recommended_slides.map(({ title }) => title) ?? []) : quizGuide(db, item),
    warnings: [],
  }))
}

/* ---------- 全课录播汇总 ---------- */

function generateRollup(courseId: number, force: boolean): Response {
  const targets = rollupTargets(db, courseId, force)
  const total = targets.length
  const job = startJob(
    'generate',
    null,
    [
      { stage: 'reading', ms: 1200 },
      ...targets.map((_, done): Step => ({ stage: 'mapping', ms: 1800, done, total })),
      { stage: 'writing', ms: 2400 },
      { stage: 'checking', ms: 600 },
      { stage: 'rendering', ms: 900 },
    ],
    () => {
      finishRollup(db, courseId, targets)
      changed('recording_rollup', courseId)
    },
  )
  Object.assign(db.rollups[courseId]!, { status: 'generating', job_id: job.id, error_message: null })
  changed('recording_rollup', courseId)
  return json({ job_id: job.id }, 202)
}

/* ---------- 生成 ---------- */

const publicDoc = ({ source_ids: _ids, ...doc }: MockDb['docs'][number]): T.StudyDoc => doc

function docxPath(course: T.Course, { week, kind, assignment_id }: MockDoc): string {
  const versions = db.docs.filter((item) =>
    item.course_id === course.id && item.week === week && item.assignment_id === assignment_id && item.kind === kind && item.docx_path).length
  const suffix = versions > 0 ? `_v${versions + 1}` : ''
  if (week === null) {
    const title = db.assignments.find(({ id }) => id === assignment_id)?.title.replace(/[\\/:*?"<>|]/g, '_')
    return `${db.settings.output_dir}/${course.code}/${DOC_FILE[kind].folder}/${title}_${DOC_FILE[kind].name}${suffix}.docx`
  }
  return `${db.settings.output_dir}/${course.code}/${DOC_FILE[kind].folder}/W${String(week).padStart(2, '0')}_${DOC_FILE[kind].name}${suffix}.docx`
}

type MockDoc = MockDb['docs'][number]

function newDoc(target: Pick<MockDoc, 'course_id' | 'week' | 'assignment_id' | 'kind' | 'mode'>, source_ids: number[]): MockDoc {
  return {
    id: db.nextId++,
    ...target,
    status: 'queued',
    markdown: null,
    raw_markdown: null,
    docx_path: null,
    warnings: [],
    bundle: null,
    job_id: null,
    error_code: null,
    source_ids,
  }
}

function generateDoc(course: T.Course, doc: MockDoc, mapping: Step[], result: () => Pick<T.StudyDoc, 'markdown' | 'warnings'>): Response {
  db.docs.push(doc)
  const job = startJob(
    'generate',
    doc.id,
    [
      { stage: 'reading', ms: 1600 },
      ...mapping,
      { stage: 'writing', ms: 4200 },
      { stage: 'checking', ms: 1200 },
      { stage: 'rendering', ms: 900 },
    ],
    () => {
      Object.assign(doc, { status: 'ready', docx_path: docxPath(course, doc), ...result() })
      changed('study_docs', course.id)
    },
  )
  doc.job_id = job.id
  save(db)
  changed('study_docs', course.id)
  return json({ id: doc.id, status: 'queued', job_id: job.id }, 202)
}

function createDoc(body: T.StudyDocCreate): Response {
  const course = found(db.courses.find((item) => item.id === body.course_id))
  const available = db.sources.filter((item) => item.course_id === course.id && item.week === body.week && usable(item))
  const picked = available
    .filter((item) => body.source_ids?.includes(item.id) ?? true)
    .filter((item) => ({
      preview: item.kind === 'slide',
      review: true,
      lecture: item.kind === 'transcript' || !isScan(item),
    })[body.kind])
  const need = NEED[body.kind]
  if (!picked.some((item) => item.kind === need)) {
    throw new MockError(422, MISSING[need], `还缺${need === 'slide' ? '课件' : '录音字幕'}，暂时不能生成${KIND_NAME[body.kind]}`)
  }
  if (db.docs.some((item) => item.course_id === course.id && item.week === body.week && item.kind === body.kind && item.status === 'queued')) {
    throw new MockError(409, 'already_generating', '该周同类型文档正在生成或已排队')
  }
  const doc = newDoc(
    { course_id: course.id, week: body.week, assignment_id: null, kind: body.kind, mode: body.mode },
    picked.map((item) => item.id),
  )

  needAi()
  if (need === 'slide' && picked.every((item) => item.kind !== 'slide' || isScan(item))) {
    throw new MockError(422, 'scans_only', '所选课件都是扫描件，自动生成读不到文字')
  }
  const long = picked.reduce((sum, item) => sum + (item.duration_s ?? 0), 0) > 9000
  const mapping: Step[] = long
    ? Array.from({ length: 5 }, (_, i) => ({ stage: 'mapping', ms: 900, done: i, total: 5 }))
    : []
  return generateDoc(course, doc, mapping, () => ({
    markdown: weekMarkdown(course.code, body.week, body.kind, picked.some((item) => item.kind === 'transcript')),
    warnings: pageWarnings(picked),
  }))
}

async function createBatch(courseId: number, { items, mode }: T.BatchStudyDocCreate): Promise<Response> {
  found(db.courses.find((item) => item.id === courseId))
  if (items.length < 1 || items.length > 30) throw new MockError(422, 'validation_error', '一次请选择 1 至 30 份')
  const created: T.BatchStudyDocCreated[] = []
  const skipped: T.BatchStudyDocSkipped[] = []
  const seen = new Set<string>()
  for (const { week, kind } of [...items].sort((a, b) => a.week - b.week)) {
    const key = `${week}-${kind}`
    if (seen.has(key)) {
      skipped.push({ week, kind, code: 'duplicate', message: '本批次已包含该项。' })
      continue
    }
    seen.add(key)
    try {
      const doc = (await createDoc({ course_id: courseId, week, kind, mode }).json()) as T.StudyDocCreated
      const estimated_chars = weekChars(courseId, week, 'slide') + (kind === 'preview' ? 0 : weekChars(courseId, week, 'transcript'))
      const base = { week, kind, doc_id: doc.id, estimated_chars }
      if (doc.status === 'queued') created.push({ ...base, status: 'queued', job_id: doc.job_id, bundle: null })
    } catch (error) {
      if (!(error instanceof MockError)) throw error
      skipped.push({ week, kind, code: error.code, message: error.message })
    }
  }
  const total_estimated_chars = created.reduce((sum, item) => sum + item.estimated_chars, 0)
  return json({ created, skipped, total_estimated_chars }, 202)
}

const pageWarnings = (sources: MockDb['sources']): T.WarningItem[] =>
  sources
    .filter((item) => item.empty_pages.length > 0)
    .map((item) => ({ code: 'unread_pages', message: `${item.title}：第 ${item.empty_pages.join('、')} 页无文字，未读取。` }))

/* ---------- 路由 ---------- */

function patchSettings(body: T.SettingsPatch): T.SettingsResponse {
  const { canvas_token, canvas_token_expires_on, llm_api_key, output_dir, echo_dir, ...plain } = body
  const settings = db.settings
  if (plain.canvas_base_url) {
    const url = URL.parse(plain.canvas_base_url)
    if (!url || url.protocol !== 'https:' || url.username || url.password || url.search || url.hash) {
      throw new MockError(422, 'validation_error', '请填写学校 Canvas 的 HTTPS 网址')
    }
  }
  Object.assign(settings, plain)
  if (output_dir !== undefined) settings.output_dir = output_dir ?? '~/Canvas-KB'
  if (echo_dir !== undefined) settings.echo_dir = echo_dir ?? '~/Downloads/EchoTranscripts'
  if (canvas_token !== undefined) settings.canvas_token = { configured: Boolean(canvas_token), expires_on: null }
  if (canvas_token_expires_on !== undefined) settings.canvas_token.expires_on = canvas_token_expires_on
  if (llm_api_key !== undefined) settings.llm_api_key = { configured: Boolean(llm_api_key) }
  return settings
}

async function route(req: ApiRequest): Promise<Response> {
  const url = new URL(req.path, 'http://mock.local')
  const [, resource = '', a, b, c] = url.pathname.split('/').filter(Boolean)
  const id = Number(a)
  const body = req.body as never

  switch (`${req.method} ${resource}${a === undefined ? '' : Number.isNaN(id) ? `/${a}` : '/:id'}${b ? `/${b}` : ''}${c ? `/${Number.isNaN(Number(c)) ? c : ':id'}` : ''}`) {
    case 'GET health':
      return json({ status: 'ok', version: '0.1.0', pid: 0 })
    case 'POST shutdown':
      return json({ ok: true })
    case 'GET settings':
      return json(db.settings)
    case 'PATCH settings':
      return json(patchSettings(body))
    case 'POST settings/test': {
      await wait(900)
      const { target } = body as { target: T.ConnectionTarget }
      if (target === 'canvas') {
        return json(
          db.settings.canvas_token.configured && db.settings.canvas_base_url
            ? { ok: true, message: '连接成功，找到 4 门课程' }
            : { ok: false, message: '请填写学校 Canvas 网址和访问令牌' },
        )
      }
      return json(
        db.settings.llm_base_url && db.settings.llm_model
          ? { ok: true, message: `连接成功，${db.settings.llm_model} 可以使用` }
          : { ok: false, message: '请先填写接口地址和模型名' },
      )
    }
    case 'GET overview':
      return json(overview())
    case 'GET courses':
      return json(db.courses)
    case 'POST courses': {
      const { code, name } = body as T.CourseCreate
      if (db.courses.some((item) => item.code.toLowerCase() === code.toLowerCase())) {
        throw new MockError(422, 'course_exists', `已经有 ${code} 这门课了`)
      }
      const course: T.Course = { id: db.nextId++, canvas_id: null, code, name, time_zone: null, active: true, last_synced_at: null }
      db.courses.push(course)
      changed('courses')
      return json(course, 201)
    }
    case 'PATCH courses/:id': {
      const course = found(db.courses.find((item) => item.id === id))
      course.active = (body as { active: boolean }).active
      changed('courses', id)
      return json(course)
    }
    case 'GET courses/:id/weeks':
      return json(courseWeeks(id))
    case 'GET courses/:id/recording-rollup':
      return json(rollupStatus(db, id))
    case 'POST courses/:id/recording-rollup/generate':
      return generateRollup(id, (body as T.RecordingRollupGenerate | undefined)?.force ?? false)
    case 'POST courses/:id/recording-rollup/open':
      if (!db.rollups[id]?.docx_path) throw new MockError(404, 'file_not_found', '文件或目录不存在')
      return json({ ok: true })
    case 'POST courses/:id/study-docs/batch':
      return createBatch(id, body)
    case 'POST sources': {
      const form = req.form as FormData
      const file = form.get('file') as File
      const kind = form.get('kind') as T.SourceKind
      await wait(700)
      if (file.size === 0) throw new MockError(422, 'empty_file', '文件是空的，请重新导出后再拖入')
      const week = form.get('week')
      const course_id = Number(form.get('course_id'))
      const target = form.get('assignment_id')
      const assignment = target === null ? null : found(db.assignments.find((item) => item.id === Number(target)))
      const created: MockSource = {
        id: db.nextId++,
        course_id,
        kind,
        origin: 'upload',
        title: file.name,
        bytes: file.size,
        page_count: kind === 'transcript' ? null : 20,
        duration_s: kind === 'transcript' && !file.name.endsWith('.txt') ? 6480 : null,
        recorded_on: null,
        week: week === null ? null : Number(week),
        week_hint: null,
        assigned_by: 'user',
        text_status: 'pending',
        empty_pages: [],
        missing: false,
        ...(assignment && { place: { kind: 'assignment', name: '作业相关资料' } }),
      }
      db.sources.push(created)
      assignment?.linked.push(created.id)
      window.setTimeout(() => {
        created.text_status = 'ok'
        save(db)
        changed('sources', course_id)
      }, 1500)
      if (assignment) changed('assignments', course_id)
      changed('sources', course_id)
      return json(publicSource(created), 201)
    }
    case 'PATCH sources/:id': {
      const item = found(db.sources.find((source) => source.id === id))
      Object.assign(item, body, { assigned_by: 'user' })
      if (item.week !== null && item.kind === 'task') item.kind = 'slide'
      changed('sources', item.course_id)
      return json(publicSource(item))
    }
    case 'POST echo/scan':
      return json({ added: 0, unclaimed: db.unclaimed.reduce((sum, item) => sum + item.count, 0) })
    case 'POST echo/claims': {
      const { directory, course_id } = body as T.EchoClaimRequest
      const entry = found(db.unclaimed.find((item) => item.directory === directory))
      db.unclaimed = db.unclaimed.filter((item) => item !== entry)
      for (const item of entry.pending) {
        db.sources.push({
          id: db.nextId++, course_id, kind: 'transcript', origin: 'echo', title: '录音', bytes: 90_000, page_count: null,
          duration_s: null, recorded_on: null, week: null, week_hint: null, assigned_by: 'rule', text_status: 'ok',
          empty_pages: [], missing: false, ...item,
        })
      }
      changed('sources', course_id)
      return json({ ok: true })
    }
    case 'POST study-docs':
      return createDoc(body)
    case 'GET study-docs/:id':
      return json(publicDoc(found(db.docs.find((item) => item.id === id))))
    case 'GET assignments': {
      const filter = url.searchParams.get('course_id')
      return json(db.assignments.filter((item) => filter === null || item.course_id === Number(filter)).map(assignmentItem))
    }
    case 'PATCH assignments/:id': {
      const item = found(db.assignments.find((assignment) => assignment.id === id))
      item.done_override = (body as T.AssignmentPatch).done_override
      changed('assignments', item.course_id)
      return json(assignmentItem(item))
    }
    case 'GET assignments/:id':
      return json(assignmentDetail(found(db.assignments.find((item) => item.id === id))))
    case 'POST assignments/:id/guide':
      return createGuide(id, (body as { mode: T.StudyDocMode }).mode)
    case 'POST sync':
      return json({ job_id: startSync((body as { course_ids?: number[] | null } | undefined)?.course_ids).id }, 202)
    case 'GET jobs/:id':
      return json(found(db.jobs.find((item) => item.id === id)))
    case 'POST jobs/:id/cancel': {
      const job = found(db.jobs.find((item) => item.id === id))
      cancelJobs([id])
      return json(job)
    }
    case 'POST open':
      return json({ ok: true })
    default:
      throw new MockError(404, 'not_found', `演示模式没有实现 ${req.method} ${req.path}`)
  }
}

export async function handleMock(req: ApiRequest): Promise<Response> {
  await wait(120 + Math.random() * 120)
  if (req.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
  try {
    const response = await route(req)
    if (req.method !== 'GET') save(db)
    return response
  } catch (error) {
    if (error instanceof MockError || error instanceof RollupError) return json({ error: { code: error.code, message: error.message } }, error.status)
    throw error
  }
}
