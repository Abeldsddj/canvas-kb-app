import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { errorMessage } from '../api/http'
import type { JobEvent } from '../api/types'
import { useToast } from '../components/ui'
import { useApp } from './app'
import { isActive, useLive } from './live'
import { stageText } from './stages'
import { session } from './storage'

export interface SyncControls {
  job: JobEvent | undefined
  busy: boolean
  /** 上次同步没有完成的原因 */
  failure: string | null
  /** 识别课程走到哪一步；跨页面记住，空结果、失败或取消后不自动重试 */
  discovery: 'idle' | 'testing' | 'invalid' | 'restoring' | 'requested'
  setDiscovery: (state: SyncControls['discovery']) => void
  /** selected：先启用这些课程，再只同步它们 */
  start: (selected?: number[]) => Promise<void>
  /** 顶栏按钮：没连接时去设置，正在同步时说明进度并可取消，其余直接开始 */
  press: () => void
}

const SyncContext = createContext<SyncControls | null>(null)

/** 课程还没出现时，说清楚现在走到哪一步。 */
export function discoveryMessage({ discovery, busy, failure }: Pick<SyncControls, 'discovery' | 'busy' | 'failure'>): string {
  if (discovery === 'testing') return '正在测试 Canvas 连接…'
  if (discovery === 'invalid') return 'Canvas 连接未通过测试，请在设置里检查学校网址和令牌。'
  if (busy || discovery === 'idle' || discovery === 'restoring') return '正在从 Canvas 识别你的课程…'
  if (failure) return '暂时无法获取 Canvas 课程。请检查连接后重试同步。'
  return 'Canvas 课程列表暂时为空。可点击右上角“同步”重新识别，或手动新建课程。'
}

export function SyncProvider({ children }: { children: ReactNode }) {
  const { jobs, track } = useLive()
  const { settings, courses, overview } = useApp()
  const navigate = useNavigate()
  const toast = useToast()
  const [starting, setStarting] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [jobId, setJobId] = useState<number | null>(null)
  const [discovery, setDiscovery] = useState<SyncControls['discovery']>('idle')

  const refresh = () => {
    courses.reload()
    overview.reload()
  }

  const job = [...jobs.values()].find((item) => item.kind === 'sync' && isActive(item))
  const watched = jobId === null ? undefined : jobs.get(jobId)

  // 刷新页面后接回仍在进行的同步。
  useEffect(() => {
    const saved = session.get('sync-job')
    if (!saved) return
    setDiscovery('restoring')
    setJobId(Number(saved))
    track(Number(saved)).then(
      () => setDiscovery((state) => state === 'restoring' ? 'requested' : state),
      () => {
        session.remove('sync-job')
        setJobId((id) => id === Number(saved) ? null : id)
        setDiscovery((state) => state === 'restoring' ? 'idle' : state)
      },
    )
  }, [track])

  useEffect(() => {
    if (!job) return
    setDiscovery('requested')
    setFailure(null)
    setJobId(job.id)
    session.set('sync-job', String(job.id))
  }, [job])

  const status = watched?.status
  useEffect(() => {
    if (jobId === null || !status || status === 'queued' || status === 'running') return
    session.remove('sync-job')
    setJobId(null)
    if (status === 'succeeded') {
      api.getJob(jobId).then(
        ({ result }) => {
          if (result?.discovered_only && result.courses_found) return toast(`找到 ${result.courses_found} 门课，请勾选这学期的`)
          const skipped = result?.skipped_count ?? 0
          const reason = result?.skipped_items?.[0]?.reason
          toast(skipped ? `同步好了，有 ${skipped} 项没取到${reason ? `：${reason}` : ''}` : '同步好了')
        },
        () => toast('同步好了'),
      )
    }
    if (status === 'failed') {
      const fail = (text: string) => {
        setFailure(text)
        toast(text, { bad: true })
      }
      api.getJob(jobId).then(
        (ended) => fail(ended.error_message ?? '同步没有完成，请重试'),
        () => fail('同步没有完成，请重试'),
      )
    }
  }, [jobId, status, toast])

  const start = async (selected?: number[]) => {
    setDiscovery('requested')
    setStarting(true)
    setFailure(null)
    try {
      if (selected) {
        const changes = await Promise.allSettled(selected.map((id) => api.patchCourse(id, { active: true })))
        refresh()
        const failed = changes.find((change) => change.status === 'rejected')
        if (failed) throw failed.reason
      }
      const { job_id } = await api.startSync({ course_ids: selected })
      setJobId(job_id)
      session.set('sync-job', String(job_id))
      await track(job_id)
      if (!selected) refresh()
    } catch (error) {
      setFailure(errorMessage(error))
      toast(errorMessage(error), { bad: true })
    } finally {
      setStarting(false)
    }
  }

  const press = () => {
    if (job) {
      toast(stageText(job), {
        action: {
          label: '取消同步',
          run: () => void api.cancelJob(job.id).then(() => track(job.id)).catch((error: unknown) => toast(errorMessage(error), { bad: true })),
        },
      })
    } else if (settings.data && !settings.data.canvas_token.configured) {
      navigate('/settings#canvas')
      toast('先连上 Canvas，才能同步')
    } else if (!starting) void start()
  }

  return (
    <SyncContext value={{ job, busy: starting || job !== undefined, failure, discovery, setDiscovery, start, press }}>
      {children}
    </SyncContext>
  )
}

export function useSync(): SyncControls {
  const value = useContext(SyncContext)
  if (!value) throw new Error('SyncProvider 缺失')
  return value
}

/** 刚连上 Canvas、一门课都还没有时，自动识别一次。 */
export function useDiscovery(): void {
  const { settings, courses } = useApp()
  const sync = useSync()
  const requested = useRef(false)
  const connected = settings.data?.canvas_token.configured && settings.data.canvas_base_url
  const due = Boolean(connected && courses.data?.length === 0 && !courses.error && sync.discovery === 'idle' && !sync.busy)
  useEffect(() => {
    if (!due || requested.current) return
    requested.current = true
    void sync.start()
  }, [due, sync])
}
