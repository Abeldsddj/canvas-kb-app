import { ChevronDown } from 'lucide-react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useCourse, weekPath } from '../lib/course'
import { SEGMENTS, untouchedWeeks, unwritten, weekCount, weeksText, type Segment } from '../lib/study'
import { Button, Go, Icon, Popover, Segments } from './ui'
import type { WeeklyKind } from '../api/types'

/** 左边第几周，中间三段，右边一个「⋯」。和课程分区同在顶栏那层玻璃上，是它的第二行。 */
export function WeekBar({ week, segment, more, onFill }: {
  week: number
  segment: Segment
  more: ReactNode
  /** 一次补齐还没整理过的周 */
  onFill: (items: { week: number; kind: WeeklyKind }[]) => void
}) {
  const { course, current, topics, toolbar } = useCourse()
  const topic = topics.get(week)?.text
  return toolbar && createPortal(
    <>
      <div className="lead">
        <Popover label="切换周次" role="dialog" className="weeks" triggerClass="wk" step={3}
          trigger={<><b>第 {week} 周</b><Icon of={ChevronDown} small /><span className="sr">切换周次</span></>}>
          {(close) => <WeeksPanel week={week} segment={segment} close={close} onFill={onFill} />}
        </Popover>
        {week !== current && <Go className="now" to={weekPath(course.id, current, segment)}>回到本周</Go>}
        {topic && <span className="topic" title={topic}>{topic}</span>}
      </div>
      <Segments className="seg" label={`第 ${week} 周的内容`}
        items={SEGMENTS.map(({ key, label }) => ({ to: weekPath(course.id, week, key), label, on: key === segment }))} />
      <div className="tools">{more}</div>
    </>,
    toolbar,
  )
}

function WeeksPanel({ week, segment, close, onFill }: { week: number; segment: Segment; close: () => void; onFill: (items: { week: number; kind: WeeklyKind }[]) => void }) {
  const { course, data, current, topics } = useCourse()
  const filled = new Set(data.weeks.map((entry) => entry.week))
  const last = Math.max(0, ...filled)
  const untouched = untouchedWeeks(data.weeks)
  return (
    <>
      <div className="grid">
        {Array.from({ length: Math.max(weekCount(data.weeks), week) }, (_, index) => index + 1).map((number) => {
          const has = filled.has(number)
          return (
            <Go key={number} to={weekPath(course.id, number, has ? segment : 'slides')} className={has ? '' : 'none'} aria-current={number === week ? 'true' : undefined} onClick={close}>
              <b>第 {number} 周{number === current && <em>本周</em>}</b>
              <span title={topics.get(number)?.text}>{has ? topics.get(number)?.text ?? '有内容' : number > last ? '还没开始' : '没有内容'}</span>
            </Go>
          )
        })}
      </div>
      {untouched.length > 0 && (
        <div className="fill">
          <span>{weeksText(untouched.map((entry) => entry.week))}还没整理</span>
          <Button look="bare" onClick={() => {
            close()
            onFill(untouched.flatMap((entry) => unwritten(entry).map((kind) => ({ week: entry.week, kind }))))
          }}>补齐</Button>
        </div>
      )}
    </>
  )
}
