import { RefreshCw, Settings } from 'lucide-react'
import { useLive } from '../lib/live'
import { stageText } from '../lib/stages'
import { useSync } from '../lib/sync'
import { Go, Icon } from './ui'

/** 首页与设置的顶栏：左边名字，右边只有同步和设置。内容从这层玻璃下面滑过。 */
export function TopBar({ settings = false }: { settings?: boolean }) {
  const sync = useSync()
  const { offline } = useLive()
  const doing = sync.job ? stageText(sync.job) : null
  return (
    <header className="top">
      <div className="wrap">
        <Go className="brand" to="/">Canvas-KB</Go>
        {offline && <span className="offline" role="status">与本机服务断开，正在重连</span>}
        <nav aria-label="全局">
          <button type="button" className={`t ${sync.busy ? 'spin' : ''}`} onClick={sync.press} aria-label={sync.busy ? `正在同步${doing ? `，${doing}` : ''}` : '同步 Canvas'} title={doing ?? undefined}>
            <Icon of={RefreshCw} />
            <span>{sync.busy ? '同步中' : '同步'}</span>
          </button>
          <Go className="t" to="/settings" aria-label="设置" aria-current={settings ? 'page' : undefined}>
            <Icon of={Settings} />
            <span>设置</span>
          </Go>
        </nav>
      </div>
    </header>
  )
}
