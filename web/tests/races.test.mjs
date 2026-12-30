import assert from 'node:assert/strict'
import { test } from 'node:test'
import { boot } from './harness.mjs'

const { $, $$, click, open, see, sent, streams, text, until, window, load } = await boot()
const { api } = await load('api/client.ts')
const { resetMock } = await load('mocks/server.ts')
const stream = () => [...streams][0]
const emit = (job) => stream().listeners.job({ data: JSON.stringify(job) })
const job = (status, kind = 'generate') => ({
  id: 731, kind, status, ref_id: kind === 'generate' ? 732 : null, stage: null, done: null, total: null,
})
const tick = () => new Promise((resolve) => window.requestAnimationFrame(resolve))

for (const order of ['先收到 SSE', '先收到 202', '只有 GET 终态']) {
  test(`作业生成${order}：列表尚未返回时只生成一次，完成后直接打开新 Word`, async (t) => {
    const post = Promise.withResolvers()
    const list = Promise.withResolvers()
    const original = globalThis.fetch
    let posts = 0
    let reads = 0
    let waiting = false
    t.mock.method(globalThis, 'fetch', async (path, options) => {
      if (path === '/api/assignments/51/guide') {
        posts++
        await post.promise
        return Response.json({ id: 732, job_id: 731, status: 'queued' }, { status: 202 })
      }
      if (path === '/api/jobs/731') {
        reads++
        return Response.json(job(order === '只有 GET 终态' ? 'succeeded' : 'running'))
      }
      if (posts && path === '/api/assignments?course_id=4') {
        waiting = true
        await list.promise
      }
      return original(path, options)
    })
    t.after(() => { post.resolve(); list.resolve() })
    await open('/courses/4/work')
    const hit = () => $('#work-51 .hit')
    await click(await until(hit))
    await click(hit())
    assert.equal(posts, 1)
    if (order === '先收到 SSE') {
      emit(job('succeeded'))
      await until(() => waiting, '终态触发刷新，POST 仍在途')
    }
    post.resolve()
    await until(() => reads && waiting, '核对任务并刷新作业列表')
    if (order === '先收到 202') {
      await click(hit())
      assert.equal(posts, 1)
      assert.equal(sent('POST', '/api/open').length, 0)
      emit(job('succeeded'))
    }
    await see('Group Report：一次失败的变革 整理好了')
    const notice = $('.toast')
    emit(job('succeeded'))
    await tick()
    assert.equal($('.toast'), notice, '重复终态不再弹一次通知')
    await click(hit())
    await until(() => sent('POST', '/api/open').length)
    assert.deepEqual(sent('POST', '/api/open')[0].body, { type: 'study_doc', id: 732 })
    assert.equal(posts, 1)
  })
}

test('失败后可重试，列表确认重试结果后再有新版时打开最新文档', async (t) => {
  const { listAssignments } = api
  let guide
  t.mock.method(api, 'listAssignments', async (...args) => {
    const items = await listAssignments(...args)
    if (guide) items.find((item) => item.id === 51).guide = guide
    return items
  })
  const create = t.mock.method(api, 'createGuide', async () => {
    if (!guide) {
      guide = { doc_id: 732, state: 'generating', ready_doc_id: null }
      return { id: 732, job_id: 731, status: 'queued' }
    }
    guide = { doc_id: 734, state: 'ready', ready_doc_id: 734 }
    return { id: 734, job_id: 733, status: 'queued' }
  })
  t.mock.method(api, 'getJob', async (id) => id === 731 ? job('running') : { ...job('succeeded'), id, ref_id: 734 })
  await open('/courses/4/work')
  const hit = () => $('#work-51 .hit')
  await click(await until(hit))
  const lists = () => sent('GET', '/api/assignments?course_id=4').length
  await until(() => lists() >= 2)
  emit(job('failed'))
  await see('没有整理成功，点一下再试')
  const before = lists()
  await click(hit())
  await see('变革 整理好了')
  await until(() => lists() > before)
  await tick()
  await tick()
  assert.equal(create.mock.callCount(), 2)
  guide = { doc_id: 735, state: 'ready', ready_doc_id: 735 }
  const confirmed = lists()
  stream().listeners.changed({ data: JSON.stringify({ scope: 'study_docs', course_id: 4 }) })
  await until(() => lists() > confirmed)
  await tick()
  await click(hit())
  await until(() => sent('POST', '/api/open').length)
  assert.equal(sent('POST', '/api/open')[0].body.id, 735)
})

test('无 Key 的小测仅有排除、缺失和扫描附件时，走 200 并立即打开', async (t) => {
  const { listAssignments, getSettings } = api
  t.mock.method(api, 'getSettings', async (signal) => ({ ...await getSettings(signal), llm_api_key: { configured: false } }))
  t.mock.method(api, 'listAssignments', async (...args) => {
    const items = await listAssignments(...args)
    const source = { text_status: 'ok', kind: 'task', empty_pages: [] }
    items.find((item) => item.id === 25).sources = [
      { ...source, excluded: true }, { ...source, missing: true },
      { ...source, text_status: 'partial', page_count: 5, empty_pages: [1, 2, 3, 4] },
    ]
    return items
  })
  await open('/courses/1/work')
  await click(await until(() => $('#work-25 .hit')))
  await until(() => sent('POST', '/api/open').length)
  assert.equal(sent('POST', '/api/assignments/25/guide')[0].status, 200)
  assert.equal(sent('POST', '/api/open')[0].body.type, 'study_doc')
})

