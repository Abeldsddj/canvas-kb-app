import { useState } from 'react'
import { api } from '../api/client'
import { Button } from '../components/ui'
import { clearDemoState, local } from '../lib/storage'
import type { Scenario } from './db'
import { resetMock } from './server'

export default function DemoPanel() {
  const [open, setOpen] = useState(false)
  const restart = (scenario: Scenario) => {
    clearDemoState()
    resetMock(scenario)
    if (scenario === 'demo') local.set('onboarded', '1')
    window.location.assign('/?mock=1')
  }
  const setLlm = async (on: boolean) => {
    await api.patchSettings(on
      ? { llm_base_url: 'https://api.deepseek.com/v1', llm_model: 'deepseek-chat', llm_api_key: 'demo', llm_mode: 'api' }
      : { llm_base_url: null, llm_model: null, llm_api_key: null })
    window.location.reload()
  }
  return (
    <div className="demo">
      {open && (
        <div className="demo-in">
          <p className="sub">演示模式：课程都是虚构的，不会发出网络请求。</p>
          <Button onClick={() => restart('demo')}>重置数据</Button>
          <Button onClick={() => restart('first-run')}>首次使用</Button>
          <Button onClick={() => void setLlm(true)}>已填 API Key</Button>
          <Button onClick={() => void setLlm(false)}>没填 API Key</Button>
          <Button look="bare" onClick={() => window.location.assign('/?mock=0')}>退出演示</Button>
        </div>
      )}
      <button type="button" className="demo-tab" aria-expanded={open} onClick={() => setOpen(!open)}>演示</button>
    </div>
  )
}
