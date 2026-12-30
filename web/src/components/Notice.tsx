import { X } from 'lucide-react'
import { useState } from 'react'
import type { OverviewResponse, SettingsResponse } from '../api/types'
import { useApp } from '../lib/app'
import { daysUntil } from '../lib/format'
import { session } from '../lib/storage'
import { useSync } from '../lib/sync'
import { Go, Icon, IconButton } from './ui'

export interface Reminder {
  key: string
  text: string
  link?: { to: string; label: string }
}

/** 首页只提醒最要紧的一件事：会让同步停下来的在前，其余往后排。 */
export function reminders(data: Pick<OverviewResponse, 'warnings' | 'unclaimed' | 'courses'>, settings: SettingsResponse | null, failure: string | null): Reminder[] {
  const list: Reminder[] = []
  const canvas = { to: '/settings#canvas', label: '去更新' }
  const expires = settings?.canvas_token.configured ? settings.canvas_token.expires_on : null
  const days = expires ? daysUntil(expires) : null
  const token = data.warnings.find(({ code }) => code.includes('token') || code.includes('canvas'))
  if (days !== null && days <= 14) {
    const text = days < 0 ? 'Canvas 令牌已过期，更新后才能继续同步' : days === 0 ? 'Canvas 令牌今天到期' : `Canvas 令牌还有 ${days} 天到期`
    list.push({ key: `token-${days < 0 ? 'over' : days}`, text, link: canvas })
  } else if (token) list.push({ key: token.code, text: token.message, link: canvas })
  if (failure) list.push({ key: `sync-${failure}`, text: failure })

  const loose = data.unclaimed.reduce((sum, { count }) => sum + count, 0)
  if (loose > 0) list.push({ key: `echo-${loose}`, text: `有 ${loose} 份录音字幕不知道属于哪门课`, link: { to: '/settings#files', label: '去认领' } })

  for (const { code, message } of data.warnings) {
    if (code.includes('token') || code.includes('canvas')) continue
    if (code === 'auto_generate_summary') {
      const course = data.courses.find((item) => message.startsWith(`${item.course.code} `))?.course
      const left = message.match(/另有\s*(\d+)\s*个历史周/)?.[1]
      list.push({
        key: message,
        text: course && left ? `${course.code} 先整理了最新一周，前面还有 ${left} 周可以补齐` : message,
        link: course && { to: `/courses/${course.id}`, label: '去看看' },
      })
    } else {
      const files = code.includes('echo') || code.includes('output')
      list.push({ key: `${code}-${message}`, text: message, link: files ? { to: '/settings#files', label: '去设置' } : undefined })
    }
  }
  return list
}

export function NoticeStrip() {
  const { overview, settings } = useApp()
  const { failure } = useSync()
  const [hidden, setHidden] = useState<string[]>(() => JSON.parse(session.get('hidden') ?? '[]') as string[])
  if (!overview.data) return null
  const all = reminders(overview.data, settings.data, failure)
  const first = all.find(({ key }) => !hidden.includes(key))
  if (!first) return null
  return (
    <p className="strip" role="status">
      <span>{first.text}</span>
      {first.link && <Go className="link" to={first.link.to}>{first.link.label}</Go>}
      <IconButton label="先不提醒" onClick={() => {
        // 关掉就安静下来，不再一条接一条；之后有新的事才会再出现
        const next = [...new Set([...hidden, ...all.map(({ key }) => key)])]
        session.set('hidden', JSON.stringify(next))
        setHidden(next)
      }}>
        <Icon of={X} small />
      </IconButton>
    </p>
  )
}
