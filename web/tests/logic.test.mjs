import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement as h } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { boot } from './harness.mjs'

/** 不用打开页面就能说清的规则：排版、分层、占比、地址校验、演示后端的契约。 */

const { load } = await boot()
const { default: Markdown, bodyOf, headings, nestLists } = await load('components/Markdown.tsx')
const samples = await load('mocks/samples.ts')
const study = await load('lib/study.ts')
const work = await load('lib/work.ts')
const rollup = await load('lib/rollup.ts')
const { assignTones, TONES } = await load('lib/tone.ts')
const { reminders } = await load('components/Notice.tsx')
const { pendingCanvasCourses, apiReady, autoRuns } = await load('lib/app.tsx')
const { discoveryMessage } = await load('lib/sync.tsx')
const materials = await load('lib/materials.ts')
const ai = await load('lib/aiPresets.ts')
const { canvasError, canvasRootSuggestion, endpoint, loopback } = await load('lib/serviceUrl.ts')
const { handleMock, resetMock } = await load('mocks/server.ts')

const markdown = (text) => renderToStaticMarkup(h(Markdown, { text }))
const HOUR = 3_600_000
const now = Date.parse('2026-10-01T10:00:00Z')
const at = (hours) => new Date(now + hours * HOUR).toISOString()

/* ---------- 排版 ---------- */

