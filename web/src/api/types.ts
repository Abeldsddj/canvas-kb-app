/** 与 docs/openapi.json 逐字段对应。契约变更时只改这里。 */

/** task：作业说明、评分标准等考核材料，不参与每周文档 */
export type SourceKind = 'slide' | 'transcript' | 'task'
export type SourceOrigin = 'canvas' | 'echo' | 'upload'
export type AssignedBy = 'rule' | 'user'
export type TextStatus = 'pending' | 'ok' | 'partial' | 'no_text' | 'unsupported' | 'error'
/** 按周生成的三种 */
export type WeeklyKind = 'preview' | 'review' | 'lecture'
/** guide 是作业解析或备考路标，按作业而不是按周生成 */
export type StudyDocKind = WeeklyKind | 'guide'
export type StudyDocMode = 'api' | 'web'
export type StudyDocStatus = 'queued' | 'running' | 'awaiting_paste' | 'ready' | 'failed'
export type WeekDocState =
  | 'blocked'
  | 'available'
  | 'generating'
  | 'awaiting_paste'
  | 'ready'
  | 'failed'
export type JobKind = 'sync' | 'generate'
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
export type SyncStage = 'listing' | 'downloading' | 'extracting'
export type GenerateStage = 'reading' | 'mapping' | 'writing' | 'checking' | 'rendering'

export interface ErrorResponse {
  error: { code: string; message: string }
}

export interface WarningItem {
  code: string
  message: string
}

export interface OkResponse {
  ok: boolean
}

export interface HealthResponse {
  status: 'ok'
  version: string
  pid: number
}

/* ---------- 设置 ---------- */

export interface Holiday {
  start: string
  end: string
}

export interface AcademicCalendar {
  week_one_monday: string
  holidays?: Holiday[]
}

export interface SettingsResponse {
  holiday_weeks?: number[]
  output_dir: string
  echo_dir: string
  calendar?: AcademicCalendar | null
  canvas_base_url?: string | null
  llm_base_url?: string | null
  llm_model?: string | null
  context_length?: number | null
  /** 同步和字幕更新后自动生成。新库默认开启，已有配置或课程的旧库默认关闭 */
  auto_generate?: boolean
  /** 自动生成只在 api 模式、且模型与凭据可用时运行 */
  llm_mode?: StudyDocMode
  canvas_token: { configured: boolean; expires_on: string | null }
  llm_api_key: { configured: boolean }
}

/** 只提交要改的字段；显式 null 表示清除。 */
export interface SettingsPatch {
  output_dir?: string | null
  echo_dir?: string | null
  calendar?: AcademicCalendar | null
  canvas_base_url?: string | null
  llm_base_url?: string | null
  llm_model?: string | null
  context_length?: number | null
  auto_generate?: boolean
  llm_mode?: StudyDocMode
  canvas_token?: string | null
  canvas_token_expires_on?: string | null
  llm_api_key?: string | null
}

export type ConnectionTarget = 'canvas' | 'llm'

export interface TestConnectionResponse {
  ok: boolean
  message: string
}

/* ---------- 课程 ---------- */

export interface CourseRef {
  id: number
  code: string
  name: string
}

export interface Course extends CourseRef {
  canvas_id: number | null
  time_zone: string | null
  active: boolean
  last_synced_at: string | null
}

export interface CourseCreate {
  code: string
  name: string
}

export interface WeekDoc {
  state: WeekDocState
  doc_id: number | null
  ready_doc_id?: number | null
  stale: boolean
  blocked_reason: string | null
}

export interface SourceSummary {
  id: number
  kind: SourceKind
  title: string
  text_status: TextStatus
  empty_pages: number[]
  page_count?: number | null
  duration_s?: number | null
  week_hint: number | null
  assigned_by: AssignedBy
  missing: boolean
  excluded?: boolean
}

export interface Source extends SourceSummary {
  course_id: number | null
  origin: SourceOrigin
  bytes: number
  recorded_on: string | null
  week: number | null
}

export interface SourcePatch {
  course_id?: number | null
  /** null 退回所在的 Canvas 模块；没有模块的归入「未归类」 */
  week?: number | null
  excluded?: boolean
}

export interface SourceUpload {
  file: File
  course_id: number
  kind: SourceKind
  week?: number | null
  /** 上传后直接关联到这份作业 */
  assignment_id?: number
}

