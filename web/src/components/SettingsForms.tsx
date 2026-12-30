import { ChevronRight } from 'lucide-react'
import { useId, useState, type FormEvent, type ReactNode } from 'react'
import { api } from '../api/client'
import { errorMessage } from '../api/http'
import type { ConnectionTarget, Holiday, SettingsPatch, SettingsResponse, UnclaimedDirectory } from '../api/types'
import { AI_PRESETS, presetByUrl, presetOf, savedDraft, switchProvider, type AiDraft, type ProviderId } from '../lib/aiPresets'
import { apiReady, useApp } from '../lib/app'
import { daysUntil, mondayOf, monthDay } from '../lib/format'
import { canvasError, canvasRootSuggestion, endpoint, loopback } from '../lib/serviceUrl'
import { useSync } from '../lib/sync'
import { Button, Field, Icon, Switch, useToast } from './ui'

interface Outcome {
  ok: boolean
  text: string
}

/** 所有表单共用：保存 → 可选连通测试 → 显示结果。 */
function useSave() {
  const { settings, overview } = useApp()
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Outcome | null>(null)
  const save = async (patch: SettingsPatch, test?: ConnectionTarget): Promise<boolean> => {
    setBusy(true)
    setResult(null)
    try {
      const next = await api.patchSettings(patch)
      settings.set(() => next)
      overview.reload()
      const outcome: Outcome = test ? await api.testConnection(test).then(({ ok, message }) => ({ ok, text: message })) : { ok: true, text: '已保存' }
      setResult(outcome)
      return outcome.ok
    } catch (error) {
      setResult({ ok: false, text: errorMessage(error) })
      return false
    } finally {
      setBusy(false)
    }
  }
  return { save, busy, result, setResult }
}

function Actions({ result, busy, children }: { result: Outcome | null; busy: boolean; children: ReactNode }) {
  return (
    <div className="acts">
      {children}
      <span role="status" className={result?.ok === false ? 'bad' : 'ok'}>{busy ? '' : result?.text}</span>
    </div>
  )
}

const onSubmit = (action: () => unknown) => (event: FormEvent) => {
  event.preventDefault()
  void action()
}

interface FormProps {
  settings: SettingsResponse
  onSaved?: () => void
}

/** 折起来的高级参数 */
function More({ title, open = false, children }: { title: string; open?: boolean; children: ReactNode }) {
  return (
    <details className="more" open={open}>
      <summary><Icon of={ChevronRight} small />{title}</summary>
      <div className="rows">{children}</div>
    </details>
  )
}

/* ---------- Canvas ---------- */

export function CanvasForm({ settings, onSaved }: FormProps) {
  const { configured, expires_on } = settings.canvas_token
  const { save, busy, result, setResult } = useSave()
  const sync = useSync()
  const [url, setUrl] = useState(settings.canvas_base_url ?? '')
  const [token, setToken] = useState('')
  const [expires, setExpires] = useState(expires_on ?? '')
  const suggestion = canvasRootSuggestion(url)
  const origin = suggestion ?? endpoint(url)?.origin
  const changed = configured && origin !== endpoint(settings.canvas_base_url ?? '')?.origin
  const days = expires_on ? daysUntil(expires_on) : null

  const changeAddress = (next: string) => {
    if ((canvasRootSuggestion(next) ?? endpoint(next)?.origin) !== origin) {
      setToken('')
      setExpires('')
    }
    setUrl(next)
    setResult(null)
  }
  const submit = async () => {
    const message = canvasError(url)
    if (message) return setResult({ ok: false, text: message })
    if ((!configured || changed) && !token.trim()) return setResult({ ok: false, text: '请填写这所学校的访问令牌。' })
    const patch: SettingsPatch = { canvas_base_url: url.trim() || null, canvas_token_expires_on: expires || null }
    if (token.trim()) patch.canvas_token = token.trim()
    sync.setDiscovery('testing')
    const ok = await save(patch, 'canvas')
    setToken('')
    if (!ok) return sync.setDiscovery('invalid')
    void sync.start()
    onSaved?.()
  }

  return (
    <form noValidate className="group rows" onSubmit={onSubmit(submit)}>
      <Field label="学校 Canvas 网址">
        {(props) => <input {...props} type="url" className="field" spellCheck={false} placeholder="https://canvas.example.edu" value={url} onChange={(event) => changeAddress(event.target.value)} />}
      </Field>
      {suggestion && (
        <p className="tip">
          这是某个页面的网址。确认学校域名没错后，
          <button type="button" className="link" disabled={busy} onClick={() => changeAddress(suggestion)}>使用根地址 {suggestion}</button>
        </p>
      )}
      <Field label="访问令牌" hint="在 Canvas 的「账户 → 设置 → 批准的集成」里生成，只用来读取课件和作业。">
        {(props) => (
          <input {...props} type="password" className="field" autoComplete="off" placeholder={configured && !changed ? '已保存，留空表示不更换' : '粘贴令牌'} value={token}
            onChange={(event) => {
              setToken(event.target.value)
              setResult(null)
            }} />
        )}
      </Field>
      <Field label="令牌到期日（选填）"
        hint={days === null ? '照生成页面上的日期填，到期前会提醒你。' : days < 0 ? <span className="hot">这个令牌已经过期，请重新生成一个。</span> : days <= 14 ? <span className="hot">还有 {days} 天到期，请提前生成新的。</span> : undefined}>
        {(props) => <input {...props} type="date" className="field short" value={expires} onChange={(event) => setExpires(event.target.value)} />}
      </Field>
      <Actions busy={busy} result={result}>
        <Button type="submit" look="main" busy={busy}>保存并测试</Button>
        {configured && !onSaved && (
          <Button look="bare" disabled={busy} onClick={() => {
            setExpires('')
            void save({ canvas_token: null, canvas_token_expires_on: null })
          }}>移除令牌</Button>
        )}
      </Actions>
    </form>
  )
}