test('旧文档里的考点、注意、课堂提醒都还是一条安静的细线', () => {
  for (const [label, kind, markers] of [['考点', 'exam', ['[!exam]', '【考点】', '考点']], ['注意', 'note', ['[!note]', '【注意】', '注意']]]) {
    for (const marker of markers) {
      const html = markdown(`> ${marker}： **内容** [R1 00:01-00:03]`)
      assert.ok(html.includes(`class="is-${kind}"`), marker)
      assert.ok(html.includes(`<strong>${label}</strong>`), marker)
      assert.ok(html.includes('<strong>内容</strong>') && html.includes('<span class="cite">R1 00:01-00:03</span>'), marker)
      assert.doesNotMatch(html, /【|\[!|：/)
    }
  }
  for (const source of ['> **老师课堂提醒** 停下来问全班。', '> **老师课堂提醒：** 停下来问全班。', '> 老师课堂提醒 停下来问全班。', '**老师课堂提醒** 停下来问全班。']) {
    assert.match(markdown(source), /<blockquote class="is-aside">\s*<p><strong>老师课堂提醒<\/strong> 停下来问全班。<\/p>/, source)
  }
  for (const source of ['注意力机制让模型看向重点', '> 考点名单已经公布', '> **注意**力机制', '老师课堂提醒大家带电脑。', '> 普通引用']) assert.doesNotMatch(markdown(source), /class="is-/, source)
  assert.equal(markdown(samples.OLD_REVIEW).match(/class="is-aside"/g).length, 4)
})

test('编号连续、子项不断开、2~3 不加删除线、表格能横向滚', () => {
  for (const gap of ['\n', '\n\n']) {
    const html = markdown(['1. 甲', '  - 甲一', '  - 甲二', '2. 乙', '  - 乙一', '10. 丙', '  - 丙一'].join(gap))
    assert.equal(html.match(/<ol/g).length, 1)
    assert.equal(html.match(/<ul>/g).length, 3)
    assert.doesNotMatch(html, /<pre>|start=/)
  }
  for (const same of ['- 甲\n  - 乙\n    - 丙', '1. 甲\n    - 乙\n      - 丙', '正文\n\n  - 甲', '```\n1. x\n  - y\n```', '1. 甲\n\n正文\n\n  - 乙']) assert.equal(nestLists(same), same)
  assert.doesNotMatch(markdown('每天 10~15 分钟，每周 2~3 次'), /<del>/)
  assert.match(markdown('~~删掉~~'), /<del>删掉<\/del>/)
  assert.match(markdown('| 甲 | 乙 |\n| --- | --- |\n| 1 | 2 |'), /<div class="table-wrap"><table>/)
})

test('复习的术语表变成对照表，标签变成小色块，原话另起一行，目录与正文对得上', () => {
  const text = bodyOf(samples.weekMarkdown('CS101', 5, 'review'))
  const html = markdown(text)
  assert.ok(html.match(/<dt\b/g).length >= 8)
  assert.match(html, /<span class="tag">考核结构<\/span>/)
  assert.match(html, /<q\b[^>]*lang="en"/)
  assert.doesNotMatch(html, /【|全文完/)
  const items = headings(text)
  assert.equal(items.length, 6)
  for (const { id, text: name } of items) {
    assert.ok(html.includes(`id="${id}"`), id)
    assert.doesNotMatch(name, /^[一二三四五六]、/)
  }
  const linked = renderToStaticMarkup(h(Markdown, { text: '- 快慢之争（W01、W09）', weekTo: () => null }))
  assert.doesNotMatch(linked, /<a /, '没有内容的周不做成链接')
})

/* ---------- 每周三份 ---------- */

const doc = (state, extra = {}) => ({ state, doc_id: null, ready_doc_id: null, stale: false, blocked_reason: null, ...extra })
const slide = (extra = {}) => ({ id: 1, kind: 'slide', title: 'Week 1 - Topic.pptx', text_status: 'ok', empty_pages: [], page_count: 10, ...extra })
const tape = (extra = {}) => ({ id: 2, kind: 'transcript', title: '录音', text_status: 'ok', empty_pages: [], page_count: null, ...extra })
const weekOf = (week, extra = {}) => ({
  week, sources: [slide(), tape()], slide_chars: 4000, transcript_chars: 20_000,
  preview: doc('available'), review: doc('available'), lecture: doc('available'), ...extra,
})

test('有写好的就一直给看写好的，重写和失败只在旁边说一句', () => {
  const ready = { doc_id: 9, ready_doc_id: 8 }
  const show = (entry, kind = 'review') => study.docView(entry, kind)
  assert.deepEqual(show(weekOf(1, { review: doc('generating', ready) })), { show: 'doc', id: 8, note: 'rewriting' })
  assert.deepEqual(show(weekOf(1, { review: doc('failed', ready) })), { show: 'doc', id: 8, note: 'failed' })
  assert.deepEqual(show(weekOf(1, { review: doc('ready', { ...ready, stale: true }) })), { show: 'doc', id: 8, note: 'stale' })
  assert.deepEqual(show(weekOf(1, { review: doc('generating') })), { show: 'writing' })
  assert.deepEqual(show(weekOf(1)), { show: 'empty' })
  // 旧版本停在半路的文档，当作还没写
  assert.deepEqual(show(weekOf(1, { review: doc('awaiting_paste', { doc_id: 3 }) })), { show: 'empty' })
})

test('缺什么说什么：课件、录音、扫描件、还在读', () => {
  const why = (extra, kind) => study.missingFor(weekOf(1, extra), kind)
  assert.equal(why({ sources: [slide()], transcript_chars: 0, lecture: doc('blocked') }, 'lecture'), 'transcript')
  assert.equal(why({ sources: [tape()], slide_chars: 0, review: doc('blocked') }, 'review'), 'slide')
  assert.equal(why({ sources: [slide({ text_status: 'no_text' }), tape()], slide_chars: 0 }, 'review'), 'scan')
  assert.equal(why({ sources: [slide({ text_status: 'no_text' }), tape()], slide_chars: 0 }, 'lecture'), null)
  assert.equal(why({ sources: [slide(), tape({ text_status: 'pending' })] }, 'review'), 'reading', '复习先等录音读完')
  assert.equal(why({ sources: [slide(), tape({ text_status: 'pending' })] }, 'preview'), null)
})

test('缺少可选的 ready_doc_id 时只打开明确 ready 的文档，缓存缺失优先于扫描件和读取提示', () => {
  const available = { state: 'available', doc_id: null, stale: false, blocked_reason: null }
  const review = (doc) => study.docView(weekOf(1, { review: doc }), 'review')
  assert.deepEqual(review(available), { show: 'empty' })
  assert.deepEqual(review({ ...available, state: 'ready', doc_id: 7 }), { show: 'doc', id: 7, note: null })
  assert.equal(work.opensAtOnce({ guide: available }), false)
  const missing = doc('blocked', { blocked_reason: 'missing_text' })
  const entry = weekOf(1, { sources: [slide({ text_status: 'no_text' }), tape({ text_status: 'pending' })], review: missing, lecture: missing })
  for (const kind of ['review', 'lecture']) assert.deepEqual(study.docView(entry, kind), { show: 'missing', why: 'missing_text' })
})

test('周次说法与主题：汇总里的主题优先，其次是课件名', () => {
  assert.equal(study.weeksText([5, 1, 2, 3]), '第 1–3、5 周')
  assert.equal(study.topicOfFile('Week 5 - Binary Search Trees.pptx'), 'Binary Search Trees')
  assert.equal(study.topicOfFile('Week 5.pptx'), '')
  assert.equal(study.weekCount([{ week: 3 }]), 12)
  assert.equal(study.weekCount([{ week: 14 }]), 14)
  const topics = study.weekTopics([weekOf(1), weekOf(2)], '## W02｜链表\n\n### 核心知识点\n\n- 甲')
  assert.deepEqual([topics.get(1), topics.get(2)], [{ text: 'Topic', written: false }, { text: '链表', written: true }])
  assert.deepEqual(study.untouchedWeeks([weekOf(1), weekOf(2, { preview: doc('ready', { ready_doc_id: 1 }) })]).map(({ week }) => week), [1])
})

/* ---------- 作业 ---------- */

const item = (id, hours, extra = {}) => ({
  id, course_id: 1, title: `Item ${id}`, due_at: hours === null ? null : at(hours), points: 100, assessment_kind: 'assignment', group_name: '', group_weight: null,
  group: null, omit_from_final_grade: false, scope_guide: null, rubric: [], sources: [], guide: doc('available'), ...extra,
})
const quiz = (id, hours, extra) => item(id, hours, { assessment_kind: 'quiz', ...extra })

test('小测只在有可读附件时需要 AI，扫描件临界值与字幕例外和后端一致', () => {
  const local = (source) => work.isLocalQuiz(quiz(1, 1, { scope_guide: { note: 'Canvas 未提供单独题干' }, sources: [source] }))
  const scan = { page_count: 10, empty_pages: [1, 2, 3, 4, 5, 6, 7, 8] }
  for (const extra of [{ excluded: true }, { missing: true }, { text_status: 'pending' }, scan]) assert.equal(local(slide(extra)), true)
  assert.equal(local(slide({ ...scan, page_count: 11, text_status: 'partial' })), false)
  assert.equal(local(tape(scan)), false)
})

test('作业分层：大作业在前，小测最多露出两次，其余收起', () => {
  const ids = (list) => list.map(({ id }) => id)
  const layers = work.workLayers([item(1, 200), item(2, 20), item(3, -5), item(4, null), quiz(5, 30), quiz(6, 60), quiz(7, 90), quiz(8, -30), quiz(9, -60)], now)
  assert.deepEqual([layers.main, layers.quizzes, layers.laterQuizzes, layers.pastQuizzes, layers.closed].map(ids), [[2, 1, 4], [5, 6], [7], [8, 9], [3]])
  const ended = work.workLayers([item(1, -10), item(2, -200, { assessment_kind: 'exam' }), quiz(3, -20)], now)
  assert.deepEqual([ended.main, ended.quizzes, ended.pastQuizzes, ended.closed].map(ids), [[2, 1], [], [3], []], '全部截止时直接铺开')
})

test('48 小时内才上暖色', () => {
  assert.deepEqual([47, 48, 49, -1].map((hours) => work.isHot({ due_at: at(hours) }, now)), [true, true, false, false])
  assert.equal(work.isHot({ due_at: null }, now), false)
  const due = work.dueOf('2026-10-02T13:59:00Z', 'Australia/Brisbane', now)
  assert.deepEqual([due.date, due.left, due.hot, due.past], ['10 月 2 日 周五 23:59', '明天', true, false])
  assert.equal(work.dueOf(null, null, now), null)
})

test('占总评多少：单项说准，合在一组的说约，没有数据退回满分', () => {
  const share = (extra, all) => work.shareText(item(1, 10, extra), all)
  assert.equal(share({ group_weight: 25, group: { name: 'A', weight: 25, count: 1 } }), '占总评 25%')
  assert.equal(share({ group_weight: 10, group_name: 'Quizzes', group: { name: 'Quizzes', weight: 10, count: 10 } }), '约占总评 1%')
  assert.equal(share({ scope_guide: { weight_summary: '占总成绩 40%', note: '' } }), '占总评 40%')
  assert.equal(share({}), '满分 100')
  assert.equal(share({ points: null }), null)
  assert.equal(share({ omit_from_final_grade: true }), '不计入总评')
})

/* ---------- 汇总、颜色、提醒 ---------- */

test('录播汇总拆成按周的行，期末复习主线单独在后', () => {
  const page = rollup.parseRollup('## W02｜链表\n\n### 核心知识点\n\n- 乙\n\n### 考点与老师强调\n\n- 丙\n\n## W01｜录音转录不完整\n\n### 说明\n\n只有半节\n\n## 期末复习主线（跨周串联）\n\n- **主线（W01）**：丁')
  assert.deepEqual(page.rows.map(({ week, title, points, stresses, note }) => [week, title, points, stresses, note]), [[1, '录音转录不完整', '', '', '只有半节'], [2, '链表', '- 乙', '- 丙', '']])
  assert.equal(page.review, '- **主线（W01）**：丁')
  assert.equal(rollup.rollupNote({ stale: true, pending_weeks: [4, 5] }), '有 2 周新录音')
  assert.equal(rollup.rollupNote({ stale: false, pending_weeks: [] }), null)
})

test('课程颜色六门以内不重复，已定的不变', () => {
  const tones = assignTones([1, 7, 13, 2, 3, 4])
  assert.equal(new Set(Object.values(tones)).size, TONES)
  assert.deepEqual(assignTones([2, 1], { 1: 5 })[1], 5)
  assert.deepEqual(assignTones([1, 2]), assignTones([2, 1]))
})

test('提醒：令牌到期在最前，自动补齐说成一句人话', () => {
  const day = (days) => new Date(Date.now() + days * 24 * HOUR).toISOString().slice(0, 10)
  const settings = (expires_on) => ({ canvas_token: { configured: true, expires_on } })
  const data = {
    unclaimed: [], courses: [{ course: { id: 4, code: 'MGMT301' } }],
    warnings: [{ code: 'auto_generate_summary', message: 'MGMT301 已生成最近 1 周，另有 6 个历史周未自动生成。' }],
  }
  const list = reminders(data, settings(day(5)), null)
  assert.match(list[0].text, /令牌还有 [456] 天到期/)
  assert.deepEqual([list[1].text, list[1].link.to], ['MGMT301 先整理了最新一周，前面还有 6 周可以补齐', '/courses/4'])
  assert.equal(reminders(data, settings(day(60)), null).length, 1)
})

test('文件名去掉周次前缀，格式标成看得懂的字', () => {
  assert.equal(materials.markOf({ ...slide(), title: 'a.pptx' }), 'PPT')
  assert.equal(materials.markOf(tape()), '字幕')
})

/* ---------- 设置 ---------- */

test('Canvas 网址只收学校根地址，内网和带账号的一律不建议', () => {
  for (const suffix of ['/course/3', '?q=a', '#profile', '/?x=1#y']) {
    assert.ok(canvasError(`https://Campus.edu:8443${suffix}`))
    assert.equal(canvasRootSuggestion(`https://Campus.edu:8443${suffix}`), 'https://campus.edu:8443')
  }
  for (const value of ['https://campus.edu', 'http://campus.edu/page', 'https://user:secret@campus.edu/a', 'https://bad host.edu/a', 'https://campus.edu:99999/a',
    'https://campus.edu\\@a.edu/page', 'https://school.local/path', 'https://localhost/page', 'https://intranet/page', 'https://[::1]/a', 'https://127.1/a', 'https://10.1.2.3/a',
    'https://192.168.1.2/a', 'https://172.16.3.1/a', 'https://100.64.1.1/a', 'https://[fd00::1]/a', 'https://[::ffff:127.0.0.1]/a']) assert.equal(canvasRootSuggestion(value), null, value)
  for (const value of ['http://campus.edu', 'https://campus.edu/path', 'https://localhost', 'https://10.1.2.3']) assert.match(canvasError(value), /请填写学校 Canvas/)
  assert.equal(canvasError('https://campus.edu/'), null)
  assert.equal(loopback(endpoint('http://localhost:11434/v1')), true)
  assert.equal(loopback(endpoint('http://localhost.remote.edu')), false)
})

test('AI 预设带推荐地址和模型，已存的设置原样认回来', () => {
  assert.deepEqual(ai.AI_PRESETS.map(({ id, url, model }) => [id, url, model]), [
    ['deepseek', 'https://api.deepseek.com/v1', 'deepseek-chat'],
    ['gemini', 'https://generativelanguage.googleapis.com/v1beta/openai', 'gemini-2.5-flash'],
    ['openai', 'https://api.openai.com/v1', 'gpt-4o-mini'],
    ['ollama', 'http://127.0.0.1:11434/v1', 'qwen2.5:7b'],
  ])
  const provider = (llm_base_url, llm_model, hasKey) => ai.savedDraft({ llm_base_url, llm_model }, hasKey).provider
  assert.equal(provider(null, null), 'deepseek')
  assert.equal(provider(null, null, true), 'openai')
  assert.equal(provider('https://api.deepseek.com.evil.example/v1', 'deepseek-chat'), 'custom')
  const saved = ai.savedDraft({ llm_base_url: 'https://llm.example.com/v1', llm_model: 'mine', context_length: 9000 })
  assert.deepEqual(ai.switchProvider('gemini', saved), ai.presetDraft('gemini'))
  assert.deepEqual(ai.switchProvider('custom', saved), saved)
})

test('AI 能不能用、同步后会不会自动写', () => {
  const settings = (extra) => ({ llm_base_url: 'https://api.example.com/v1', llm_model: 'm', llm_api_key: { configured: true }, auto_generate: true, llm_mode: 'api', ...extra })
  assert.equal(apiReady(settings()), true)
  assert.equal(apiReady(settings({ llm_base_url: null })), true)
  assert.equal(autoRuns(settings({ llm_base_url: null })), true)
  assert.equal(apiReady(settings({ llm_base_url: null, llm_api_key: { configured: false } })), false)
  assert.equal(apiReady(settings({ llm_base_url: null, llm_model: null })), false)
  assert.equal(apiReady(settings({ llm_api_key: { configured: false } })), false)
  assert.equal(apiReady(settings({ llm_api_key: { configured: false }, llm_base_url: 'http://127.0.0.1:11434/v1' })), true)
  assert.deepEqual([settings(), settings({ auto_generate: false }), settings({ llm_mode: 'web' })].map(autoRuns), [true, false, false])
})

test('第一次识别课程：每一步说清楚，手动建的课不影响挑选', () => {
  assert.match(discoveryMessage({ discovery: 'testing' }), /正在测试/)
  assert.match(discoveryMessage({ discovery: 'invalid' }), /未通过测试/)
  assert.match(discoveryMessage({ discovery: 'idle' }), /正在从 Canvas 识别/)
  assert.match(discoveryMessage({ discovery: 'requested', failure: 'offline' }), /重试同步/)
  assert.match(discoveryMessage({ discovery: 'requested' }), /重新识别/)
  const manual = { id: 10, canvas_id: null, active: true }
  const canvas = [1, 2, 3].map((id) => ({ id, canvas_id: id + 10, code: `C${id}`, name: `Course ${id}`, active: false }))
  assert.deepEqual(pendingCanvasCourses([manual, ...canvas]), canvas)
  assert.deepEqual(pendingCanvasCourses([...canvas, { ...manual, canvas_id: 99 }]), [])
})

/* ---------- 演示后端 ---------- */

const call = async (method, path, body) => {
  const response = await handleMock({ method, path, body })
  return [response.status, await response.json()]
}

test('演示后端照真实契约回答，课程全是虚构的', async () => {
  resetMock('demo')
  const [[, courses], [, overview], [, all], [, one]] = await Promise.all([call('GET', '/api/courses'), call('GET', '/api/overview'), call('GET', '/api/assignments'), call('GET', '/api/courses/1/weeks')])
  assert.deepEqual(courses.map(({ code }) => code), ['CS101', 'ECON202', 'STAT105', 'MGMT301'])
  assert.ok(courses.every((course) => !course.canvas_id || course.canvas_id >= 90_000))
  assert.deepEqual(overview.courses.map(({ focus_week }) => focus_week), [5, 5, 4, 12])
  assert.deepEqual([31, 52, 25].map((id) => all.find((entry) => entry.id === id).assessment_kind), ['assignment', 'exam', 'quiz'])
  assert.ok(all.every(({ html_url }) => !html_url || html_url.startsWith('https://canvas.example.edu/')))
  assert.deepEqual(one.module_groups.map(({ kind }) => kind), ['module', 'module', 'module', 'unsorted'])

  const items = [{ week: 5, kind: 'review' }, { week: 5, kind: 'review' }, { week: 9, kind: 'lecture' }]
  const [status, batch] = await call('POST', '/api/courses/1/study-docs/batch', { items, mode: 'api' })
  assert.equal(status, 202)
  assert.deepEqual(batch.created.map(({ week, kind }) => [week, kind]), [[5, 'review']])
  assert.deepEqual(batch.skipped.map(({ code }) => code), ['duplicate', 'no_transcript'])
  assert.equal((await call('POST', '/api/study-docs', { course_id: 1, week: 5, kind: 'review', mode: 'api' }))[0], 409)
  await call('POST', `/api/jobs/${batch.created[0].job_id}/cancel`)
  const [, after] = await call('GET', '/api/courses/1/weeks')
  assert.equal(after.weeks[4].review.state, 'ready', '取消后回到上一版')

  const [ready, quizDoc] = await call('POST', '/api/assignments/25/guide', { mode: 'api' })
  assert.deepEqual([ready, quizDoc.status], [200, 'ready'])
})

test('演示正文照新版结构写，老师讲了啥固定四节', () => {
  const titles = (text) => [...text.matchAll(/^## (.+)$/gm)].map((match) => match[1])
  for (const [code, week] of [['CS101', 5], ['ECON202', 1], ['MGMT301', 12]]) {
    assert.deepEqual(titles(samples.weekMarkdown(code, week, 'preview')), ['这周在讲什么', '先认识这几个概念', '上课时留意听'])
    assert.deepEqual(titles(samples.weekMarkdown(code, week, 'lecture')), ['作业与考试提醒', '老师强调要记的', '需要注意的坑', '这节课重点讲了啥'])
    assert.deepEqual(titles(samples.weekMarkdown(code, week, 'review')).slice(0, 5), ['一、本周概览', '二、核心知识点', '三、课堂案例与例子', '四、术语表', '五、老师强调的重点与考点提示'])
  }
})
