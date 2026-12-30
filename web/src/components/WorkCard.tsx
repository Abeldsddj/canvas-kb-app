import { ExternalLink, FilePlus, GraduationCap, PencilLine, RotateCw } from 'lucide-react'
import type { AssignmentItem } from '../api/types'
import { safeHref } from '../lib/browser'
import { readyId } from '../lib/study'
import { dueOf, guideName, isPast, kindOf } from '../lib/work'
import { Icon, MoreMenu } from './ui'

export interface WorkCardProps {
  item: AssignmentItem
  /** 占总评 25% */
  share: string | null
  zone: string | null | undefined
  now: number
  busy: boolean
  lit: boolean
  onOpen: () => void
  onRemake: () => void
  onAttach: () => void
}

/** 分组列表里的一行，只有名称、截止时间、占比。整行就是「打开本地 Word」，行尾是去 Canvas 和「⋯」。 */
export function WorkCard({ item, share, zone, now, busy, lit, onOpen, onRemake, onAttach }: WorkCardProps) {
  const due = dueOf(item.due_at, zone, now)
  const canvas = safeHref(item.html_url)
  const { state } = item.guide
  const ready_doc_id = readyId(item.guide)
  const working = busy || state === 'generating'
  const kind = kindOf(item)
  const status = working
    ? ready_doc_id === null ? '正在整理…' : '正在重写，好了会自动换上'
    : state === 'failed' && ready_doc_id === null ? '没有整理成功，点一下再试' : null
  return (
    <li id={`work-${item.id}`} tabIndex={-1} className={`tcard ${kind} ${lit ? 'lit' : ''} ${isPast(item, now) ? 'past' : ''}`}>
      {kind !== 'quiz' && <i className="kind" aria-hidden><Icon of={kind === 'exam' ? GraduationCap : PencilLine} /></i>}
      <div className="tb">
        {share && <span>{share}</span>}
        <div className="corner">
          {canvas && (
            <a className="icon-btn" href={canvas} target="_blank" rel="noreferrer" title="在 Canvas 打开" aria-label={`在 Canvas 打开 ${item.title}`} onClick={(event) => event.stopPropagation()}>
              <Icon of={ExternalLink} small />
            </a>
          )}
          <MoreMenu label={`${item.title} 的更多操作`} groups={[[
            ...(ready_doc_id !== null && !working ? [{ label: `重新生成${guideName(item)}`, icon: RotateCw, run: onRemake }] : []),
            { label: '添加说明文件', icon: FilePlus, run: onAttach },
          ]]} />
        </div>
      </div>
      <div className="tx">
        <h3><button type="button" className="hit" title={ready_doc_id === null ? undefined : '打开 Word'} aria-busy={working || undefined} onClick={onOpen}>{item.title}</button></h3>
        <p className="due-line" title={due?.local ? `本机时间 ${due.local}` : undefined}>
          {!due ? '没有截止时间' : due.past ? `已截止　${due.date}` : <><span className={due.hot ? 'hot' : ''}>{due.date}</span><span className={`left ${due.hot ? 'hot' : ''}`}>{due.left}</span></>}
        </p>
        {status && <p className={`live ${working ? '' : 'still'}`} role="status">{working && <i className="breath" />}{status}</p>}
      </div>
    </li>
  )
}
