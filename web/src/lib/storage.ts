import { MOCK } from '../api/mode'

/** 演示模式使用独立前缀，不影响真实使用时的引导与确认状态。 */
const prefix = MOCK ? 'canvas-kb:demo:' : 'canvas-kb:'

function safe<T>(action: () => T, fallback: T): T {
  try {
    return action()
  } catch {
    return fallback // 隐私模式或空间已满：功能照常，只是不记住
  }
}

const wrap = (store: () => Storage) => ({
  get: (key: string) => safe(() => store().getItem(prefix + key), null),
  set: (key: string, value: string) => safe(() => store().setItem(prefix + key, value), undefined),
  remove: (key: string) => safe(() => store().removeItem(prefix + key), undefined),
})

export const local = wrap(() => localStorage)
export const session = wrap(() => sessionStorage)

export function clearDemoState(): void {
  for (const store of [localStorage, sessionStorage]) {
    for (const key of Object.keys(store)) if (key.startsWith('canvas-kb:demo:')) store.removeItem(key)
  }
}