test('终态触发的旧设置 GET 即使忽略取消并晚于 PATCH 返回，也不能重新打开开关', async (t) => {
  const { getSettings } = api
  const delayed = Promise.withResolvers()
  let old
  let hold = false
  t.mock.method(api, 'getSettings', async (signal) => {
    if (!hold) return getSettings(signal)
    const snapshot = await getSettings()
    old = snapshot
    await delayed.promise
    return snapshot
  })
  await open('/settings', { connect: false })
  const auto = () => $('[role="switch"][aria-label="同步后自动生成学习文档"]')
  await until(auto)
  hold = true
  emit(job('succeeded'))
  await until(() => old)
  assert.equal(old.auto_generate, true)
  await click(auto())
  await until(() => auto().getAttribute('aria-checked') === 'false')
  delayed.resolve()
  await tick()
  await tick()
  assert.equal(auto().getAttribute('aria-checked'), 'false')
  assert.equal(sent('PATCH', '/api/settings').length, 1)
})

test('恢复同步后、SSE 首连前结束，首连补查任务和资源并清除同步标记', async (t) => {
  resetMock('demo')
  sessionStorage.setItem('canvas-kb:sync-job', '731')
  let status = 'running'
  const reads = t.mock.method(api, 'getJob', async () => job(status, 'sync'))
  await open('/', { keep: true, connect: false })
  await see('同步中')
  await until(() => sent('GET', '/api/overview').length)
  assert.equal(reads.mock.callCount(), 1)
  status = 'succeeded'
  stream().onopen()
  await see('同步好了')
  assert.equal($('.top .spin'), null)
  assert.equal(sessionStorage.getItem('canvas-kb:sync-job'), null)
  await until(() => sent('GET', '/api/overview').length >= 2)
})

test('恢复任务的首次 GET 跨过首连，晚到的 running 也会立即补查', async (t) => {
  resetMock('demo')
  sessionStorage.setItem('canvas-kb:sync-job', '731')
  const initial = Promise.withResolvers()
  let first = true
  t.mock.method(api, 'getJob', async () => {
    if (!first) return job('succeeded', 'sync')
    first = false
    return initial.promise
  })
  await open('/', { keep: true, connect: false })
  await until(() => !first && stream())
  stream().onopen()
  initial.resolve(job('running', 'sync'))
  await see('同步好了')
  assert.equal(sessionStorage.getItem('canvas-kb:sync-job'), null)
})

test('在线但漏掉生成终态时低频补查，最后一个任务完成就停', async (t) => {
  const start = window.setInterval.bind(window)
  const stop = window.clearInterval.bind(window)
  const reads = t.mock.method(api, 'getJob', async () => job('succeeded'))
  let poll
  t.mock.method(window, 'setInterval', (callback, ms) => {
    if (ms !== 30_000) return start(callback, ms)
    poll = callback
    return -1
  })
  t.mock.method(window, 'clearInterval', (id) => {
    if (id === -1) poll = null
    else stop(id)
  })
  await open('/')
  await see('我的课程')
  emit(job('running'))
  await until(() => poll)
  poll()
  await until(() => poll === null)
  assert.equal(reads.mock.callCount(), 1)
})

test('首页先过滤过期项再取四项，停留到截止和回前台都会更新', async (t) => {
  const { getOverview } = api
  let base
  t.mock.method(api, 'getOverview', async (signal) => {
    const data = await getOverview(signal)
    base ??= Date.now()
    data.assignments = [-1, 350, 20_000, 30_000, 40_000, 50_000].map((offset, i) => ({
      ...data.assignments[0], id: i, title: '任务' + i, due_at: new Date(base + offset).toISOString(),
    }))
    return data
  })
  await open('/', { connect: false })
  const titles = () => $$('.due .t').map(text)
  await until(() => titles().length)
  assert.deepEqual(titles(), ['任务1', '任务2', '任务3', '任务4'])
  await until(() => titles()[0] === '任务2')
  assert.deepEqual(titles(), ['任务2', '任务3', '任务4', '任务5'])
  const realNow = Date.now
  t.mock.method(Date, 'now', () => realNow() + 25_000)
  document.dispatchEvent(new window.Event('visibilitychange'))
  await until(() => titles()[0] === '任务3')
  assert.doesNotMatch(text($('.due')), /null/)
})

test('周文档省略 ready_doc_id 且材料缓存缺失时只提示重同步或导入', async (t) => {
  const { getCourseWeeks } = api
  t.mock.method(api, 'getCourseWeeks', async (...args) => {
    const data = await getCourseWeeks(...args)
    data.weeks.find(({ week }) => week === 5).preview = { state: 'blocked', doc_id: null, stale: false, blocked_reason: 'missing_text' }
    return data
  })
  const read = t.mock.method(api, 'getStudyDoc')
  await open('/courses/1/week/5/slides')
  await see('材料缓存缺失')
  assert.match(text($('main')), /请重新同步或导入材料/)
  assert.doesNotMatch(text($('main')), /课件还没到/)
  assert.equal(read.mock.callCount(), 0)
})
