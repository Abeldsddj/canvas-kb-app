import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { ApiError, errorMessage } from '../api/http'
import type { AssignmentItem, OpenRequest, SourceSummary, WeeklyKind } from '../api/types'
import { useToast } from '../components/ui'
import { needsAi, useApp } from './app'
import { useLive } from './live'
import { displayName } from './materials'
import { BATCH_LIMIT, KIND_NAME, readyId } from './study'
import { guideName, isLocalQuiz } from './work'

/** 打开本地文件与触发生成：各页面共用同一套说法。 */

export function useOpen() {
  const toast = useToast()
  return useCallback(async (target: OpenRequest | { type: 'rollup'; id: number }, note?: string) => {
    try {
      await (target.type === 'rollup' ? api.openRecordingRollup(target.id) : api.open(target))
      if (note) toast(note)
      return true
    } catch (error) {
      toast(errorMessage(error), { bad: true })
      return false
    }
  }, [toast])
}

export function useOpenFile() {
  const open = useOpen()
  const toast = useToast()
  return (item: SourceSummary) => {
    if (item.missing) return toast('本地找不到这份文件了，可以同步一次再试', { bad: true })
    return open({ type: 'source', id: item.id }, `正在打开 ${displayName(item)}`)
  }
}

/** 出错时说原因；没配 AI 时给一条去设置的路。 */
function useFailure() {
  const toast = useToast()
  const navigate = useNavigate()
  return (error: unknown) => {
    if (error instanceof ApiError && error.code === 'llm_not_configured') {
      return toast('先填好 AI 的 API Key，才能自动整理', { action: { label: '去设置', run: () => void navigate('/settings#ai') } })
    }
    toast(errorMessage(error), { bad: true })
  }
}

/** 每周文档：一份或几份一起写。 */
export function useWrite(courseId: number, onChanged: () => void) {
  const { trackDoc } = useLive()
  const fail = useFailure()
  const [busy, setBusy] = useState(false)

  const write = async (items: { week: number; kind: WeeklyKind }[]) => {
    if (busy || items.length === 0) return
    setBusy(true)
    try {
      const [only] = items
      if (items.length === 1 && only) {
        const doc = await api.createStudyDoc({ course_id: courseId, ...only, mode: 'api' })
        if (doc.status === 'queued') trackDoc(doc.job_id, { id: doc.id })
      } else {
        const { created, skipped } = await api.createStudyDocs(courseId, { mode: 'api', items: items.slice(0, BATCH_LIMIT) })
        for (const { doc_id, job_id } of created) if (job_id !== null) trackDoc(job_id, { id: doc_id })
        const [first] = skipped
        if (created.length === 0 && first) {
          return fail(new ApiError(422, first.code, first.message))
        }
      }
      onChanged()
    } catch (error) {
      fail(error)
    } finally {
      setBusy(false)
    }
  }
  return { write, busy }
}

