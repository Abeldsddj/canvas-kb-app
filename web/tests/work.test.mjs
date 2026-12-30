import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { boot } from './harness.mjs'

const app = await boot()
const { $, $$, api, at, click, open, see, sent, text, until } = app

const card = (title) => until(() => $$('.tcard').find((node) => text($('h3', node)) === title), `卡片 ${title}`)
const main = () => text($('main'))

/* ---------- 作业与测验 ---------- */

test('作业卡片只有名称、截止时间和占比，多余的都去掉了', async () => {
  await open('/courses/1/work')
  const main2 = await card('Assignment 2：实现一棵二叉搜索树')
  assert.match(text(main2), /^占总评 20%Assignment 2：实现一棵二叉搜索树\d+ 月 \d+ 日 周. 23:5911 天后$/)
  assert.match(text(await card('Week 5 Quiz')), /^约占总评 1%Week 5 Quiz\d+ 月 \d+ 日 周. 17:004 天后$/)
  assert.doesNotMatch(main(), /打开 ?Word|路标|先看这几份|去哪复习|个任务|附件 \d|网页预览|解析/)
  assert.deepEqual($$('main > section > h2').map(text), ['大作业与考试', '随堂小测'])
  assert.deepEqual($$('.fold summary').map(text), ['往期小测（共 3 次）', '已截止（1 项）'])
  assert.ok($$('.fold').every((node) => !node.open), '折叠行默认收着')

  await open('/courses/3/work')
  assert.match(text(await card('Project Proposal：选题与抽样方案')), /^满分 20/, '没有占比数据时退回满分')
})

test('点整张卡片直接打开本地 Word', async () => {
  await open('/courses/1/work')
  const node = await card('Assignment 2：实现一棵二叉搜索树')
  await click($('.hit', node))
  await until(() => sent('POST', '/api/open').length === 1, '打开 Word')
  assert.deepEqual(sent('POST', '/api/open')[0].body, { type: 'study_doc', id: 90011 })
  assert.equal(sent('POST', /guide/).length, 0)
  // 按钮铺满整张卡，角上的小图标浮在它上面
  const css = await readFile(new URL('../src/index.css', import.meta.url), 'utf8')
  assert.match(css, /\.hit::after\{[^}]*position:absolute;inset:0/)
  assert.match(css, /\.corner\{position:relative;z-index:1/)
})

test('没有独立说明的小测：当场写好（HTTP 200）并立刻打开', async () => {
  await open('/courses/1/work')
  await click($('.hit', await card('Week 5 Quiz')))
  await until(() => sent('POST', '/api/open').length === 1, '打开 Word')
  const [made] = sent('POST', '/api/assignments/25/guide')
  assert.equal(made.status, 200)
  assert.deepEqual(sent('POST', '/api/open')[0].body.type, 'study_doc')
  // 列表还没来得及重新读取，马上再点也不会重写一份
  await click($('.hit', await card('Week 5 Quiz')))
  await until(() => sent('POST', '/api/open').length === 2, '再次打开')
  assert.equal(sent('POST', /guide/).length, 1, '写过一次就不再写')
})

test('还没写过的大作业：点一下在后台整理，好了再点就能打开', async () => {
  await open('/courses/4/work')
  const title = 'Group Report：一次失败的变革'
  await click($('.hit', await card(title)))
  await see('正在整理…')
  assert.equal((await until(() => sent('POST', '/api/assignments/51/guide')[0], '生成请求')).status, 202)
  assert.equal(sent('POST', '/api/open').length, 0)
  await until(() => text(document.body).includes('整理好了'), '写好的提示')
  await until(() => !text(document.body).includes('正在整理…'), '卡片恢复安静')
  await click($('.hit', await card(title)))
  await until(() => sent('POST', '/api/open').length === 1, '打开 Word')
  assert.equal(sent('POST', /guide/).length, 1)
})

test('没配 AI 时点未写过的作业：不排队，给一条去设置的路', async () => {
  await open('/courses/4/work')
  await api('PATCH', '/api/settings', { llm_api_key: null })
  await open('/courses/4/work', { keep: true })
  await click($('.hit', await card('Group Report：一次失败的变革')))
  await see('先填好 AI 的 API Key')
  assert.equal(sent('POST', /guide/).length, 0)
  await click('去设置')
  await until(() => at() === '/settings', '设置')
})

test('去 Canvas 是角上的小图标，不会顺带打开 Word；重新生成收在「⋯」里', async () => {
  await open('/courses/1/work')
  const node = await card('Assignment 2：实现一棵二叉搜索树')
  const link = $('a[title="在 Canvas 打开"]', node)
  assert.equal(link.getAttribute('target'), '_blank')
  assert.match(link.getAttribute('href'), /^https:\/\/canvas\.example\.edu\//)
  link.addEventListener('click', (event) => event.preventDefault())
  await click(link)
  assert.equal(sent('POST', '/api/open').length, 0)
  await click('Assignment 2：实现一棵二叉搜索树 的更多操作')
  assert.deepEqual((await until(() => $('[role="menu"]') && $$('[role="menuitem"]'), '菜单')).map(text), ['重新生成作业解析', '添加说明文件'])
  await click('重新生成作业解析')
  await until(() => sent('POST', '/api/assignments/11/guide').length === 1, '重新生成')
  await see('正在重写，好了会自动换上')
})

test('往期小测和已截止收在底部，展开就是同样的卡片', async () => {
  await open('/courses/4/work')
  await card('Final Examination')
  const [past, closed] = $$('.fold')
  assert.equal(text($('summary', past)), '往期小测（共 10 次）')
  assert.equal(text($('summary', closed)), '已截止（1 项）')
  assert.equal($$('.tcard', past).length, 10)
  past.open = true
  await click($('.hit', $('.tcard', past)))
  await until(() => sent('POST', '/api/open').length === 1, '打开往期小测')
})
