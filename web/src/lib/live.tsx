import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { api } from '../api/client'
import { connectEvents } from '../api/events'
import { errorMessage } from '../api/http'
import type { ChangedEvent, ChangedScope, JobEvent } from '../api/types'

type Signal = { type: 'changed'; event: ChangedEvent } | { type: 'refresh' }

type RequestedDoc = { id: number; title?: string }
type GuideRequest = { docId: number; jobId: number | null; previousId: number | null }

interface Live {
  jobs: ReadonlyMap<number, JobEvent>
  /** 断线已持续几秒，值得告诉用户 */
  offline: boolean
  track: (id: number) => Promise<void>
  trackDoc: (jobId: number, doc: RequestedDoc) => void
  /** 仅在本次应用会话中共享，切页时仍能核对自己的生成任务。 */
  requested: Map<number, RequestedDoc>
  posting: ReadonlySet<number>
  markPosting: (id: number, active: boolean) => boolean
  guides: Map<number, GuideRequest>
  subscribe: (listener: (signal: Signal) => void) => () => void
  /** 读过的数据先留着：切换周次和页面时立刻有内容，随后照常重新读取 */
  cache: Map<string, unknown>
}

const LiveContext = createContext<Live | null>(null)

export const isActive = (job: JobEvent | undefined): job is JobEvent =>
  job?.status === 'queued' || job?.status === 'running'

export function LiveProvider({ children }: { children: ReactNode }) {
  const [jobs, setJobs] = useState<ReadonlyMap<number, JobEvent>>(new Map())
  const [down, setDown] = useState(false)
  const [offline, setOffline] = useState(false)
  const listeners = useRef(new Set<(signal: Signal) => void>())
  const [cache] = useState(() => new Map<string, unknown>())
  const [requested] = useState(() => new Map<number, RequestedDoc>())
  const pending = useRef(new Set<number>())
  const [posting, setPosting] = useState<ReadonlySet<number>>(new Set())
  const [guides] = useState(() => new Map<number, GuideRequest>())
  const connection = useRef(0)

  // 同一轮点击立即互斥，跨页也能看到 POST 结束。
  const markPosting = useCallback((id: number, active: boolean) => {
    if (active && pending.current.has(id)) return false
    if (active) pending.current.add(id)
    else pending.current.delete(id)
    setPosting(new Set(pending.current))
    return true
  }, [])

  const publish = useCallback((signal: Signal) => {
    listeners.current.forEach((listener) => listener(signal))
  }, [])

  const put = useCallback((job: JobEvent) => {
    setJobs((current) => {
      const previous = current.get(job.id)
      // 迟到的 REST 响应不能把已结束的任务改回“进行中”。
      if (previous && !isActive(previous) && isActive(job)) return current
      return new Map(current).set(job.id, job)
    })
  }, [])

  const track = useCallback(
    async (id: number) => {
      const before = connection.current
      let job = await api.getJob(id)
      // 恢复请求可能跨过首连，onOpen 此时还看不到这个任务。
      if (before !== connection.current && isActive(job)) job = await api.getJob(id).catch(() => job)
      put(job)
      if (!isActive(job)) publish({ type: 'refresh' })
    },
    [publish, put],
  )

  const trackDoc = useCallback((jobId: number, doc: RequestedDoc) => {
    requested.set(jobId, doc)
    // SSE 可能先于 POST：保留已收到的终态并让通知逻辑重新核对。
    // 尚无事件时先记为排队，即使第一次 GET 失败也会继续低频核对。
    setJobs((current) => new Map(current).set(jobId, current.get(jobId) ?? {
      id: jobId, kind: 'generate', ref_id: doc.id, status: 'queued', stage: null, done: null, total: null,
    }))
    void track(jobId).catch(() => {})
  }, [requested, track])

  const latestJobs = useRef(jobs)
  latestJobs.current = jobs
  const checkActive = useCallback(() => {
    for (const job of latestJobs.current.values()) if (isActive(job)) track(job.id).catch(() => {})
  }, [track])

  useEffect(
    () =>
      connectEvents({
        onJob: (job) => {
          put(job)
          if (!isActive(job)) publish({ type: 'refresh' })
        },
        onChanged: (event) => publish({ type: 'changed', event }),
        onOpen: () => {
          connection.current++
          setDown(false)
          publish({ type: 'refresh' })
          // 首连前和断线期间结束的任务都不会补发事件。
          checkActive()
        },
        onDown: () => setDown(true),
      }),
    [publish, put, checkActive],
  )

  useEffect(() => {
    if (!down) {
      setOffline(false)
      return
    }
    const timer = window.setTimeout(() => setOffline(true), 4000)
    return () => window.clearTimeout(timer)
  }, [down])

  // 在线时也兜底核对遗漏的终态。没有活动任务就停止。
  const active = [...jobs.values()].some(isActive)
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(checkActive, down ? 4000 : 30_000)
    return () => window.clearInterval(timer)
  }, [down, active, checkActive])

  const subscribe = useCallback((listener: (signal: Signal) => void) => {
    listeners.current.add(listener)
    return () => void listeners.current.delete(listener)
  }, [])

  const value = useMemo(
    () => ({ jobs, offline, track, trackDoc, requested, posting, markPosting, guides, subscribe, cache }),
    [jobs, offline, track, trackDoc, requested, posting, markPosting, guides, subscribe, cache],
  )
  return <LiveContext value={value}>{children}</LiveContext>
}