/** 只有真有内容的编号周才会出现 */
export interface CourseWeek {
  week: number
  sources: SourceSummary[]
  /** 可用课件的字符数，不含扫描件；即预习的输入估算 */
  slide_chars?: number
  /** 可用字幕的字符数；复习与「老师上课讲什么」的输入估算 = slide_chars + transcript_chars */
  transcript_chars?: number
  preview: WeekDoc
  review: WeekDoc
  lecture: WeekDoc
}

/** 不属于某一周的材料，按 Canvas 原来的模块归拢 */
export interface CourseModuleGroup {
  key: string
  name: string
  kind: 'module' | 'assignment' | 'page' | 'unsorted'
  sources: SourceSummary[]
}

export interface CourseWeeksResponse {
  course: CourseRef
  weeks: CourseWeek[]
  /** 已按 Canvas 模块顺序排好，不含空组 */
  module_groups: CourseModuleGroup[]
}

/* ---------- 首页 ---------- */

export interface OverviewCourse {
  course: CourseRef
  /** 首页要展示的那一周：今天的教学周有内容时是它，否则是最新有内容的周；空课为 null */
  focus_week: number | null
  /** 有课件、字幕或文档的周数 */
  week_count: number
  max_week: number | null
  slide_count: number
  transcript_count: number
  preview: WeekDoc
  review: WeekDoc
  lecture: WeekDoc
}

export interface UnclaimedDirectory {
  directory: string
  count: number
}

export interface OverviewResponse {
  /** 各课都没有内容时为 null */
  week: number | null
  /** 仅当今天就在这一教学周时才有日期范围 */
  week_start: string | null
  week_end: string | null
  last_synced_at: string | null
  courses: OverviewCourse[]
  /** 未来 7 天内截止的，不论是否已提交 */
  assignments: AssignmentItem[]
  unclaimed: UnclaimedDirectory[]
  warnings: WarningItem[]
}

/* ---------- 字幕目录 ---------- */

export interface EchoScanResponse {
  added: number
  unclaimed: number
}

export interface EchoClaimRequest {
  directory: string
  course_id: number
}

/* ---------- 学习文档 ---------- */

export interface Bundle {
  delivery: 'clipboard' | 'file'
  chars: number
  copy_text: string
  attach_originals: string[]
}

export interface StudyDocCreate {
  course_id: number
  week: number
  kind: WeeklyKind
  mode: StudyDocMode
  source_ids?: number[] | null
}

export interface StudyDocQueued {
  id: number
  status: 'queued'
  job_id: number
}

export interface StudyDocAwaitingPaste {
  id: number
  status: 'awaiting_paste'
  bundle: Bundle
}

export type StudyDocCreated = StudyDocQueued | StudyDocAwaitingPaste
/** 没有独立题干的测验由后端就地写好，直接返回 ready（HTTP 200） */
export type GuideCreated = StudyDocCreated | StudyDocReady

/** 一次 1~30 项 */
export interface BatchStudyDocCreate {
  items: { week: number; kind: WeeklyKind }[]
  mode: StudyDocMode
}

interface BatchCreatedBase {
  week: number
  kind: WeeklyKind
  doc_id: number
  estimated_chars: number
}

/** 按 status 读取 job_id 或 bundle */
export type BatchStudyDocCreated =
  | (BatchCreatedBase & { status: 'queued'; job_id: number | null; bundle: null })
  | (BatchCreatedBase & { status: 'awaiting_paste'; job_id: null; bundle: Bundle | null })

export interface BatchStudyDocSkipped {
  week: number
  kind: WeeklyKind
  code: string
  message: string
}

export interface BatchStudyDocResponse {
  created: BatchStudyDocCreated[]
  skipped: BatchStudyDocSkipped[]
  total_estimated_chars: number
}

export interface StudyDocReady {
  id: number
  status: 'ready'
  docx_path: string
  warnings: WarningItem[]
}

/** 作业解析与备考路标有 assignment_id 而 week 为 null；周文档相反。 */
export interface StudyDoc {
  id: number
  course_id: number
  week: number | null
  assignment_id: number | null
  kind: StudyDocKind
  mode: StudyDocMode
  status: StudyDocStatus
  markdown: string | null
  raw_markdown: string | null
  docx_path: string | null
  warnings: WarningItem[]
  bundle: Bundle | null
  job_id: number | null
  error_code: string | null
}

/* ---------- 全课录播汇总 ---------- */

export type RecordingRollupStatus = 'idle' | 'generating' | 'ready' | 'failed'

