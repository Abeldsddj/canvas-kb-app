import { requestJson } from './http'
import type * as T from './types'

const get = <R>(path: string, signal?: AbortSignal) =>
  requestJson<R>({ method: 'GET', path, signal })
const post = <R>(path: string, body?: unknown) => requestJson<R>({ method: 'POST', path, body })
const patch = <R>(path: string, body: unknown) => requestJson<R>({ method: 'PATCH', path, body })

/** 界面用到的 docs/openapi.json 操作；GET /api/events 见 events.ts。 */
export const api = {
  health: (signal?: AbortSignal) => get<T.HealthResponse>('/api/health', signal),
  shutdown: () => post<T.OkResponse>('/api/shutdown'),

  getSettings: (signal?: AbortSignal) => get<T.SettingsResponse>('/api/settings', signal),
  patchSettings: (body: T.SettingsPatch) => patch<T.SettingsResponse>('/api/settings', body),
  testConnection: (target: T.ConnectionTarget) =>
    post<T.TestConnectionResponse>('/api/settings/test', { target }),

  getOverview: (signal?: AbortSignal) => get<T.OverviewResponse>('/api/overview', signal),

  listCourses: (signal?: AbortSignal) => get<T.Course[]>('/api/courses', signal),
  createCourse: (body: T.CourseCreate) => post<T.Course>('/api/courses', body),
  patchCourse: (id: number, body: { active: boolean }) =>
    patch<T.Course>(`/api/courses/${id}`, body),
  getCourseWeeks: (id: number, signal?: AbortSignal) =>
    get<T.CourseWeeksResponse>(`/api/courses/${id}/weeks`, signal),

  uploadSource: ({ file, course_id, kind, week, assignment_id }: T.SourceUpload) => {
    const form = new FormData()
    form.set('file', file)
    form.set('course_id', String(course_id))
    form.set('kind', kind)
    if (week != null) form.set('week', String(week))
    if (assignment_id !== undefined) form.set('assignment_id', String(assignment_id))
    return requestJson<T.Source>({ method: 'POST', path: '/api/sources', form })
  },
  patchSource: (id: number, body: T.SourcePatch) => patch<T.Source>(`/api/sources/${id}`, body),

  scanEcho: () => post<T.EchoScanResponse>('/api/echo/scan'),
  claimEcho: (body: T.EchoClaimRequest) => post<T.OkResponse>('/api/echo/claims', body),

  createStudyDoc: (body: T.StudyDocCreate) => post<T.StudyDocCreated>('/api/study-docs', body),
  createStudyDocs: (courseId: number, body: T.BatchStudyDocCreate) =>
    post<T.BatchStudyDocResponse>(`/api/courses/${courseId}/study-docs/batch`, body),
  getStudyDoc: (id: number, signal?: AbortSignal) =>
    get<T.StudyDoc>(`/api/study-docs/${id}`, signal),

  getRecordingRollup: (courseId: number, signal?: AbortSignal) =>
    get<T.RecordingRollupResponse>(`/api/courses/${courseId}/recording-rollup`, signal),
  generateRecordingRollup: (courseId: number, body: T.RecordingRollupGenerate = {}) =>
    post<T.JobAccepted>(`/api/courses/${courseId}/recording-rollup/generate`, body),
  openRecordingRollup: (courseId: number) =>
    post<T.OkResponse>(`/api/courses/${courseId}/recording-rollup/open`),

  listAssignments: (courseId?: number, signal?: AbortSignal) =>
    get<T.AssignmentItem[]>(
      courseId === undefined ? '/api/assignments' : `/api/assignments?course_id=${courseId}`,
      signal,
    ),
  /** 无题干的测验返回 200 与写好的 Word，其余返回 202 与任务号；按 status 区分。 */
  createGuide: (id: number, mode: T.StudyDocMode) =>
    post<T.GuideCreated>(`/api/assignments/${id}/guide`, { mode }),

  startSync: (body: T.SyncRequest = {}) => post<T.JobAccepted>('/api/sync', body),
  getJob: (id: number, signal?: AbortSignal) => get<T.Job>(`/api/jobs/${id}`, signal),
  cancelJob: (id: number) => post<T.Job>(`/api/jobs/${id}/cancel`),

  open: (body: T.OpenRequest) => post<T.OkResponse>('/api/open', body),
}
