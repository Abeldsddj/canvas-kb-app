import { lazy, Suspense, type ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { MOCK } from './api/mode'
import { TopBar } from './components/TopBar'
import { Calm, Go, ToastProvider } from './components/ui'
import { useFinishedDocs, useScanOnReturn } from './lib/actions'
import { AppProvider } from './lib/app'
import { LiveProvider } from './lib/live'
import { SyncProvider } from './lib/sync'
import { CoursePage, OldCourseAddress } from './pages/CoursePage'
import { FilesPage } from './pages/FilesPage'
import { HomePage } from './pages/HomePage'
import { RollupPage } from './pages/RollupPage'
import { SettingsPage } from './pages/SettingsPage'
import { WeekPage } from './pages/WeekPage'
import { WorkPage } from './pages/WorkPage'

const DemoPanel = lazy(() => import('./mocks/DemoPanel'))

export default function App() {
  return (
    <Providers>
      <Background />
      <Routes>
        <Route index element={<HomePage />} />
        <Route path="courses/:courseId" element={<CoursePage />}>
          <Route index element={<OldCourseAddress />} />
          <Route path="week/:week" element={<WeekPage />} />
          <Route path="week/:week/:segment" element={<WeekPage />} />
          <Route path="rollup" element={<RollupPage />} />
          <Route path="work" element={<WorkPage />} />
          <Route path="work/:itemId" element={<WorkPage />} />
          <Route path="files" element={<FilesPage />} />
        </Route>
        <Route path="settings" element={<SettingsPage />} />
        {/* 旧版的全局课程页与作业页都并进了首页 */}
        <Route path="courses" element={<Navigate to="/" replace />} />
        <Route path="assignments" element={<Navigate to="/" replace />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
      {MOCK && (
        <Suspense fallback={null}>
          <DemoPanel />
        </Suspense>
      )}
    </Providers>
  )
}

function Providers({ children }: { children: ReactNode }) {
  return (
    <ToastProvider>
      <LiveProvider>
        <AppProvider>
          <SyncProvider>{children}</SyncProvider>
        </AppProvider>
      </LiveProvider>
    </ToastProvider>
  )
}

function Background() {
  useFinishedDocs()
  useScanOnReturn()
  return null
}

function NotFound() {
  return (
    <>
      <TopBar />
      <Calm title="没有这个页面">
        <Go to="/" className="btn">回到首页</Go>
      </Calm>
    </>
  )
}