/* ---------- AI ---------- */

const PROVIDERS = [...AI_PRESETS, { id: 'custom' as const, name: '其他兼容接口', note: '' }]

export function AiForm({ settings, onSaved }: FormProps) {
  const { save, busy, result, setResult } = useSave()
  const configured = settings.llm_api_key.configured
  const saved = savedDraft(settings, configured)
  const [draft, setDraft] = useState(saved)
  const [key, setKey] = useState('')
  const [editing, setEditing] = useState(false)

  const { provider, url, model, length } = draft
  const preset = presetOf(provider)
  const name = preset?.name ?? '这个 AI 服务'
  const address = endpoint(url)
  const local = loopback(address)
  const needsKey = provider !== 'ollama'
  // Key 只属于保存时的那个服务源；源变了就必须重新填写。
  const changed = configured && address?.origin !== endpoint(settings.llm_base_url ?? 'https://api.openai.com')?.origin
  const kept = configured && !changed && !editing
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved) || key !== '' || !apiReady(settings)

  const update = (next: AiDraft) => {
    if (endpoint(next.url)?.origin !== address?.origin) setKey('')
    setDraft(next)
    setResult(null)
  }
  const changeAddress = (value: string) => update({ ...draft, url: value, provider: presetByUrl(value)?.id === provider ? provider : 'custom' })

  const submit = async () => {
    const reject = (text: string) => setResult({ ok: false, text })
    if (!address || (address.protocol !== 'https:' && !local)) return reject(url.trim() ? '接口地址必须以 https:// 开头，只有本机地址可以用 http://。' : '请填写接口地址。')
    if (!model.trim()) return reject('请填写模型名称。')
    if (length && (!Number.isSafeInteger(Number(length)) || Number(length) < 1)) return reject('上下文长度必须是正整数。')
    if (!local && (changed || !configured) && !key.trim()) return reject(`请填写${preset ? ` ${name} ` : name}的 API Key。`)
    const patch: SettingsPatch = { llm_base_url: url.trim(), llm_model: model.trim(), context_length: length ? Number(length) : null }
    if (needsKey && key.trim()) patch.llm_api_key = key.trim()
    // 旧版本可能停在别的方式上，不改过来自动整理就一直不会开始。
    if (settings.llm_mode !== 'api') patch.llm_mode = 'api'
    const ok = await save(patch, 'llm')
    setKey('')
    if (!ok) return
    setEditing(false)
    onSaved?.()
  }

  return (
    <form noValidate className="group rows" onSubmit={onSubmit(submit)}>
      <Field label="用哪家的 AI">
        {(props) => (
          <select {...props} className="field" value={provider} disabled={busy} onChange={(event) => update(switchProvider(event.target.value as ProviderId, saved))}>
            {PROVIDERS.map((item) => <option key={item.id} value={item.id}>{item.name}{item.note && `（${item.note}）`}</option>)}
          </select>
        )}
      </Field>
      {!needsKey ? (
        <p className="sub">在这台电脑上运行，不需要 Key。请先启动 Ollama，并下载模型 <code>{model}</code>。</p>
      ) : kept ? (
        <div className="row"><span>API Key 已保存</span><Button look="bare" onClick={() => setEditing(true)}>更换</Button></div>
      ) : (
        <Field label="API Key" hint={preset?.keyPage
          ? <a className="link" href={preset.keyPage} target="_blank" rel="noreferrer">去 {name} 领一个 Key</a>
          : '本机服务可以不填。'}>
          {(props) => (
            <input {...props} type="password" className="field" autoComplete="off" spellCheck={false} placeholder="粘贴 API Key" value={key}
              onChange={(event) => {
                setKey(event.target.value)
                setResult(null)
              }} />
          )}
        </Field>
      )}
      {changed && needsKey && <p className="tip">换了服务商，请填它的 Key。原来的 Key 不会发给它。</p>}
      <More key={provider} title="高级参数" open={provider === 'custom' || saved.length !== ''}>
        <Field label="接口地址" hint="兼容 OpenAI 格式的地址都可以。">
          {(props) => <input {...props} type="url" className="field" spellCheck={false} placeholder="https://" value={url} onChange={(event) => changeAddress(event.target.value)} />}
        </Field>
        <Field label="模型">
          {(props) => <input {...props} className="field" spellCheck={false} value={model} onChange={(event) => update({ ...draft, model: event.target.value })} />}
        </Field>
        <Field label="上下文长度（token）" hint="材料超过它的七成时，会先分段整理再撰写。">
          {(props) => <input {...props} type="number" min={1} step={1} className="field short" placeholder="用默认值" value={length} onChange={(event) => update({ ...draft, length: event.target.value })} />}
        </Field>
      </More>
      <Actions busy={busy} result={result}>
        <Button type="submit" look={dirty ? 'main' : 'plain'} busy={busy}>保存并测试</Button>
        <p className="sub">{local ? '全部在本机完成，没有费用。' : '整理时会把课件和字幕的文字发给这家服务商，费用由它收取。'}</p>
      </Actions>
    </form>
  )
}

