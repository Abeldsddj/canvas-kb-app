import assert from 'node:assert/strict'
import { test } from 'node:test'
import { boot } from './harness.mjs'

/** 离线演示模式：?mock=1 时一个请求都不发，照样能走完主要流程。 */

const app = await boot('?mock=1')
const { $, $$, click, open, see, text, until } = app

test('演示模式不发网络请求，能浏览、能生成、能重置', async () => {
  await open('/')
  await until(() => $$('.card').length === 4, '四张课程卡')
  await open('/courses/3/rollup')
  await click('生成汇总')
  await until(() => $$('.wt section').length === 4, '汇总写好')
  await click('演示')
  await see('不会发出网络请求')
  assert.ok($$('.demo button').some((node) => text(node) === '首次使用'))
  assert.equal(app.calls.length, 0)
  assert.equal(app.streams.size, 0)
  assert.ok($('.sheet'))
})
