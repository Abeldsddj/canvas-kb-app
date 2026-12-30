import { useState } from 'react'
import type { SettingsResponse } from '../api/types'
import { useApp } from '../lib/app'
import { AiForm, CanvasForm } from './SettingsForms'
import { Button } from './ui'

const STEPS = [
  { title: '连接 Canvas', lead: '课件、作业和截止时间会自动到这里。' },
  { title: '选一家 AI', lead: '填一次 Key，之后每周的预习、复习都在后台写好。' },
]

/** 第一次打开：两步，都能跳过。 */
export function SetupGuide({ settings }: { settings: SettingsResponse }) {
  const { finishOnboarding } = useApp()
  const [step, setStep] = useState(0)
  const { title, lead } = STEPS[step]!
  return (
    <main className="setup">
      <p className="sub" aria-live="polite">第 {step + 1} 步，共 {STEPS.length} 步</p>
      <h1>{title}</h1>
      <p className="lead-in">{lead}</p>
      {step === 0 ? <CanvasForm settings={settings} onSaved={() => setStep(1)} /> : <AiForm settings={settings} onSaved={finishOnboarding} />}
      <div className="skip">
        {step > 0 && <Button look="bare" onClick={() => setStep(0)}>上一步</Button>}
        <Button look="bare" onClick={() => (step === 0 ? setStep(1) : finishOnboarding())}>先跳过</Button>
      </div>
    </main>
  )
}
