import assert from 'node:assert/strict'
import { test } from 'node:test'
import { boot } from './harness.mjs'

const app = await boot()
const { $, $$, click, fill, open, see, sent, text, until } = app
const main = () => text($('main'))


const field = (label) => until(() => {
  const found = $$('label').find((node) => text(node) === label)
  return found && document.getElementById(found.htmlFor)
}, `输入框 ${label}`)

test('设置只有三块加课程开关，没有选「网页 AI」还是「API」这回事', async () => {
  await open('/settings')
  await until(() => $$('.set > section').length === 4, '四块设置')
  assert.deepEqual($$('.set > section > h2').map(text), ['Canvas 连接', '这学期的课', 'AI 服务', '本地文件位置'])
  assert.equal($$('input[type="radio"]').length, 0)
  assert.ok($$('details.more').every((node) => !node.open), '高级参数默认收着')
  assert.doesNotMatch(main(), /网页 ?AI|粘贴回来/)
})

test('设置：换 API Key 保存并测试', async () => {
  await open('/settings')
  await click('更换')
  fill(await field('API Key'), 'demo-new-key')
  await click('保存并测试', $('#ai'))
  await until(() => sent('PATCH', '/api/settings').length === 1, '保存')
  assert.equal(sent('PATCH', '/api/settings')[0].body.llm_api_key, 'demo-new-key')
  await see('deepseek-chat 可以使用')
  assert.deepEqual(sent('POST', '/api/settings/test')[0].body, { target: 'llm' })
  assert.doesNotMatch(document.body.innerHTML, /demo-new-key/, 'Key 不留在页面上')
})

test('设置：换服务商不会把旧 Key 带过去', async () => {
  await open('/settings')
  fill(await field('用哪家的 AI'), 'openai')
  await see('换了服务商，请填它的 Key')
  await click('保存并测试', $('#ai'))
  await see('请填写 OpenAI')
  assert.equal(sent('PATCH', '/api/settings').length, 0)
})

test('设置：自动生成开关点一下就保存，课程开关也是', async () => {
  await open('/settings')
  const auto = await until(() => $('[role="switch"][aria-label="同步后自动生成学习文档"]'), '自动生成开关')
  assert.equal(auto.getAttribute('aria-checked'), 'true')
  await click(auto)
  await until(() => auto.getAttribute('aria-checked') === 'false', '关掉')
  await click(auto)
  await until(() => auto.getAttribute('aria-checked') === 'true', '打开')
  assert.deepEqual(sent('PATCH', '/api/settings').map(({ body }) => body), [{ auto_generate: false }, { auto_generate: true, llm_mode: 'api' }])
  await click($('[role="switch"][aria-label="MGMT301 参与同步"]'))
  await until(() => sent('PATCH', '/api/courses/4').length === 1, '停用课程')
  assert.deepEqual(sent('PATCH', '/api/courses/4')[0].body, { active: false })
})

test('设置：连接 Canvas 只接受学校根地址，保存后测试并同步', async () => {
  await open('/settings')
  const url = await field('学校 Canvas 网址')
  fill(url, 'https://canvas.example.edu/profile/settings')
  await click('使用根地址 https://canvas.example.edu')
  await until(() => url.value === 'https://canvas.example.edu', '根地址')
  fill(await field('访问令牌'), 'demo-token')
  await click('保存并测试', $('#canvas'))
  await see('连接成功，找到 4 门课程')
  assert.equal(sent('PATCH', '/api/settings')[0].body.canvas_token, 'demo-token')
  await until(() => sent('POST', '/api/sync').length === 1, '开始同步')
})

test('设置：立即扫描字幕，认领没有归属的文件夹', async () => {
  await open('/settings')
  await click('立即扫描')
  await see('没有发现新字幕')
  fill(await until(() => $('[aria-label="Semester 2 Statistics 属于哪门课"]'), '认领'), '3')
  await until(() => sent('POST', '/api/echo/claims').length === 1, '认领请求')
  assert.deepEqual(sent('POST', '/api/echo/claims')[0].body, { directory: 'Semester 2 Statistics', course_id: 3 })
  await see('2 份字幕归到了 STAT105')
})
