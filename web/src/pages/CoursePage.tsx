import { ChevronLeft } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Navigate, Outlet, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { TopBar } from '../components/TopBar'
import { Go, Icon, Loading, LoadError, Segments } from '../components/ui'
import { useApp } from '../lib/app'
import { oldTarget, useCourse, weekPath, type CourseContext } from '../lib/course'
import { useResource } from '../lib/live'
import { weekTopics } from '../lib/study'

export function CoursePage() {
  const id = Number(useParams().courseId)
  return Number.isInteger(id) && id > 0 ? <Course key={id} id={id} /> : <Navigate to="/" replace />
}

function Course({ id }: { id: number }) {
  const { courses, overview, toneOf } = useApp()
  const { pathname } = useLocation()
  const weeks = useResource(`weeks:${id}`, (signal) => api.getCourseWeeks(id, signal), { scopes: ['sources', 'study_docs', 'courses'], courseId: id })
  const rollup = useResource(`rollup:${id}`, (signal) => api.getRecordingRollup(id, signal), { scopes: ['recording_rollup', 'sources'], courseId: id })

  const known = overview.data?.courses.find((item) => item.course.id === id)
  const course = weeks.data?.course ?? known?.course ?? courses.data?.find((item) => item.id === id)
  const markdown = rollup.data?.markdown
  const [toolbar, setToolbar] = useState<HTMLElement | null>(null)
  const topics = useMemo(() => weekTopics(weeks.data?.weeks ?? [], markdown), [weeks.data, markdown])

  if (!course) {
    return (
      <>
        <TopBar />
        {weeks.error ? <LoadError message={weeks.error} onRetry={weeks.reload} /> : <Loading />}
      </>
    )
  }
  const current = known?.focus_week ?? Math.max(1, ...(weeks.data?.weeks.map(({ week }) => week) ?? []))
  const base = `/courses/${id}`
  const tabs = [
    { to: weekPath(id, current), label: '本周学习', on: pathname.startsWith(`${base}/week`) },
    { to: `${base}/rollup`, label: '全课录播汇总', short: '录播汇总', on: pathname.startsWith(`${base}/rollup`) },
    { to: `${base}/work`, label: '作业与测验', on: pathname.startsWith(`${base}/work`) },
    { to: `${base}/files`, label: '课程资料', on: pathname.startsWith(`${base}/files`) },
  ]
  return (
    <div className="course" data-tone={toneOf(id)}>
      <div className="wash" aria-hidden />
      <CourseBar>
        <Go className="who" to="/" aria-label={`${course.code}，返回我的课程`}>
          <Icon of={ChevronLeft} />
          <i className="chip" />
          <h1>{course.code}{course.name !== course.code && <span>{course.name}</span>}</h1>
        </Go>
        <Segments className="tabs" label="课程内容" items={tabs} />
        <div ref={setToolbar} className="bar" />
      </CourseBar>
      {weeks.data
        ? <Outlet context={{ course, data: weeks.data, reload: weeks.reload, rollup, current, topics, toolbar } satisfies CourseContext} />
        : weeks.error ? <LoadError message={weeks.error} onRetry={weeks.reload} /> : <Loading />}
    </div>
  )
}

/** 一体化工具栏，一直贴在页顶。手机上往下读时收起前两行，只留三段；往回滑一点就全部回来。 */
function CourseBar({ children }: { children: ReactNode }) {
  const [tucked, setTucked] = useState(false)
  const last = useRef(0)
  useEffect(() => {
    const follow = () => {
      // 橡皮筋回弹会越过两端，不算改变方向。
      const end = document.documentElement.scrollHeight - window.innerHeight
      const at = Math.max(0, Math.min(window.scrollY, end))
      if (at > 0 && Math.abs(at - last.current) < 8) return
      setTucked(at > last.current && at > 120)
      last.current = at
    }
    window.addEventListener('scroll', follow, { passive: true })
    return () => window.removeEventListener('scroll', follow)
  }, [])
  return <header className={`chead ${tucked ? 'tucked' : ''}`.trim()}><div className="wrap">{children}</div></header>
}

/** 课程的裸地址进最新一周；升级前收藏的地址照样能到。 */
export function OldCourseAddress() {
  const { course, current } = useCourse()
  const [params] = useSearchParams()
  return <Navigate to={oldTarget(course.id, params, current)} replace />
}
