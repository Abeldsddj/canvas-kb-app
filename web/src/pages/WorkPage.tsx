import { ChevronDown } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'
import type { AssignmentItem } from '../api/types'
import { Calm, Icon, LiveLine, Loading, LoadError } from '../components/ui'
import { useUploads } from '../components/uploads'
import { WorkCard } from '../components/WorkCard'
import { useGuide } from '../lib/actions'
import { useApp } from '../lib/app'
import { useCourse, useTop } from '../lib/course'
import { useResource } from '../lib/live'
import { shareText, useNow, workLayers } from '../lib/work'

/** 系统设置式的分组列表：大作业与考试在前，眼下的小测在后，其余收进底部折叠行。 */
export function WorkPage() {
  const { course } = useCourse()
  const { courses } = useApp()
  const wanted = Number(useParams().itemId) || null
  const work = useResource(`work:${course.id}`, (signal) => api.listAssignments(course.id, signal), { scopes: ['assignments', 'study_docs', 'sources'], courseId: course.id })
  const { activate, make, busy, resolve } = useGuide(work.reload, work.data)
  const uploads = useUploads(course.id, work.reload)
  const zone = courses.data?.find(({ id }) => id === course.id)?.time_zone
  const now = useNow()
  useTop(`${course.code} 作业与测验`)

  // 从首页点过来的那一项：展开它所在的折叠行，滚到眼前，亮一下。
  const loaded = work.data !== null
  const shown = useRef<number | null>(null)
  useEffect(() => {
    if (!loaded || wanted === null || shown.current === wanted) return
    shown.current = wanted
    const card = document.getElementById(`work-${wanted}`)
    card?.scrollIntoView({ block: 'center' })
    card?.focus({ preventScroll: true })
  }, [loaded, wanted])

  if (work.error && !work.data) return <LoadError message={work.error} onRetry={work.reload} />
  if (!work.data) return <Loading />
  const all = work.data.map(resolve)
  if (all.length === 0) return <Calm title="还没有作业和测验" text="老师布置后，会自动出现在这里。" />

  const layers = workLayers(all, now)
  const cards = (items: AssignmentItem[], folded = false) => (
    <ul className={`tcards ${folded ? '' : 'group'}`.trim()}>
      {items.map((item) => (
        <WorkCard key={item.id} item={item} share={shareText(item, all)} zone={zone} now={now} busy={busy.has(item.id)} lit={item.id === wanted}
          onOpen={() => void activate(item)} onRemake={() => void make(item)} onAttach={() => uploads.pick({ assignmentId: item.id }, 'task')} />
      ))}
    </ul>
  )
  const fold = (title: string, items: AssignmentItem[]) =>
    items.length > 0 && <Fold title={title} open={items.some(({ id }) => id === wanted)}>{cards(items, true)}</Fold>

  return (
    <main className="wrap tasks">
      {uploads.busy > 0 && <LiveLine>正在放入说明文件</LiveLine>}
      {layers.main.length > 0 && <section aria-labelledby="big"><h2 id="big">大作业与考试</h2>{cards(layers.main)}</section>}
      {layers.quizzes.length > 0 && <section aria-labelledby="quiz"><h2 id="quiz">随堂小测</h2>{cards(layers.quizzes)}</section>}
      <div className="folds group">
        {fold(`之后的小测（共 ${layers.laterQuizzes.length} 次）`, layers.laterQuizzes)}
        {fold(`往期小测（共 ${layers.pastQuizzes.length} 次）`, layers.pastQuizzes)}
        {fold(`已截止（${layers.closed.length} 项）`, layers.closed)}
      </div>
      {uploads.picker}
    </main>
  )
}

function Fold({ title, open: initially, children }: { title: string; open: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(initially)
  return (
    <details className="fold" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{title}<Icon of={ChevronDown} small /></summary>
      {children}
    </details>
  )
}