/** 默认开着；点一下立即保存。 */
export function AutoGenerateSwitch({ settings }: { settings: SettingsResponse }) {
  const { settings: resource } = useApp()
  const toast = useToast()
  const label = useId()
  const [busy, setBusy] = useState(false)
  const on = settings.auto_generate !== false && settings.llm_mode !== 'web'
  const change = async (next: boolean) => {
    setBusy(true)
    try {
      const saved = await api.patchSettings(next ? { auto_generate: true, llm_mode: 'api' } : { auto_generate: false })
      resource.set(() => saved)
    } catch (error) {
      toast(errorMessage(error), { bad: true })
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="group rows">
      <div className="row">
        <span id={label}>
          同步后自动生成学习文档
          {on && !apiReady(settings) && <small className="sub">填好上面的 AI 服务后开始</small>}
        </span>
        <Switch on={on} busy={busy} label="同步后自动生成学习文档" onChange={(next) => void change(next)} />
      </div>
    </div>
  )
}

/* ---------- 本地文件 ---------- */

function PathForm({ label, hint, value, field, extra }: { label: string; hint: string; value: string; field: 'output_dir' | 'echo_dir'; extra?: ReactNode }) {
  const { save, busy, result } = useSave()
  const [dir, setDir] = useState(value)
  const dirty = dir.trim() !== value
  return (
    <form noValidate onSubmit={onSubmit(() => save({ [field]: dir.trim() || null }))}>
      <Field label={label} hint={hint}>
        {(props) => (
          <div className="inline">
            <input {...props} className="field" spellCheck={false} value={dir} onChange={(event) => setDir(event.target.value)} />
            {dirty ? <Button type="submit" busy={busy}>保存</Button> : extra}
          </div>
        )}
      </Field>
      {result && <p role="status" className={result.ok ? 'ok' : 'bad'}>{result.text}</p>}
    </form>
  )
}

export function FilesForm({ settings }: FormProps) {
  const { overview } = useApp()
  const [scanning, setScanning] = useState(false)
  const [scan, setScan] = useState<Outcome | null>(null)
  const run = async () => {
    setScanning(true)
    setScan(null)
    try {
      const { added } = await api.scanEcho()
      setScan({ ok: true, text: added > 0 ? `新增 ${added} 份字幕` : '没有发现新字幕' })
      overview.reload()
    } catch (error) {
      setScan({ ok: false, text: errorMessage(error) })
    } finally {
      setScanning(false)
    }
  }
  return (
    <div className="group rows">
      <PathForm key={`o-${settings.output_dir}`} field="output_dir" value={settings.output_dir} label="课件和 Word 放在" hint="按课程分好文件夹。清空后保存会恢复默认位置。" />
      <PathForm key={`e-${settings.echo_dir}`} field="echo_dir" value={settings.echo_dir} label="录音字幕从这里读" hint="由 Echo 字幕扩展下载而来，这里只读取，不会改动。"
        extra={<Button busy={scanning} onClick={() => void run()}>立即扫描</Button>} />
      {scan && <p role="status" className={scan.ok ? 'ok' : 'bad'}>{scan.text}</p>}
      {(overview.data?.unclaimed.length ?? 0) > 0 && (
        <ul className="claims rows">
          {overview.data!.unclaimed.map((item) => <Claim key={item.directory} item={item} />)}
        </ul>
      )}
      <More title="校历（录音没写周次时，按日期归周）">
        <CalendarForm settings={settings} />
      </More>
    </div>
  )
}

/** 认不出课程的字幕文件夹：选一门课就归好。 */
function Claim({ item }: { item: UnclaimedDirectory }) {
  const { courses, overview } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const claim = async (courseId: number) => {
    const course = courses.data?.find(({ id }) => id === courseId)
    setBusy(true)
    try {
      await api.claimEcho({ directory: item.directory, course_id: courseId })
      toast(`${item.count} 份字幕归到了 ${course?.code ?? '这门课'}`)
      overview.reload()
    } catch (error) {
      toast(errorMessage(error), { bad: true })
      setBusy(false)
    }
  }
  return (
    <li className="row">
      <span>{item.directory}<small className="sub">{item.count} 份字幕，是哪门课的？</small></span>
      <select className="field short" aria-label={`${item.directory} 属于哪门课`} value="" disabled={busy} onChange={(event) => void claim(Number(event.target.value))}>
        <option value="" disabled>选择课程</option>
        {(courses.data ?? []).filter(({ active }) => active).map(({ id, code }) => <option key={id} value={id}>{code}</option>)}
      </select>
    </li>
  )
}

function CalendarForm({ settings }: FormProps) {
  const { save, busy, result, setResult } = useSave()
  const [monday, setMonday] = useState(settings.calendar?.week_one_monday ?? '')
  const [moved, setMoved] = useState<string | null>(null)
  const [holidays, setHolidays] = useState<Holiday[]>(settings.calendar?.holidays ?? [])
  const pick = (value: string) => {
    setResult(null)
    const fixed = value ? mondayOf(value) : ''
    setMonday(fixed)
    setMoved(fixed === value ? null : `已改为那一周的周一：${monthDay(fixed)}`)
  }
  const edit = (index: number, patch: Partial<Holiday>) =>
    setHolidays((current) => current.map((item, at) => (at === index ? { ...item, ...patch } : item)))
  const submit = () => {
    if (holidays.some(({ start, end }) => !start || !end)) return setResult({ ok: false, text: '请把假期的开始和结束日期填完整' })
    if (holidays.some(({ start, end }) => end < start)) return setResult({ ok: false, text: '假期的结束日期早于开始日期' })
    return save({ calendar: monday ? { week_one_monday: monday, holidays: [...holidays].sort((a, b) => a.start.localeCompare(b.start)) } : null })
  }
  return (
    <form noValidate className="rows" onSubmit={onSubmit(submit)}>
      <Field label="第 1 周的周一" hint={moved}>
        {(props) => <input {...props} type="date" className="field short" value={monday} onChange={(event) => pick(event.target.value)} />}
      </Field>
      {holidays.map((item, index) => (
        <div key={index} className="inline">
          <input type="date" aria-label={`第 ${index + 1} 段假期开始`} className="field" value={item.start} onChange={(event) => edit(index, { start: event.target.value })} />
          <input type="date" aria-label={`第 ${index + 1} 段假期结束`} className="field" min={item.start} value={item.end} onChange={(event) => edit(index, { end: event.target.value })} />
          <Button look="bare" onClick={() => setHolidays((current) => current.filter((_, at) => at !== index))}>删除</Button>
        </div>
      ))}
      <Actions busy={busy} result={result}>
        <Button type="submit" busy={busy}>保存校历</Button>
        <Button look="bare" onClick={() => setHolidays((current) => [...current, { start: '', end: '' }])}>添加假期</Button>
      </Actions>
    </form>
  )
}
