import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import { api } from '../api/client'
import type { Course, OverviewResponse, SettingsResponse } from '../api/types'
import { useResource, type Resource } from './live'
import { local } from './storage'
import { rememberedTones } from './tone'

/** 顶栏与多个页面都要用到的三份数据，只在这里各读一次。 */
interface AppData {
  settings: Resource<SettingsResponse>
  courses: Resource<Course[]>
  overview: Resource<OverviewResponse>
  onboarded: boolean
  /** 课程的颜色编号 */
  toneOf: (courseId: number) => number
  finishOnboarding: () => void
}

const AppContext = createContext<AppData | null>(null)

export function AppProvider({ children }: { children: ReactNode }) {
  const settings = useResource('settings', api.getSettings, { scopes: [] })
  const courses = useResource('courses', api.listCourses, { scopes: ['courses'] })
  const overview = useResource('overview', api.getOverview)
  const [finished, setFinished] = useState(() => local.get('onboarded') === '1')

  // 换了浏览器但早已填过校历或令牌的人，不必再走一遍引导。
  const configured = Boolean(settings.data?.calendar || settings.data?.canvas_token.configured)
  const [initiallyConfigured, setInitially] = useState<boolean | null>(null)
  if (initiallyConfigured === null && settings.data) setInitially(configured)

  const ids = courses.data?.map(({ id }) => id).join() ?? ''
  const tones = useMemo(() => (ids ? rememberedTones(ids.split(',').map(Number)) : {}), [ids])
  const toneOf = useCallback((id: number) => tones[id] ?? id % 6, [tones])

  const value = useMemo<AppData>(
    () => ({
      settings,
      courses,
      overview,
      toneOf,
      onboarded: finished || initiallyConfigured !== false,
      finishOnboarding: () => {
        local.set('onboarded', '1')
        setFinished(true)
      },
    }),
    [settings, courses, overview, toneOf, finished, initiallyConfigured],
  )
  return <AppContext value={value}>{children}</AppContext>
}

export function useApp(): AppData {
  const value = useContext(AppContext)
  if (!value) throw new Error('AppProvider 缺失')
  return value
}

/** Manual courses neither trigger nor suppress Canvas selection. */
export function pendingCanvasCourses(courses: Course[] | null): Course[] {
  const canvas = courses?.filter((course) => course.canvas_id !== null) ?? []
  return canvas.some((course) => course.active) ? [] : canvas
}

/** 同步后会不会真的自动生成：开关、AI 方式和 API 配置缺一不可。 */
export const autoRuns = (settings: SettingsResponse | null): boolean =>
  apiReady(settings) && settings?.auto_generate !== false && settings?.llm_mode !== 'web'

/** 确实没配好 AI。设置还没读到时不算，免得页面闪一下「去填写」。 */
export const needsAi = (settings: SettingsResponse | null): boolean => settings !== null && !apiReady(settings)

/** 本机的 Ollama 等服务不需要 Key；其他地址必须已配置 Key。 */
export function apiReady(settings: SettingsResponse | null): boolean {
  if (!settings?.llm_model) return false
  return (
    settings.llm_api_key.configured ||
    /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(settings.llm_base_url ?? '')
  )
}
