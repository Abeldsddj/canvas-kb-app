import { useEffect, useMemo, useState, type CSSProperties } from 'react'
import { api } from '../api/client'
import type { WarningItem, WeeklyKind } from '../api/types'
import { useOpen } from '../lib/actions'
import { useCourse } from '../lib/course'
import { useResource } from '../lib/live'
import { KIND_NAME } from '../lib/study'
import Markdown, { bodyOf, headings, type Heading } from './Markdown'
import { Button, LiveLine, Loading, LoadError } from './ui'

/** 一份写好的文档：安静居中的白纸，右上角只有「打开 Word」。 */
export function DocSheet({ id, kind, title, note, onRewrite }: {
  id: number
  kind: WeeklyKind
  title: string
  note: 'rewriting' | 'failed' | 'stale' | null
  onRewrite: () => void
}) {
  const { course } = useCourse()
  const doc = useResource(`doc:${id}`, (signal) => api.getStudyDoc(id, signal), { scopes: ['study_docs'], courseId: course.id })
  const open = useOpen()
  const text = doc.data?.markdown ?? ''
  const toc = useMemo(() => (kind === 'review' ? headings(bodyOf(text)) : []), [kind, text])

  if (doc.error && !doc.data) return <LoadError message={doc.error} onRetry={doc.reload} />
  if (!doc.data) return <Loading />
  return (
    <div className="read">
      <article className="sheet">
        <header>
          <h1>{title}</h1>
          <Button look="tint" onClick={() => void open({ type: 'study_doc', id }, '正在打开 Word')}>打开 Word</Button>
        </header>
        {note === 'rewriting' && <LiveLine>正在重写，好了会自动换上</LiveLine>}
        {note === 'failed' && <p className="live">上次重写没有成功，这是原来的一份。<button type="button" className="link" onClick={onRewrite}>再试一次</button></p>}
        {note === 'stale' && <p className="live">材料有更新。<button type="button" className="link" onClick={onRewrite}>重新整理</button></p>}
        {text ? <Markdown text={text} /> : <p className="sub">网页上没有这份文档的正文，可以直接打开 Word 看。</p>}
        <Checks items={doc.data.warnings} />
      </article>
      {toc.length > 1 && <Contents key={id} items={toc} name={KIND_NAME[kind]} />}
    </div>
  )
}

/** 核对时发现的问题收在最后，需要时再展开。 */
export function Checks({ items }: { items: WarningItem[] }) {
  if (items.length === 0) return null
  return (
    <details className="checks">
      <summary>整理时有 {items.length} 处需要留意</summary>
      <ul>{items.map(({ code, message }) => <li key={`${code}-${message}`}>{message}</li>)}</ul>
    </details>
  )
}

/** 桌面右侧的目录：一枚轻玻璃，读到哪一节，选中块就滑到哪一行。 */
function Contents({ items, name }: { items: Heading[]; name: string }) {
  const [at, setAt] = useState(items[0]!.id)
  useEffect(() => {
    const follow = () => {
      // 标题越过页面上方三成的位置，就算读到了这一节。
      const line = window.innerHeight * 0.3
      const passed = items.filter(({ id }) => (document.getElementById(id)?.getBoundingClientRect().top ?? Infinity) <= line)
      const ended = window.scrollY > 0 && window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2
      setAt((ended ? items.at(-1) : passed.at(-1) ?? items[0])!.id)
    }
    follow()
    window.addEventListener('scroll', follow, { passive: true })
    return () => window.removeEventListener('scroll', follow)
  }, [items])
  return (
    <nav className="toc" aria-label={`${name}目录`}>
      <div className="glass" style={{ '--i': items.findIndex(({ id }) => id === at) } as CSSProperties}>
        {items.map(({ id, text }) => (
          <a key={id} href={`#${id}`} title={text} className={id === at ? 'on' : ''} aria-current={id === at ? 'location' : undefined} onClick={(event) => {
            event.preventDefault()
            const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
            document.getElementById(id)?.scrollIntoView({ behavior: calm ? 'auto' : 'smooth' })
          }}>
            {text}
          </a>
        ))}
      </div>
    </nav>
  )
}
