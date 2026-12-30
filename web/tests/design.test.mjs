import assert from 'node:assert/strict'
import { readdir, readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { boot } from './harness.mjs'

/** 视觉上的硬规矩：两套颜色都读得清、玻璃只在功能层、动效有节制、触屏不粘手。 */

const app = await boot()
const { $, $$, at, click, find, open, text, until } = app
const css = (await readFile(new URL('../src/index.css', import.meta.url), 'utf8')).replace(/\/\*[\s\S]*?\*\//g, '')

/* ---------- 解析：把样式表摊成「条件 + 选择器 + 声明」 ---------- */

function flatten(source, conditions = []) {
  const rules = []
  for (let from = 0; ;) {
    const start = source.indexOf('{', from)
    if (start < 0) return rules
    let end = start + 1
    for (let depth = 1; depth > 0; end++) depth += source[end] === '{' ? 1 : source[end] === '}' ? -1 : 0
    const selector = source.slice(from, start).trim()
    const body = source.slice(start + 1, end - 1)
    if (/^@(media|supports|starting-style)/.test(selector)) rules.push(...flatten(body, [...conditions, selector]))
    else rules.push({ conditions, selector, body })
    from = end
  }
}
const rules = flatten(css)
const DARK = '@media(prefers-color-scheme:dark)'
const tokensOf = (selector, dark) => Object.fromEntries(rules
  .filter((rule) => rule.selector === selector && (dark ? rule.conditions.join() === DARK : rule.conditions.length === 0))
  .flatMap(({ body }) => [...body.matchAll(/(--[\w-]+):([^;]+)/g)].map(([, name, value]) => [name, value.trim()])))

/* ---------- 对比度 ---------- */

const rgba = (value) => {
  if (value.startsWith('#')) return [1, 3, 5].map((index) => parseInt(value.slice(index, index + 2), 16)).concat(1)
  const [, r, g, b, alpha] = value.match(/^rgb\((\d+) (\d+) (\d+)\/([\d.]+)\)$/)
  return [Number(r), Number(g), Number(b), Number(alpha)]
}
const over = (top, under) => {
  const [a, b] = [rgba(top), Array.isArray(under) ? under : rgba(under)]
  return [0, 1, 2].map((index) => a[index] * a[3] + b[index] * (1 - a[3])).concat(1)
}
const luminance = (color) => {
  const [r, g, b] = color.map((value) => value / 255).map((value) => (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
const contrast = (a, b) => {
  const [high, low] = [a, b].map((color) => luminance(Array.isArray(color) ? color : rgba(color))).sort((x, y) => y - x)
  return (high + 0.05) / (low + 0.05)
}

for (const dark of [false, true]) {
  const name = dark ? '深色' : '浅色'
  const root = tokensOf(':root', dark)
  const atLeast = (floor, front, back, what) => assert.ok(contrast(front, back) >= floor, `${name} ${what}：${contrast(front, back).toFixed(2)} < ${floor}`)

  test(`${name}：文字在画布、纸面和控件上都不低于 4.5`, () => {
    for (const ink of ['--ink', '--ink-read', '--ink-2', '--hot', '--bad', '--c-ink']) {
      for (const back of ['--canvas', '--paper']) atLeast(4.5, root[ink], root[back], `${ink} 在 ${back}`)
    }
    atLeast(4.5, root['--ink'], over(root['--fill'], root['--paper']), '--ink 在 --fill')
    atLeast(4.5, root['--hot'], root['--hot-soft'], '--hot 在 --hot-soft')
    atLeast(4.5, '#ffffff', root['--accent'], '白字在主按钮')
    for (const track of ['--accent', '--track-off']) atLeast(3, root[track], root['--paper'], `开关 ${track}`)
  })

  test(`${name}：玻璃背后就算是最不利的像素，文字也不低于 4.5；实色兜底完全不透明`, () => {
    for (const glass of ['--glass', '--glass-thick']) {
      for (const behind of ['#000000', '#ffffff']) {
        const pane = over(root[glass], behind)
        for (const ink of ['--ink', '--glass-ink-2']) atLeast(4.5, root[ink], pane, `${ink} 在 ${glass}（背后 ${behind}）`)
      }
    }
    assert.match(root['--glass-solid'], /^#[0-9a-f]{6}$/)
  })

  test(`${name}：六种课程色各自读得清`, () => {
    for (let tone = 0; tone < 6; tone++) {
      const own = tokensOf(`[data-tone="${tone}"]`, dark)
      assert.equal(Object.keys(own).length, 5, `${name}里课程色 ${tone} 缺变量`)
      atLeast(4.5, '#ffffff', own['--c'], `白字在课程色 ${tone}`)
      atLeast(3, '#ffffff', own['--c-hi'], `大号白字在课程色 ${tone} 的亮处`)
      for (const back of [own['--c-soft'], root['--paper'], root['--canvas']]) atLeast(4.5, own['--c-ink'], back, `课程字色 ${tone}`)
    }
  })
}

test('深色跟随系统，层级是黑画布、一级表面、抬升控件', async () => {
  const light = tokensOf(':root', false)
  const dark = tokensOf(':root', true)
  assert.deepEqual([light['--canvas'], light['--paper'], light['--ink'], light['--ink-2'], light['--hair']], ['#f5f5f7', '#ffffff', '#1d1d1f', '#6e6e73', 'rgb(0 0 0/.08)'])
  assert.deepEqual([dark['--canvas'], dark['--paper'], dark['--glass-solid'], dark['--ink'], dark['--ink-2'], dark['--hair']],
    ['#000000', '#1c1c1e', '#2c2c2e', '#f5f5f7', '#aeaeb2', 'rgb(255 255 255/.12)'])
  // 浅色里和颜色、阴影有关的变量，深色都要重新给一份
  const themed = Object.keys(light).filter((key) => /^#|rgb\(|url\(/.test(light[key]))
  assert.deepEqual(themed.filter((key) => !(key in dark) && key !== '--on-fill'), [])
  const html = await readFile(new URL('../index.html', import.meta.url), 'utf8')
  assert.match(html, /name="color-scheme" content="light dark"/)
  assert.match(html, /lang="zh-Hans/)
  assert.equal(html.match(/name="theme-color"/g).length, 2)
})

test('颜色只写在变量里，规则里没有零散的色值', () => {
  const loose = rules.filter(({ selector }) => !/^(:root|\[data-tone)/.test(selector))
    .filter(({ body }) => /#[0-9a-f]{3,8}\b|rgba?\(/i.test(body.replace(/mask:[^;]*/g, '').replace(/0 1px 3px rgb\(0 0 0\/\.25\)/, '')))
  assert.deepEqual(loose.map(({ selector }) => selector), [])
})

test('玻璃只给浮在上面的功能层，内容永远是实色；关掉透明效果时是纯实色', async () => {
  const frosted = rules.filter(({ body }) => /backdrop-filter:blur/.test(body)).map(({ selector }) => selector)
  assert.deepEqual(frosted, ['.glass,.top::before,.chead::before'])
  const solid = rules.find(({ conditions, body }) => conditions.includes('@media(prefers-reduced-transparency:reduce)') && body.includes('--glass-solid'))
  assert.equal(solid.selector, '.glass,.top::before,.chead::before')
  assert.match(solid.body, /-webkit-backdrop-filter:none;backdrop-filter:none/)

  const isGlass = (node) => node.classList.contains('glass')
  await open('/courses/1/week/5/review')
  await until(() => $('.toc a'), '目录')
  assert.deepEqual($$('.glass').map((node) => node.parentElement.className), ['toc'])
  await click(/^第 5 周/)
  const panel = await until(() => $('.weeks'), '周次面板')
  assert.ok(isGlass(panel))
  assert.equal(panel.closest('.chead,.sheet,.group'), null, '浮层在最外层，不叠在另一层玻璃里')
  assert.equal(panel.closest('[data-tone]').dataset.tone, $('.course').dataset.tone, '浮层仍带着这门课的颜色')
  for (const node of $$('.glass')) assert.equal($$('.glass', node).length, 0, '玻璃里没有玻璃')
  for (const node of $$('.sheet,.group,.card,.cover,.prose')) assert.ok(!isGlass(node) && !node.closest('.glass'))
})

test('动效：逐项写明属性，不从零放大，不用 ease-in；系统要求减少动态时收起', () => {
  for (const { selector, body } of rules) {
    for (const [, value] of body.matchAll(/transition:([^;]+)/g)) assert.doesNotMatch(value, /\ball\b|^\s*[\d.]+m?s/, selector)
    assert.doesNotMatch(body, /scale\(0\)|ease-in(?!-out)/, selector)
    if (/^\s*\.(btn|icon-btn):active/.test(selector) && !body.includes('none')) assert.match(body, /scale\(\.9[27]\)/, selector)
  }
  const starting = rules.filter(({ conditions }) => conditions.includes('@starting-style'))
  assert.match(starting.find(({ selector }) => selector === '.pop').body, /scale\(\.95\) translateY\(-4px\)/)
  assert.ok(rules.some(({ conditions }) => conditions.includes('@media(prefers-reduced-motion:reduce)')))
})

test('悬停样式只在有鼠标的设备上生效；按下都有反馈', () => {
  for (const { conditions, selector } of rules) {
    if (selector.includes(':hover')) assert.ok(conditions.includes('@media(hover:hover) and (pointer:fine)'), selector)
  }
  for (const target of ['.btn', '.icon-btn', '.card', '.cover', '.quick a', '.tcard', '.due .d', '.mfiles button', '.weeks a', '.menu button', '.tabs a', '.seg a', '.wk', '.who']) {
    assert.ok(rules.some(({ selector }) => selector.split(',').some((one) => one.startsWith(target) && one.includes(':active')) ), `${target} 按下没有反馈`)
  }
  assert.match(css, /-webkit-tap-highlight-color:transparent/)
  assert.match(css, /touch-action:manipulation/)
  assert.doesNotMatch(css, /[^-\w]100vh/)
})

test('简体中文先用苹方简体，数字等宽', () => {
  const zh = rules.find(({ selector }) => selector.startsWith(':lang(zh-Hans)')).body
  assert.ok(zh.indexOf('PingFang SC') < zh.indexOf('PingFang TC'))
  assert.match(css, /html\{[^}]*font-variant-numeric:tabular-nums/)
})

test('界面里没有拿符号当图标，也没有渐变字和编号装饰', async () => {
  const root = new URL('../src/', import.meta.url)
  const files = (await readdir(root, { recursive: true })).filter((name) => /\.tsx?$/.test(name) && !name.startsWith('mocks/'))
  for (const name of files) {
    const code = (await readFile(new URL(name, root), 'utf8')).replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, '')
    assert.doesNotMatch(code, /[\u2600-\u27bf\u25a0-\u25ff]|[\u{1f300}-\u{1faff}]/u, name)
  }
  assert.doesNotMatch(css, /background-clip:text|text-transform:uppercase/)
})

test('分段切换：选中块跟着走，分区和三段都立刻到', async () => {
  await open('/courses/1/week/5/slides')
  await until(() => $('.seg a'), '三段')
  const spot = (selector) => [$(selector).style.getPropertyValue('--i'), $(selector).style.getPropertyValue('--n')]
  assert.deepEqual([spot('.tabs'), spot('.seg')], [['0', '4'], ['0', '3']])
  await click('老师讲了啥', $('.seg'))
  await until(() => at() === '/courses/1/week/5/lecture', '第三段')
  assert.deepEqual(spot('.seg'), ['2', '3'])
  await click('作业与测验', $('.tabs'))
  await until(() => at() === '/courses/1/work', '作业与测验')
  assert.equal(spot('.tabs')[0], '2')
  assert.ok(!$('.seg') && !find('更多操作', $('.chead')), '离开本周学习，第二行就收走')
})

test('周次浮层：键盘能走，Esc 收起并把焦点还给按钮', async () => {
  await open('/courses/1/week/5/slides')
  const trigger = await click(/^第 5 周/)
  const panel = await until(() => $('.weeks'), '周次面板')
  assert.match(text(document.activeElement), /^第 5 周/)
  const press = (key) => document.activeElement.dispatchEvent(new app.window.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
  press('ArrowUp')
  assert.match(text(document.activeElement), /^第 2 周/)
  assert.ok(panel.contains(document.activeElement))
  press('Escape')
  await until(() => !$('.weeks'), '收起')
  assert.equal(document.activeElement, trigger)
})

test('作业与课程资料是一组一张平面，组里不再套卡片', async () => {
  for (const [path, row] of [['/courses/1/work', '.tcard'], ['/courses/1/files', '.mfiles li']]) {
    await open(path)
    await until(() => $(row), row)
    assert.ok($$(row).every((node) => node.closest('.group')), path)
    assert.ok($$('.group').every((node) => !$('.group', node)), path)
  }
  await open('/settings')
  await until(() => $('.set .group'), '设置')
  assert.ok($$('.group').every((node) => !$('.group', node)))
})

/* ---------- 冲刺打磨：每条对应一个真实踩到的毛病 ---------- */

const bodyOf = (selector, media) => rules
  .filter((rule) => rule.selector === selector && (media ? rule.conditions.join() === `@media(max-width:${media}px)` : rule.conditions.length === 0))
  .map(({ body }) => body).join(';')

test('手机工具栏：手指点过的按钮不拦着收起，只有键盘焦点才留住它', () => {
  const tucked = rules.filter(({ selector }) => selector.startsWith('.chead.tucked'))
  assert.deepEqual(tucked.map(({ selector }) => selector), ['.chead.tucked:not(:has(:focus-visible))'])
  assert.deepEqual(tucked[0].conditions, ['@media(max-width:760px)'])
  assert.deepEqual(rules.filter(({ selector }) => /\.chead.*:focus-within/.test(selector)), [])
})

test('课件是紧凑的附件：左边徽标，下划线文件名在词间换行，最多两行', async () => {
  await open('/courses/2/week/5/slides')
  await until(() => $('.cover'), '课件')
  assert.deepEqual($$('.cover b').map(text), ['Lecture5 DEMO9001 2026 2', 'Tutorial4 Questions DEMO9001 2026 2'])
  assert.equal($('.cover').title, 'Week5_Lecture5_DEMO9001_2026_2.pdf', '悬停仍能看到原文件名')
  for (const cover of $$('.cover')) assert.ok($('.badge svg', cover) && cover.classList.contains('pdf'))

  assert.match(bodyOf('.cover'), /align-items:center.*min-height:72px/)
  assert.doesNotMatch(bodyOf('.cover'), /aspect-ratio|flex-direction:column/)
  assert.match(bodyOf('.cover b'), /overflow-wrap:break-word.*-webkit-line-clamp:2/)
  assert.match(bodyOf('.slides', 430), /grid-template-columns:minmax\(0,1fr\)/)
})

test('文件名只改显示：周次前缀、连续下划线和只剩下划线的名字都有着落', async () => {
  const { coverName, displayName } = await app.load('lib/materials.ts')
  const slide = (title) => ({ kind: 'slide', title })
  assert.equal(displayName(slide('Week5_Lecture5_DEMO9001_2026_2.pdf')), 'Week5 Lecture5 DEMO9001 2026 2')
  assert.equal(coverName(slide('Week 5 - Binary__Search_Trees.pptx')), 'Binary Search Trees')
  assert.equal(coverName(slide('Week5_2026.pdf')), 'Week5 2026', '后面只是数字时，周次留着')
  assert.equal(coverName(slide('Week 5 - .pdf')), 'Week 5 -')
  assert.equal(displayName(slide('___.pdf')), '___')
})

test('出错的提示带一个警示图标，平常的提示没有', async () => {
  await open('/courses/1/files')
  const input = await until(() => $('input[type=file]'), '选文件')
  Object.defineProperty(input, 'files', { value: [new File(['x'], 'notes.xyz')], configurable: true })
  input.dispatchEvent(new app.window.Event('change', { bubbles: true }))
  const toast = await until(() => $('.toast'), '提示')
  assert.ok(toast.matches('.is-bad.glass[role=alert]') && $('svg[aria-hidden=true]', toast))
  assert.match(bodyOf('.toast.is-bad>svg'), /color:var\(--bad\)/)
  const code = await readFile(new URL('../src/components/ui.tsx', import.meta.url), 'utf8')
  assert.match(code, /options\.bad && <Icon of=\{CircleAlert\}/)
})

test('窄屏第二格只显示「录播汇总」，桌面仍是全称', async () => {
  await open('/courses/1/week/5/slides')
  const tab = await until(() => $$('.tabs a')[1], '第二格')
  assert.equal(text(tab), '全课录播汇总')
  assert.equal(text($('.wide', tab)), '全课')
  assert.equal(bodyOf('.tabs .wide', 430), 'display:none')
  assert.equal(bodyOf('.tabs .wide'), '')
})

test('长标题撑不歪周次格子；跳转和键盘焦点都让开贴顶工具栏', () => {
  assert.match(bodyOf('.weeks a span'), /-webkit-line-clamp:2.*overflow:hidden/)
  const clear = rules.find(({ body }) => body === 'scroll-margin-top:var(--clear)')
  assert.match(clear.selector, /^\.prose h2,main :is\(a,button,summary,input,select,\[tabindex\]\)/)
  assert.match(tokensOf(':root', false)['--clear'], /--row-1.*--row-2/)
  assert.match(bodyOf(':root', 760), /--clear:/)
  // 768px 上「回到本周」不能钻到「课件与预习」底下
  assert.match(bodyOf('.chead .wrap', 900), /minmax\(max-content,1fr\) auto/)
})

test('窗口变窄时，开着的浮层跟着重新摆放，不留在屏幕外', async () => {
  await open('/courses/1/week/5/slides')
  const trigger = await click(/^第 5 周/)
  const panel = await until(() => $('.weeks'), '周次面板')
  const wide = window.innerWidth
  const rect = (left, width) => () => ({ left, right: left + width, top: 60, bottom: 94, width, height: 34 })
  Object.defineProperty(panel, 'offsetWidth', { value: 300, configurable: true })
  try {
    trigger.getBoundingClientRect = rect(600, 90)
    window.dispatchEvent(new app.window.Event('resize'))
    const before = parseFloat(panel.style.left)
    window.innerWidth = 500
    trigger.getBoundingClientRect = rect(400, 90)
    window.dispatchEvent(new app.window.Event('resize'))
    const after = parseFloat(panel.style.left)
    assert.equal(before, 600)
    assert.ok(after >= 0 && after + 300 <= 500, `浮层左边在 ${after}`)
  } finally { window.innerWidth = wide }
})

test('首页没有快截止的作业时主栏居中，有的时候照旧两栏', async () => {
  await open('/')
  await until(() => $('.card') && $('.due'), '首页')
  assert.ok(!$('main').classList.contains('solo'))

  const real = globalThis.fetch
  globalThis.fetch = async (path, init) => {
    const response = await real(path, init)
    return path === '/api/overview' ? new Response(JSON.stringify({ ...await response.json(), assignments: [] }), { status: 200 }) : response
  }
  try {
    await open('/')
    await until(() => $('.card'), '首页')
    assert.ok($('main').matches('.wrap.home.solo') && !$('.due'))
  } finally { globalThis.fetch = real }
  assert.match(bodyOf('.wrap.solo'), /max-width:880px/)
  assert.match(bodyOf('.wrap'), /margin:0 auto/)
  assert.match(bodyOf('.band'), /height:100px/)
})
