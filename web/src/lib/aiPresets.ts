import type { SettingsResponse } from '../api/types'
import { endpoint } from './serviceUrl'

export type ProviderId = 'deepseek' | 'gemini' | 'openai' | 'ollama' | 'custom'

export interface AiPreset {
  id: Exclude<ProviderId, 'custom'>
  name: string
  note: string
  url: string
  model: string
  /** 旧版本保存过的等价地址，仍算同一家。 */
  aliases: string[]
  /** 去哪里领取 API Key；null 表示不需要 Key。 */
  keyPage: string | null
  models: string
}

export const AI_PRESETS: AiPreset[] = [
  {
    id: 'deepseek',
    name: 'DeepSeek',
    note: '性价比最高，推荐',
    url: 'https://api.deepseek.com/v1',
    model: 'deepseek-chat',
    aliases: ['https://api.deepseek.com'],
    keyPage: 'https://platform.deepseek.com/api_keys',
    models: 'https://api-docs.deepseek.com/',
  },
  {
    id: 'gemini',
    name: 'Google Gemini',
    note: '有免费额度',
    url: 'https://generativelanguage.googleapis.com/v1beta/openai',
    model: 'gemini-2.5-flash',
    aliases: [],
    keyPage: 'https://aistudio.google.com/apikey',
    models: 'https://ai.google.dev/gemini-api/docs/models',
  },
  {
    id: 'openai',
    name: 'OpenAI (ChatGPT)',
    note: 'ChatGPT 会员不含 API 额度',
    url: 'https://api.openai.com/v1',
    model: 'gpt-4o-mini',
    aliases: [],
    keyPage: 'https://platform.openai.com/api-keys',
    models: 'https://platform.openai.com/docs/models',
  },
  {
    id: 'ollama',
    name: '本机 Ollama',
    note: '本地免费，无需 Key',
    url: 'http://127.0.0.1:11434/v1',
    model: 'qwen2.5:7b',
    aliases: ['http://localhost:11434/v1'],
    keyPage: null,
    models: 'https://ollama.com/library',
  },
]

export const presetOf = (id: ProviderId) => AI_PRESETS.find((item) => item.id === id) ?? null

const normal = (value: string) => endpoint(value)?.href.replace(/\/+$/, '') ?? null

export function presetByUrl(value: string): AiPreset | null {
  const url = normal(value)
  return (url && AI_PRESETS.find((item) => [item.url, ...item.aliases].some((known) => normal(known) === url))) || null
}

export interface AiDraft {
  provider: ProviderId
  url: string
  model: string
  /** 空字符串表示用默认长度 */
  length: string
}

type Saved = Pick<SettingsResponse, 'llm_base_url' | 'llm_model' | 'context_length'>

/** 已保存的配置还原成表单；和预设对不上的一律归为「自定义」，原值不动。 */
export function savedDraft(saved: Saved, hasKey = false): AiDraft {
  const length = saved.context_length?.toString() ?? ''
  if (!saved.llm_base_url && !saved.llm_model && !hasKey) return { ...presetDraft('deepseek'), length }
  // 后端在没有地址时默认使用 OpenAI。
  const url = saved.llm_base_url || presetOf('openai')!.url
  const preset = presetByUrl(url)
  const model = saved.llm_model || preset?.model || ''
  return { provider: preset?.model === model ? preset.id : 'custom', url, model, length }
}

export function presetDraft(id: ProviderId): AiDraft {
  const preset = presetOf(id)
  return { provider: id, url: preset?.url ?? '', model: preset?.model ?? '', length: '' }
}

/** 切回已保存的那一家时还原原来的值，其余填推荐值。 */
export function switchProvider(id: ProviderId, saved: AiDraft): AiDraft {
  return id === saved.provider ? saved : presetDraft(id)
}
