import { useEffect, useLayoutEffect } from 'react'
import { useNavigationType, useOutletContext } from 'react-router-dom'
import type { CourseRef, CourseWeeksResponse, RecordingRollupResponse } from '../api/types'
import type { Resource } from './live'
import { segmentOf, type Segment } from './study'

/** 课程页的四个区域共用同一份周次与汇总数据。 */
export interface CourseContext {
  course: CourseRef
  data: CourseWeeksResponse
  reload: () => void
  rollup: Resource<RecordingRollupResponse>
  /** 「本周」：今天的教学周；不在学期内时是最新有内容的一周 */
  current: number
  topics: Map<number, { text: string; written: boolean }>
  /** 顶栏里留给周次栏的位置：两行工具同在一层玻璃上 */
  toolbar: HTMLElement | null
}

export const useCourse = () => useOutletContext<CourseContext>()

export const weekPath = (courseId: number, week: number, segment: Segment = 'slides') => `/courses/${courseId}/week/${week}/${segment}`

/** 升级前收藏的地址：?week=5&doc=review、?section=rollup、?module=… */
export function oldTarget(courseId: number, params: URLSearchParams, current: number): string {
  const base = `/courses/${courseId}`
  const section = params.get('section')
  if (section === 'rollup') return `${base}/rollup`
  if (section === 'assignments') return `${base}/work`
  const week = Number(params.get('week'))
  if (Number.isInteger(week) && week > 0) return weekPath(courseId, week, segmentOf(params.get('doc') ?? undefined).key)
  if (params.has('module') || params.has('group') || params.get('week') === 'none') return `${base}/files`
  return weekPath(courseId, current)
}

/** 进入一个新页面从顶上看起；后退时交给浏览器还原位置。 */
export function useTop(title: string) {
  const back = useNavigationType() === 'POP'
  useLayoutEffect(() => {
    if (!back && !window.location.hash) window.scrollTo(0, 0)
    // 只在进入时执行一次
  }, [])
  useEffect(() => {
    document.title = `${title} · Canvas-KB`
  }, [title])
}