export function useLive(): Live {
  const value = useContext(LiveContext)
  if (!value) throw new Error('LiveProvider 缺失')
  return value
}

export interface Resource<T> {
  data: T | null
  error: string | null
  loading: boolean
  reload: () => void
  set: (update: (current: T) => T) => void
}

/**
 * 读取一份 REST 数据，并在收到相关 changed 事件或重连后重新读取。
 * key 变化时换成那一份的数据，读过的先给看上次的；key 为 null 时不请求。
 */
export function useResource<T>(
  key: string | null,
  fetcher: (signal: AbortSignal) => Promise<T>,
  options: { scopes?: ChangedScope[]; courseId?: number } = {},
): Resource<T> {
  const { subscribe, cache } = useLive()
  const [state, setState] = useState<{ key: string | null; data: T | null; error: string | null }>({
    key: null,
    data: null,
    error: null,
  })
  const [version, setVersion] = useState(0)
  const inFlight = useRef<AbortController | null>(null)
  const latest = useRef({ fetcher, options })
  latest.current = { fetcher, options }

  const reload = useCallback(() => setVersion((value) => value + 1), [])

  useEffect(() => {
    if (key === null) return
    const controller = new AbortController()
    inFlight.current = controller
    latest.current.fetcher(controller.signal).then(
      (data) => {
        if (controller.signal.aborted) return
        cache.set(key, data)
        setState({ key, data, error: null })
      },
      (error: unknown) => {
        if (controller.signal.aborted) return
        // 刷新失败时保留已显示的内容。
        setState((current) => ({
          key,
          data: current.key === key ? current.data : ((cache.get(key) as T | undefined) ?? null),
          error: errorMessage(error),
        }))
      },
    )
    return () => controller.abort()
  }, [key, version, cache])

  useEffect(() => {
    let timer: number | undefined
    const stop = subscribe((signal) => {
      if (signal.type === 'changed') {
        const { scopes, courseId } = latest.current.options
        if (scopes && !scopes.includes(signal.event.scope)) return
        const target = signal.event.course_id
        if (courseId !== undefined && target !== null && target !== courseId) return
      }
      // 一次同步会连续发出多条事件，合并成一次读取。
      window.clearTimeout(timer)
      timer = window.setTimeout(reload, 120)
    })
    return () => {
      window.clearTimeout(timer)
      stop()
    }
  }, [subscribe, reload])

  const fresh = state.key === key
  const data = fresh ? state.data : key === null ? null : ((cache.get(key) as T | undefined) ?? null)

  const shown = useRef({ key, data })
  shown.current = { key, data }
  const set = useCallback((update: (current: T) => T) => {
    const now = shown.current
    if (now.key === null || now.data === null) return
    // PATCH 成功后，之前发出的 GET 不再有权更新界面或缓存。
    inFlight.current?.abort()
    const next = update(now.data)
    shown.current = { key: now.key, data: next }
    cache.set(now.key, next)
    setState({ key: now.key, data: next, error: null })
  }, [cache])

  return { data, error: fresh ? state.error : null, loading: key !== null && !fresh && data === null, reload, set }
}