export interface RecordingRollupGenerate {
  /** 默认只处理变动周；true 重新提炼所有可读周 */
  force?: boolean
}

export interface RecordingRollupResponse {
  course_id: number
  status: RecordingRollupStatus
  /** 上次成功导出的 Word 包含的周次，含只留了说明的残缺周 */
  covered_weeks: number[]
  /** 当前字幕与已有提炼结果一致的周次 */
  ready_weeks: number[]
  /** 有录音但暂无完整可读字幕的周次 */
  incomplete_weeks: number[]
  /** 新增或变更、等待提炼的周次 */
  pending_weeks: number[]
  /** 有待提炼的周、周次增删，或提炼结果还没有写进 Word */
  stale: boolean
  transcript_week_count: number
  markdown: string | null
  docx_path: string | null
  warnings: WarningItem[]
  updated_at: string | null
  /** 排队或生成中的任务；任务的 ref_id 为空，只能按它匹配 */
  job_id: number | null
  error_message: string | null
}

/* ---------- 作业 ---------- */

export interface Assignment {
  id: number
  canvas_id: number
  course_id: number
  title: string
  due_at: string | null
  points: number | null
  html_url: string
  submission_state: string
  done_override: boolean | null
}

export interface AssignmentGroup {
  name: string
  weight: number | null
  /** 同组共有几项作业 */
  count: number
}

export type AssessmentKind = 'assignment' | 'quiz' | 'exam'

export interface ScopeSlideRef {
  source_id: number
  week: number | null
  title: string
}

/** 小测与考试的备考指路，全部由课程现有资料推断 */
export interface AssignmentScopeGuide {
  /** 建议复习的周次，并非官方考试范围 */
  weeks: number[]
  weight_summary: string | null
  recommended_slides: ScopeSlideRef[]
  has_rollup: boolean
  /** 范围内已经写好「课后复习」的周次 */
  review_weeks: number[]
  /** 范围内已经写好「老师上课讲什么」的周次 */
  lecture_weeks: number[]
  note: string
}

export interface AssignmentItem extends Assignment {
  assessment_kind?: AssessmentKind
  /** 普通作业为 null */
  scope_guide?: AssignmentScopeGuide | null
  rubric?: Record<string, unknown>[]
  /** 已关联的附件 */
  sources?: Source[]
  group: AssignmentGroup | null
  group_name: string
  /** 整个分组的占比，不是单项的 */
  group_weight: number | null
  submission_types: string[]
  omit_from_final_grade: boolean
  /** 线下或免线上提交 */
  offline: boolean
  guide: WeekDoc
  /** 依次按模块、标题、同周附件确定；仅与课程已有周次匹配时展示在周内 */
  week?: number | null
  /** Canvas 作业所在模块 */
  module_name?: string | null
}

export interface AssignmentDetail extends AssignmentItem {
  /** 来自 Canvas 的 HTML，只能转成纯文本后展示 */
  description: string
  rubric: Record<string, unknown>[]
  allowed_extensions: string[]
  sources: Source[]
  suggestions: Source[]
}

export interface AssignmentPatch {
  /** null 恢复跟随 Canvas 的提交状态 */
  done_override: boolean | null
}

/* ---------- 任务与事件 ---------- */

export interface JobEvent {
  id: number
  kind: JobKind
  ref_id: number | null
  status: JobStatus
  stage: SyncStage | GenerateStage | null
  done: number | null
  /** 总量未知时为 null */
  total: number | null
}

export interface SyncRequest {
  course_ids?: number[] | null
  discover_only?: boolean
}

export interface SyncResult {
  discovered_only?: boolean
  courses_found?: number
  courses: number
  downloaded: number
  partial: boolean
  skipped_count: number
  skipped_items: { course_id: number; title: string; reason: string }[]
}

export interface Job extends JobEvent {
  result: (Record<string, unknown> & Partial<SyncResult>) | null
  error_code: string | null
  error_message: string | null
  created_at: string
  finished_at: string | null
}

export interface JobAccepted {
  job_id: number
}

export interface BatchCancelResponse {
  cancelled: number[]
  unchanged: number[]
}

export type ChangedScope = 'sources' | 'study_docs' | 'assignments' | 'courses' | 'recording_rollup'

export interface ChangedEvent {
  scope: ChangedScope
  course_id: number | null
}

export interface OpenRequest {
  type: 'source' | 'study_doc' | 'course_folder'
  id: number
}
