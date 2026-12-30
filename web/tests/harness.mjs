import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { after } from 'node:test'
import { createElement as h } from 'react'
import { JSDOM } from 'jsdom'
import { createServer } from 'vite'

/**
 * 在 jsdom 里跑整个应用：点真的按钮，走真的 HTTP 层与事件流，后端换成演示后端。
 * 不打开端口，也不发出网络请求。
 */
export async function boot(search = '') {
  const { window } = new JSDOM('<!doctype html><div id="root"></div>', { url: `http://localhost/${search}`, pretendToBeVisual: true })
  const shared = ['window', 'document', 'location', 'history', 'localStorage', 'sessionStorage', 'navigator', 'Node', 'Element', 'HTMLElement',
    'HTMLIFrameElement', 'MutationObserver', 'getComputedStyle', 'requestAnimationFrame', 'cancelAnimationFrame']
  for (const name of shared) Object.defineProperty(globalThis, name, { value: name === 'window' ? window : window[name], configurable: true, writable: true })

  // jsdom 没有排版，也没有实现弹窗；演示任务加快十倍。
  window.scrollTo = (x, y) => { window.scrollY = y ?? x }
  window.HTMLElement.prototype.scrollIntoView = function () { window.lastScrolled = this.id }
  window.HTMLDialogElement.prototype.showModal ??= function () { this.open = true }
  window.HTMLDialogElement.prototype.close ??= function () { this.open = false }
  const later = window.setTimeout.bind(window)
  window.setTimeout = (run, ms = 0) => later(run, ms >= 400 ? ms / 10 : ms)

  // 几个测试文件同时跑，共用一个依赖缓存会互相撞。
  const cacheDir = mkdtempSync(join(tmpdir(), 'canvas-kb-test-'))
  const vite = await createServer({ cacheDir, server: { middlewareMode: true, hmr: false, ws: false }, optimizeDeps: { noDiscovery: true }, logLevel: 'error' })
  const load = (path) => vite.ssrLoadModule(`/src/${path}`)

  const { handleMock, resetMock, subscribeMock } = await load('mocks/server.ts')

  const calls = []
  const streams = new Set()
  let autoConnect = true
  const refuse = new Map()
  globalThis.fetch = async (path, { method, body, signal }) => {
    const json = typeof body === 'string' ? JSON.parse(body) : undefined
    const blocked = refuse.get(`${method} ${path}`)
    const response = blocked
      ? new Response(JSON.stringify({ error: blocked }), { status: blocked.status })
      : await handleMock({ method, path, signal, body: json, form: json ? undefined : body })
    calls.push({ method, path, body: json ?? body, status: response.status })
    return response
  }
  globalThis.EventSource = class {
    listeners = {}
    constructor(url) {
      this.url = url
      streams.add(this)
      const send = (name) => (data) => this.listeners[name]?.({ data: JSON.stringify(data) })
      this.stop = subscribeMock({ onJob: send('job'), onChanged: send('changed') })
      if (autoConnect) queueMicrotask(() => this.onopen?.())
    }
    addEventListener(name, listener) { this.listeners[name] = listener }
    close() {
      this.stop?.()
      streams.delete(this)
    }
  }

  const { createRoot } = await import('react-dom/client')
  const { BrowserRouter } = await import('react-router-dom')
  const { default: App } = await load('App.tsx')
  let root = null

  const $$ = (selector, from = document) => [...from.querySelectorAll(selector)]
  const text = (node) => (node?.textContent ?? '').replace(/\s+/g, ' ').trim()
  const nameOf = (node) => node.getAttribute('aria-label') ?? text(node)

  /** 反复看，直到出现；说清楚一直没等到的是什么。 */
  const until = async (look, what = String(look)) => {
    const end = Date.now() + 5000
    for (;;) {
      const value = look()
      if (value) return value
      if (Date.now() > end) throw new Error(`一直没有出现：${what}\n当前页面：${text(document.body).slice(0, 600)}`)
      await new Promise((resolve) => setTimeout(resolve, 10))
    }
  }
  const find = (name, from = document) =>
    $$('button,a,summary,[role="menuitem"]', from).find((node) => (name instanceof RegExp ? name.test(nameOf(node)) : nameOf(node) === name))
  const see = (words) => until(() => text(document.body).includes(words), words)
  const click = async (target, from) => {
    const node = typeof target === 'string' || target instanceof RegExp ? await until(() => find(target, from), `按钮 ${target}`) : target
    node.dispatchEvent(new window.MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }))
    // jsdom 不会自己展开 details
    return node
  }
  const fill = (node, value) => {
    const kind = node.tagName === 'SELECT' ? window.HTMLSelectElement : window.HTMLInputElement
    Object.getOwnPropertyDescriptor(kind.prototype, 'value').set.call(node, value)
    node.dispatchEvent(new window.Event(node.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }))
  }

  /** 从零打开一个地址。prepare 可以先改演示数据。 */
  const open = async (path, { scenario = 'demo', keep = false, connect = true } = {}) => {
    root?.unmount()
    autoConnect = connect
    if (!keep) {
      localStorage.clear()
      const mode = sessionStorage.getItem('canvas-kb:mock')
      sessionStorage.clear()
      if (mode) sessionStorage.setItem('canvas-kb:mock', mode)
      resetMock(scenario)
    }
    calls.length = 0
    refuse.clear()
    window.history.replaceState(null, '', path)
    root = createRoot(document.getElementById('root'))
    root.render(h(BrowserRouter, { useTransitions: false }, h(App)))
  }
  const api = async (method, path, body) => {
    const response = await handleMock({ method, path, body })
    return { status: response.status, body: await response.json() }
  }
  const sent = (method, path) => calls.filter((call) => call.method === method && (path instanceof RegExp ? path.test(call.path) : call.path === path))

  after(async () => {
    root?.unmount()
    await vite.close()
    rmSync(cacheDir, { recursive: true, force: true })
    window.close()
  })
  return { window, load, calls, sent, refuse, streams, open, api, $$, $: (selector, from = document) => from.querySelector(selector), text, nameOf, until, find, see, click, fill, at: () => window.location.pathname }
}
