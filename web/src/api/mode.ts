/**
 * 演示模式：?mock=1 开启并在当前标签页内保持，?mock=0 退出；也可用 VITE_MOCK=1 启动。
 * 演示模式不发出任何网络请求。
 */
const KEY = 'canvas-kb:mock'

function detect(): boolean {
  const query = new URLSearchParams(window.location.search).get('mock')
  if (query !== null) sessionStorage.setItem(KEY, query === '0' ? '0' : '1')
  const saved = sessionStorage.getItem(KEY)
  return saved === null ? import.meta.env.VITE_MOCK === '1' : saved === '1'
}

export const MOCK = detect()