/** 作业卡片：点一下就打开本地 Word；还没有时当场写好，或在后台慢慢整理。 */
export function useGuide(onChanged: () => void, assignments: AssignmentItem[] | null | undefined) {
  const { trackDoc, jobs, posting: busy, markPosting, guides, cache } = useLive()
  const { settings } = useApp()
  const open = useOpen()
  const toast = useToast()
  const fail = useFailure()

  // 只有作业列表明确返回了这一版才交还给列表，避免迟到的旧列表触发重复生成。
  useEffect(() => {
    for (const item of assignments ?? []) {
      const request = guides.get(item.id)
      if (!request) continue
      const { docId, jobId } = request
      const status = jobId === null ? 'succeeded' : jobs.get(jobId)?.status
      const stopped = status === 'failed' || status === 'cancelled'
      if (readyId(item.guide) === docId || (stopped && item.guide.state !== 'generating')) {
        guides.delete(item.id)
        // 首页可能先确认成功，切回课程时不能再用生成前的作业缓存。
        const key = `work:${item.course_id}`
        if (cache.get(key) !== assignments) cache.delete(key)
      }
    }
  }, [assignments, guides, busy, jobs, cache])

  const resolve = (item: AssignmentItem): AssignmentItem => {
    const request = guides.get(item.id)
    if (!request || readyId(item.guide) === request.docId) return item
    const { docId, jobId, previousId } = request
    const status = jobId === null ? 'succeeded' : jobs.get(jobId)?.status
    const guide = { ...item.guide, doc_id: docId, ready_doc_id: previousId }
    if (status === 'succeeded') return { ...item, guide: { ...guide, state: 'ready', ready_doc_id: docId } }
    if (status === 'failed' || status === 'cancelled') {
      if (item.guide.state !== 'generating' || item.guide.doc_id !== docId) return item
      return { ...item, guide: { ...guide, state: status === 'failed' ? 'failed' : 'available' } }
    }
    return { ...item, guide: { ...guide, state: 'generating' } }
  }

  const make = async (item: AssignmentItem) => {
    if (resolve(item).guide.state === 'generating') return
    if (item.guide.state === 'blocked') return toast('老师还没放出作业说明，等有了再点开就能看')
    if (!isLocalQuiz(item) && needsAi(settings.data)) return fail(new ApiError(422, 'llm_not_configured', ''))
    if (!markPosting(item.id, true)) return
    try {
      const doc = await api.createGuide(item.id, 'api')
      if (doc.status === 'ready') {
        guides.set(item.id, { docId: doc.id, jobId: null, previousId: readyId(item.guide) })
        await open({ type: 'study_doc', id: doc.id }, '正在打开 Word')
      } else if (doc.status === 'queued') {
        guides.set(item.id, { docId: doc.id, jobId: doc.job_id, previousId: readyId(item.guide) })
        trackDoc(doc.job_id, { id: doc.id, title: item.title })
      }
      onChanged()
    } catch (error) {
      if (error instanceof ApiError && error.code === 'already_generating') onChanged()
      else fail(error)
    } finally {
      markPosting(item.id, false)
    }
  }

  const activate = async (item: AssignmentItem) => {
    const { guide } = resolve(item)
    const ready = readyId(guide)
    if (ready !== null) {
      await open({ type: 'study_doc', id: ready }, '正在打开 Word')
      return
    }
    if (guide.state === 'generating') return toast(`正在整理${guideName(item)}，好了点一下就能打开`)
    await make(item)
  }

  return { activate, make, busy, resolve }
}

/** 点过生成后去了别处：写好时轻轻说一声，并能直接打开。 */
export function useFinishedDocs(): void {
  const { jobs, requested } = useLive()
  const toast = useToast()
  const open = useOpen()
  const { courses } = useApp()
  const codes = useRef(courses.data)
  codes.current = courses.data

  useEffect(() => {
    for (const [jobId, { id, title }] of requested) {
      const job = jobs.get(jobId)
      if (!job || job.status === 'queued' || job.status === 'running') continue
      requested.delete(jobId)
      if (job.status === 'cancelled') continue
      const ok = job.status === 'succeeded'
      // 作业名称随请求保留，通知不必再等一次作业列表。
      const name = title ?? api.getStudyDoc(id).then((doc) => {
        const code = codes.current?.find((course) => course.id === doc.course_id)?.code ?? ''
        return `${code} 第 ${doc.week} 周${KIND_NAME[doc.kind]}`
      })
      Promise.all([name, ok ? null : api.getJob(job.id).catch(() => null)]).then(
        ([label, ended]) => {
          if (ok) toast(`${label} 整理好了`, { action: { label: '打开 Word', run: () => void open({ type: 'study_doc', id }) } })
          else toast(`${label} 没有整理成功${ended?.error_message ? `：${ended.error_message}` : ''}`, { bad: true })
        },
        () => {},
      )
    }
  }, [jobs, requested, toast, open])
}

/** 学生常在另一个标签页抓完字幕再切回来，此时顺手扫描一次（至多每分钟一次）。 */
export function useScanOnReturn(): void {
  const last = useRef(Date.now())
  useEffect(() => {
    const scan = () => {
      if (document.visibilityState !== 'visible' || Date.now() - last.current < 60_000) return
      last.current = Date.now()
      api.scanEcho().catch(() => {}) // 后台扫描失败不打扰；设置页的手动扫描会显示原因
    }
    document.addEventListener('visibilitychange', scan)
    return () => document.removeEventListener('visibilitychange', scan)
  }, [])
}

/** 任务失败的原因只在任务里。没有关联任务时给一句通用的。 */
export function useJobError(jobId: number | null | undefined): string | null {
  const [text, setText] = useState<string | null>(null)
  useEffect(() => {
    setText(null)
    if (jobId == null) return
    let gone = false
    api.getJob(jobId).then((job) => !gone && setText(job.error_message), () => {})
    return () => {
      gone = true
    }
  }, [jobId])
  return text
}
