import assert from 'node:assert/strict'
import { readdir, readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { boot } from './harness.mjs'

/** 每一条都对应一条产品规则：打开页面，点学生会点的地方，看屏幕上和请求里发生了什么。 */

const app = await boot()
const { $, $$, at, click, fill, find, open, see, sent, text, until } = app

const main = () => text($('main'))

/* ---------- 首页 ---------- */

test('首页：每门课一张卡，只有课号、课名、第几周和三个浅色入口', async () => {
  await open('/')
  await until(() => $$('.card').length === 4, '四张课程卡')
  assert.deepEqual($$('.card').map(text), ['CS101数据结构与算法第 5 周录播汇总作业资料', 'ECON202中级微观经济学第 5 周录播汇总作业资料',
    'STAT105统计学导论第 4 周录播汇总作业资料', 'MGMT301组织行为与管理第 12 周录播汇总作业资料'])
  assert.deepEqual($$('.quick a', $('.card')).map((link) => link.getAttribute('href')), ['/courses/1/rollup', '/courses/1/work', '/courses/1/files'])
  const tones = $$('.card').map((node) => node.dataset.tone)
  assert.equal(new Set(tones).size, 4)
  // 顶栏只有名字、同步、设置
  assert.equal(text($('.top')), 'Canvas-KB同步设置')

  await open('/', { keep: true })
  await until(() => $$('.card').length === 4, '四张课程卡')
  assert.deepEqual($$('.card').map((node) => node.dataset.tone), tones, '每门课的颜色下次打开不变')
  await click(find('数据结构与算法'))
  await until(() => at() === '/courses/1/week/5/slides', '最新一周的课件与预习')
  await see('课前预习')
})

test('首页「快截止了」：最近几项，48 小时内暖色，点一下直接打开本地 Word', async () => {
  await open('/')
  const rows = await until(() => $$('.due li').length === 4 && $$('.due li'), '四条截止')
  assert.deepEqual(rows.map((row) => text($('.t', row))), ['Problem Set 3：竞争市场中的厂商', 'Week 4 Quiz', 'Week 5 Quiz', 'Group Report：一次失败的变革'])
  assert.equal(text($('.hot', rows[0])), '明天 23:59')
  assert.ok(rows.slice(1).every((row) => !$('.hot', row)))
  assert.ok(rows.every((row) => $('.chip', row) && row.dataset.tone))
  assert.doesNotMatch(main(), /全部作业/)

  await click($('.d', rows[0]))
  await until(() => sent('POST', '/api/open').length === 1, '打开请求')
  assert.deepEqual(sent('POST', '/api/open')[0].body, { type: 'study_doc', id: 90031 })
  await see('正在打开 Word')
  assert.equal(at(), '/')
})

test('首页「快截止了」：还没有 Word 的，去那门课的作业与测验里亮出来', async () => {
  await open('/')
  await click($('a.d', await until(() => $$('.due li')[3], '第四条')))
  await until(() => at() === '/courses/4/work/51', '作业与测验')
  const lit = await until(() => $('.tcard.lit'), '高亮的卡片')
  assert.equal(text($('h3', lit)), 'Group Report：一次失败的变革')
  await until(() => app.window.lastScrolled === 'work-51', '滚到那张卡片')
  assert.equal(sent('POST', /guide/).length, 0, '只是带过去，不会自己开始生成')
})

test('首页：同步只有一个按钮，提醒只有一行，关掉就不再出现', async () => {
  await open('/')
  await see('Canvas 令牌还有 9 天到期')
  assert.equal($$('.strip').length, 1)
  await click('先不提醒')
  await until(() => !$('.strip'), '提醒消失')
  await click('同步 Canvas')
  await see('同步中')
  assert.ok($('.t.spin'))
  await until(() => find('同步 Canvas'), '同步结束')
  assert.equal(sent('POST', '/api/sync').length, 1)
})

test('旧的全局作业页和课程页都回到首页', async () => {
  for (const path of ['/assignments', '/courses']) {
    await open(path)
    await until(() => at() === '/' && $('.card'), '首页')
  }
  await open('/nowhere')
  await see('没有这个页面')
})

test('首次使用：两步，都能跳过，之后是极简的空首页', async () => {
  await open('/', { scenario: 'first-run' })
  await see('第 1 步，共 2 步')
  await click('先跳过')
  await see('第 2 步，共 2 步')
  assert.doesNotMatch(main(), /网页 ?AI|粘贴给/)
  await click('先跳过')
  await see('还没有课程')
  assert.equal(find('连接 Canvas').getAttribute('href'), '/settings#canvas')
})

/* ---------- 本周学习 ---------- */

test('进入课程默认落在最新一周，旧周收在面板里，随时能回到本周', async () => {
  await open('/courses/1')
  await until(() => at() === '/courses/1/week/5/slides', '最新一周')
  await see('课前预习')
  assert.deepEqual($$('.tabs a').map(text), ['本周学习', '全课录播汇总', '作业与测验', '课程资料'])
  assert.equal(text($('.tabs [aria-current]')), '本周学习')
  assert.ok(!$('.weeks'), '周次面板默认收着')
  assert.ok(!find('回到本周'))

  await click(/^第 5 周/)
  const cells = await until(() => $$('.weeks .grid a').length === 12 && $$('.weeks .grid a'), '十二格周次')
  assert.match(text(cells[4]), /^第 5 周本周/)
  assert.match(text(cells[7]), /还没开始/)
  await click(cells[1])
  await until(() => at() === '/courses/1/week/2/slides' && !$('.weeks'), '第 2 周')
  await click('回到本周')
  await until(() => at() === '/courses/1/week/5/slides', '回到本周')
})

test('本周学习只有三段，没有「接着看」，右边只有一个「⋯」', async () => {
  await open('/courses/1/week/5/slides')
  await see('课前预习')
  assert.deepEqual($$('.seg a').map(text), ['课件与预习', '课后复习', '老师讲了啥'])
  for (const [label, path] of [['课后复习', 'review'], ['老师讲了啥', 'lecture'], ['课件与预习', 'slides']]) {
    await click(label, $('.seg'))
    await until(() => at() === `/courses/1/week/5/${path}` && $('.sheet .prose'), label)
    assert.doesNotMatch(text(document.body), /接着看|去看.{0,8}(复习|作业)/)
    assert.equal($$('.sheet header button').length, 1, '文档右上角只有打开 Word')
  }
  assert.equal($$('.tools button').length, 1)
  await click('更多操作')
  assert.deepEqual((await until(() => $('[role="menu"]') && $$('[role="menuitem"]'), '菜单')).map(text),
    ['重新生成「课前预习」', '添加课件或字幕', '移动文件到其他周', '打开课程文件夹'])
  await click('打开课程文件夹')
  await until(() => sent('POST', '/api/open').length === 1, '打开文件夹')
  assert.deepEqual(sent('POST', '/api/open')[0].body, { type: 'course_folder', id: 1 })
})

test('课件封面点一下用本机程序打开，录音不混在课件里', async () => {
  await open('/courses/1/week/5/slides')
  const covers = await until(() => $$('.cover').length === 3 && $$('.cover'), '三份课件')
  assert.deepEqual(covers.map((node) => text($('small', node))), ['PPT', 'PDF', 'PPT'])
  await click(covers[0])
  await until(() => sent('POST', '/api/open').length === 1, '打开课件')
  assert.deepEqual(sent('POST', '/api/open')[0].body, { type: 'source', id: 1051 })
})

test('老师讲了啥：一张白纸自上而下，按后端给的顺序排', async () => {
  await open('/courses/1/week/5/lecture')
  await until(() => $('.sheet .prose h2'), '正文')
  assert.deepEqual($$('.prose h2').map(text), ['作业与考试提醒', '老师强调要记的', '需要注意的坑', '这节课重点讲了啥'])
  assert.equal($$('.sheet').length, 1)
  assert.ok(!$('.toc'))
  assert.deepEqual($$('.sheet button').map(text), ['打开 Word'])
  await click('打开 Word')
  await until(() => sent('POST', '/api/open').length === 1, '打开 Word')
  assert.deepEqual(sent('POST', '/api/open')[0].body, { type: 'study_doc', id: 1053 })
})

test('课后复习在桌面带目录，点目录就滚到那一节', async () => {
  await open('/courses/1/week/5/review')
  const links = await until(() => $$('.toc a').length > 3 && $$('.toc a'), '目录')
  assert.deepEqual(links.map(text), ['本周概览', '核心知识点', '课堂案例与例子', '术语表', '老师强调的重点与考点提示', '行政要点备忘'])
  await click(links[3])
  assert.equal(app.window.lastScrolled, links[3].getAttribute('href').slice(1))
  assert.ok($$('.terms dt').length >= 8)
})

test('还没写的一周能整理；写好后自动出现，并说一声', async () => {
  await open('/courses/3/week/4/lecture')
  await click('整理这一周')
  await until(() => sent('POST', '/api/courses/3/study-docs/batch').length === 1, '生成请求')
  assert.deepEqual(sent('POST', '/api/courses/3/study-docs/batch')[0].body, { mode: 'api', items: [{ week: 4, kind: 'review' }, { week: 4, kind: 'lecture' }] })
  await see('正在整理老师讲了啥')
  await until(() => $('.sheet .prose h2'), '写好的正文')
  assert.equal(app.streams.size, 1, '进度来自事件流')
})

test('缺材料、扫描件、失败、空周各有一句明白话', async () => {
  for (const [path, words, action] of [
    ['/courses/2/week/5/lecture', '这周的录音还没到', '放入录音字幕'],
    ['/courses/3/week/2/slides', '这周的课件是扫描件', '放入课件'],
    ['/courses/3/week/4/review', 'AI 服务繁忙或额度不足', '再试一次'],
    ['/courses/1/week/9/slides', '这一周还没有内容', '自己放文件进来'],
  ]) {
    await open(path)
    await see(words)
    assert.ok(find(action), action)
  }
})

test('读不到后端时说明原因，并能重试', async () => {
  await open('/courses/1/week/5/lecture')
  app.refuse.set('GET /api/study-docs/1053', { status: 500, code: 'boom', message: '这份文档暂时读不出来' })
  await see('这份文档暂时读不出来')
  app.refuse.clear()
  await click('再试一次')
  await until(() => $('.sheet .prose'), '正文')
})

test('文件能移到别的周', async () => {
  await open('/courses/1/week/5/slides')
  await click('更多操作')
  await click('移动文件到其他周')
  const select = await until(() => $('dialog select'), '周次选择')
  fill(select, '4')
  await until(() => sent('PATCH', '/api/sources/1051').length === 1, '移动请求')
  assert.deepEqual(sent('PATCH', '/api/sources/1051')[0].body, { week: 4 })
})

/* ---------- 全课录播汇总 ---------- */

test('录播汇总：一整页从第 1 周往下，周次和 W01 都能点回那一周的课后复习', async () => {
  await open('/courses/1/rollup')
  const rows = await until(() => $$('.wt section').length === 4 && $$('.wt section'), '四周')
  assert.deepEqual(rows.map((row) => text($('.wno', row))), ['第 1 周', '第 2 周', '第 3 周', '第 4 周'])
  assert.ok(rows.every((row) => row.children.length === 3), '三列')
  assert.equal(text($('.line h2')), '期末复习主线')
  assert.equal($$('.sheet').length, 1)
  const links = $$('.line a')
  assert.ok(links.length > 0 && links.every((link) => /^W\d\d$/.test(text(link))))
  assert.equal(links[0].getAttribute('href'), '/courses/1/week/1/review')
  await click('打开 Word')
  await until(() => sent('POST', '/api/courses/1/recording-rollup/open').length === 1, '打开汇总')
  await click($('a.rw', rows[2]))
  await until(() => at() === '/courses/1/week/3/review', '第 3 周的课后复习')
})

test('录播汇总：有新录音时一行小字，更新后并进来；重新生成在「⋯」里', async () => {
  await open('/courses/1/rollup')
  await see('有 1 周新录音')
  await click('更新汇总')
  await until(() => sent('POST', '/api/courses/1/recording-rollup/generate').length === 1, '更新请求')
  assert.deepEqual(sent('POST', '/api/courses/1/recording-rollup/generate')[0].body, {})
  await until(() => $$('.wt section').length === 5, '第 5 周并进来')
  await until(() => !text(document.body).includes('新录音'), '小字消失')
  await click('更多操作')
  await click('全部重新生成')
  await until(() => sent('POST', '/api/courses/1/recording-rollup/generate').length === 2, '重新生成')
  assert.deepEqual(sent('POST', '/api/courses/1/recording-rollup/generate')[1].body, { force: true })
})

test('录播汇总：还没生成过时只有一个按钮', async () => {
  await open('/courses/3/rollup')
  await see('把全课录音汇总成一页')
  assert.deepEqual($$('.calm button').map(text), ['生成汇总'])
  await click('生成汇总')
  await until(() => $$('.wt section').length === 4, '汇总写好')
})

/* ---------- 课程资料 ---------- */

test('课程资料按 Canvas 模块成组，未归类垫底，点一下打开本地文件', async () => {
  await open('/courses/1/files')
  await until(() => $$('.mods section').length === 4, '四组')
  assert.deepEqual($$('.mods section').map((node) => node.getAttribute('aria-label')), ['课程须知', '作业说明', '考试资料', '未归类'])
  await click($('.mfiles button'))
  await until(() => sent('POST', '/api/open').length === 1, '打开文件')
  assert.deepEqual(sent('POST', '/api/open')[0].body, { type: 'source', id: 1500 })
})

/* ---------- 手机与遗留 ---------- */

test('手机上：快截止了排在课程卡上面，卡片单列，点得准，不会放大', async () => {
  const css = await readFile(new URL('../src/index.css', import.meta.url), 'utf8')
  const block = (width) => css.split(`@media(max-width:${width}px){`)[1].split(/\n}/)[0]
  assert.match(block(900), /\.home\{grid-template-columns:minmax\(0,1fr\)\}/)
  assert.match(block(900), /\.due\{order:-1;/)
  const phone = block(760)
  for (const rule of ['.cards{grid-template-columns:minmax(0,1fr)', '.wt .r{grid-template-columns:minmax(0,1fr)',
    '.icon-btn{width:44px;height:44px}', '.field{font-size:16px;height:44px}']) assert.ok(phone.includes(rule), rule)
  // 作业在任何宽度都是一列；分段控制器看着矮，点得到的地方有 44
  assert.match(css, /\n\.tcards\{grid-template-columns:minmax\(0,1fr\)\}/)
  assert.match(phone, /\.tabs a::after\{[^}]*min-height:44px/)
  assert.match(phone, /\.seg a::after\{[^}]*min-height:44px/)
  assert.match(phone, /\.btn,[^{]*summary[^{]*\{min-height:44px\}/)
  assert.match(css, /prefers-reduced-motion/)
})

test('源码里没有「网页 AI 粘贴」和其他已去掉的入口', async () => {
  const root = new URL('../src/', import.meta.url)
  const files = (await readdir(root, { recursive: true })).filter((name) => /\.(tsx?|css)$/.test(name))
  assert.ok(files.length > 40)
  for (const name of files) {
    const code = await readFile(new URL(name, root), 'utf8')
    assert.doesNotMatch(code, /网页 ?AI|复制材料包|粘贴 ?AI|接着看|先看这几份|去哪复习|网页预览|打开路标|全部作业/, name)
    // types.ts 与演示后端照抄后端契约，里面仍有这些字段名
    if (name !== 'api/types.ts' && !name.startsWith('mocks/')) assert.doesNotMatch(code, /awaiting_paste|\/paste|bundles|mode: 'web'/, name)
  }
})
