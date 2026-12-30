import { AudioLines, FolderOpen, SquareCheckBig } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { AssignmentItem, OverviewCourse } from '../api/types'
import { CoursePicker, CreateCourse } from '../components/Courses'
import { NoticeStrip } from '../components/Notice'
import { SetupGuide } from '../components/SetupGuide'
import { TopBar } from '../components/TopBar'
import { Calm, Go, Icon, Loading, LoadError } from '../components/ui'
import { useGuide } from '../lib/actions'
import { pendingCanvasCourses, useApp } from '../lib/app'
import { discoveryMessage, useDiscovery, useSync } from '../lib/sync'
import { byDue, dueOf, opensAtOnce, useNow } from '../lib/work'

export function HomePage() {
  const { overview, courses, settings, onboarded } = useApp()
  const now = useNow(overview.data?.assignments)
  useDiscovery()
  useEffect(() => {
    document.title = '我的课程 · Canvas-KB'
  }, [])

  if (settings.data && !onboarded) return <><TopBar /><SetupGuide settings={settings.data} /></>
  const data = overview.data
  const due = data?.assignments.filter(({ due_at }) => due_at && Date.parse(due_at) >= now).sort(byDue).slice(0, 4) ?? []
  const pending = pendingCanvasCourses(courses.data)
  // 读完才知道有没有快截止的；先不居中，免得主栏跳一下。
  const solo = (data || overview.error) && due.length === 0 ? 'solo' : ''
  return (
    <>
      <TopBar />
      {onboarded && data && data.courses.length > 0 && <div className={`wrap ${solo}`.trim()}><NoticeStrip /></div>}
      <main className={`wrap home ${solo}`.trim()}>
        <section aria-labelledby="mine">
          <h1 id="mine">我的课程</h1>
          {overview.error && !data && <LoadError message={overview.error} onRetry={overview.reload} />}
          {overview.loading && <Loading />}
          {pending.length > 0 && <PickCourses />}
          {data && data.courses.length === 0 && pending.length === 0 && <NoCourses />}
          {data && data.courses.length > 0 && (
            <ul className="cards">
              {data.courses.map((item) => <CourseCard key={item.course.id} item={item} />)}
            </ul>
          )}
        </section>
        {due.length > 0 && <DueSoon items={due} now={now} />}
      </main>
    </>
  )
}

export function CourseCard({ item: { course, focus_week } }: { item: OverviewCourse }) {
  const { toneOf } = useApp()
  const base = `/courses/${course.id}`
  return (
    <li className="card" data-tone={toneOf(course.id)}>
      <div className="band"><b>{course.code}</b></div>
      <div className="txt">
        <h2><Go band to={focus_week === null ? base : `${base}/week/${focus_week}/slides`}>{course.name}</Go></h2>
        <p className="topic">{focus_week === null ? '还没有内容' : `第 ${focus_week} 周`}</p>
      </div>
      <nav className="quick" aria-label={`${course.code} 快捷入口`}>
        <Go band to={`${base}/rollup`}><Icon of={AudioLines} small />录播汇总</Go>
        <Go band to={`${base}/work`}><Icon of={SquareCheckBig} small />作业</Go>
        <Go band to={`${base}/files`}><Icon of={FolderOpen} small />资料</Go>
      </nav>
    </li>
  )
}

function DueSoon({ items, now }: { items: AssignmentItem[]; now: number }) {
  const { overview } = useApp()
  const { activate, busy, resolve } = useGuide(overview.reload, overview.data?.assignments)
  return (
    <aside className="due" aria-labelledby="due">
      <h2 id="due">快截止了</h2>
      <ul className="group">
        {items.map(resolve).map((item) => <DueItem key={item.id} item={item} now={now} busy={busy.has(item.id)} onOpen={() => void activate(item)} />)}
      </ul>
    </aside>
  )
}

/** 有本地 Word 就直接打开；还没有的，去那门课的「作业与测验」里看，并把它亮出来。 */
function DueItem({ item, now, busy, onOpen }: { item: AssignmentItem; now: number; busy: boolean; onOpen: () => void }) {
  const { courses, toneOf } = useApp()
  const course = courses.data?.find(({ id }) => id === item.course_id)
  const due = dueOf(item.due_at, course?.time_zone, now)
  const inside = (
    <>
      <i className="chip" />
      <span className="t">{item.title}</span>
      <span className="m">
        {course?.code}
        {due && <span className={due.hot ? 'hot' : ''} title={due.date}>{busy ? '正在打开' : `${due.left} ${due.date.slice(-5)}`}</span>}
      </span>
    </>
  )
  return (
    <li data-tone={toneOf(item.course_id)}>
      {opensAtOnce(item)
        ? <button type="button" className="d" title="打开 Word" onClick={onOpen}>{inside}</button>
        : <Go className="d" to={`/courses/${item.course_id}/work/${item.id}`}>{inside}</Go>}
    </li>
  )
}

function PickCourses() {
  const { courses } = useApp()
  const sync = useSync()
  return <CoursePicker courses={pendingCanvasCourses(courses.data)} busy={sync.busy} onSync={(ids) => void sync.start(ids)} />
}

function NoCourses() {
  const { settings } = useApp()
  const sync = useSync()
  const [creating, setCreating] = useState(false)
  const connected = settings.data?.canvas_token.configured
  return (
    <>
      {connected
        ? <Calm live={sync.busy} title={sync.busy ? '正在找你的课程' : '还没有课程'} text={discoveryMessage(sync)}>
            <button type="button" className="link quiet" onClick={() => setCreating(true)}>手动新建一门课</button>
          </Calm>
        : <Calm title="还没有课程" text="连上 Canvas，课件和作业会自动到这里。">
            <Go className="btn main" to="/settings#canvas">连接 Canvas</Go>
            <button type="button" className="link quiet" onClick={() => setCreating(true)}>手动新建一门课</button>
          </Calm>}
      {creating && <CreateCourse onClose={() => setCreating(false)} />}
    </>
  )
}
