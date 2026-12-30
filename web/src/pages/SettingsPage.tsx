import { useEffect, useState, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { api } from '../api/client'
import { errorMessage } from '../api/http'
import { CourseSwitches } from '../components/Courses'
import { AiForm, AutoGenerateSwitch, CanvasForm, FilesForm } from '../components/SettingsForms'
import { TopBar } from '../components/TopBar'
import { Button, Dialog, Go, Icon, Loading, LoadError, useToast } from '../components/ui'
import { useApp } from '../lib/app'
import { useTop } from '../lib/course'
import { useResource } from '../lib/live'
import { ChevronLeft } from 'lucide-react'

export function SettingsPage() {
  const { settings, courses } = useApp()
  const { hash } = useLocation()
  const data = settings.data
  useTop('设置')
  useEffect(() => {
    if (data && hash) document.getElementById(hash.slice(1))?.scrollIntoView()
    // 保存设置不该让页面再跳一次
  }, [data !== null, hash])

  return (
    <>
      <TopBar settings />
      <main className="set">
        <Go className="home-link" to="/"><Icon of={ChevronLeft} small />返回首页</Go>
        <h1>设置</h1>
        {settings.error && !data && <LoadError message={settings.error} onRetry={settings.reload} />}
        {settings.loading && <Loading />}
        {data && (
          <>
            <Section id="canvas" title="Canvas 连接"><CanvasForm settings={data} /></Section>
            {(courses.data?.length ?? 0) > 0 && <Section id="courses" title="这学期的课"><CourseSwitches /></Section>}
            <Section id="ai" title="AI 服务">
              <AiForm settings={data} />
              <AutoGenerateSwitch settings={data} />
            </Section>
            <Section id="files" title="本地文件位置"><FilesForm settings={data} /></Section>
            <p className="sub foot">Canvas 令牌和 API Key 以明文保存在这台电脑上，不会显示在网页或日志里。请不要在公用电脑上填写。</p>
            <Quit />
          </>
        )}
      </main>
    </>
  )
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>{title}</h2>
      <div>{children}</div>
    </section>
  )
}

function Quit() {
  const toast = useToast()
  const health = useResource('health', api.health, { scopes: [] })
  const [asking, setAsking] = useState(false)
  const [stopped, setStopped] = useState(false)
  if (stopped) {
    return <div className="stopped"><h2>Canvas-KB 已退出</h2><p>可以关闭这个页面了。</p></div>
  }
  return (
    <footer className="row foot sub">
      <span>Canvas-KB {health.data?.version}</span>
      <Button look="bare" onClick={() => setAsking(true)}>退出应用</Button>
      {asking && (
        <Dialog title="退出 Canvas-KB？" onClose={() => setAsking(false)}>
          <p>正在进行的同步和生成会中断，已经写好的 Word 不受影响。</p>
          <div className="acts">
            <Button look="main" onClick={() => api.shutdown().then(() => setStopped(true), (error: unknown) => {
              setAsking(false)
              toast(errorMessage(error), { bad: true })
            })}>退出</Button>
            <Button look="bare" onClick={() => setAsking(false)}>取消</Button>
          </div>
        </Dialog>
      )}
    </footer>
  )
}
