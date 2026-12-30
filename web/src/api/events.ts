import { MOCK } from './mode'
import type { ChangedEvent, JobEvent } from './types'

export interface EventHandlers {
  onJob: (event: JobEvent) => void
  onChanged: (event: ChangedEvent) => void
  /** reconnected 为真时说明中途断过，事件不回放，调用方应重新拉取。 */
  onOpen: (reconnected: boolean) => void
  onDown: () => void
}

/** 后端按固定间隔发 ping；太久没有任何事件就当连接已死（例如电脑睡眠后）。 */
const SILENCE_MS = 90_000

/** 全局唯一的事件流。浏览器放弃重连时（非 200 响应）由这里退避重连。 */
export function connectEvents(handlers: EventHandlers): () => void {
  if (MOCK) {
    let stop = () => {}
    let closed = false
    void import('../mocks/server').then(({ subscribeMock }) => {
      if (closed) return
      stop = subscribeMock(handlers)
      handlers.onOpen(false)
    })
    return () => {
      closed = true
      stop()
    }
  }

  let source: EventSource | null = null
  let retry: number | undefined
  let watchdog: number | undefined
  let attempts = 0
  let dropped = false

  const parse = <T>(event: Event): T | null => {
    try {
      return JSON.parse((event as MessageEvent<string>).data) as T
    } catch {
      return null
    }
  }
  const alive = () => {
    window.clearTimeout(watchdog)
    watchdog = window.setTimeout(down, SILENCE_MS)
  }
  const down = () => {
    source?.close()
    window.clearTimeout(watchdog)
    window.clearTimeout(retry)
    dropped = true
    handlers.onDown()
    retry = window.setTimeout(open, Math.min(30_000, 1000 * 2 ** attempts++))
  }
  const open = () => {
    source = new EventSource('/api/events')
    source.onopen = () => {
      attempts = 0
      alive()
      handlers.onOpen(dropped)
      dropped = false
    }
    source.onerror = down
    source.addEventListener('ping', alive)
    source.addEventListener('job', (event) => {
      alive()
      const data = parse<JobEvent>(event)
      if (data) handlers.onJob(data)
    })
    source.addEventListener('changed', (event) => {
      alive()
      const data = parse<ChangedEvent>(event)
      if (data) handlers.onChanged(data)
    })
  }

  open()
  return () => {
    window.clearTimeout(retry)
    window.clearTimeout(watchdog)
    source?.close()
  }
}
