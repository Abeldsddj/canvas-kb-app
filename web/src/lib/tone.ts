import { local } from './storage'

/** 课程的颜色：按课程编号取，撞色就顺延到下一个空位，定下后记在浏览器里，不会今天蓝明天绿。 */

export const TONES = 6
const KEY = 'tones'

export function assignTones(ids: number[], known: Readonly<Record<string, number>> = {}): Record<string, number> {
  const tones: Record<string, number> = {}
  const valid = (tone: number | undefined): tone is number => Number.isInteger(tone) && tone! >= 0 && tone! < TONES
  for (const id of ids) if (valid(known[id])) tones[id] = known[id]
  for (const id of [...ids].sort((a, b) => a - b)) {
    if (tones[id] !== undefined) continue
    const used = Object.values(tones)
    // 超过六门课时允许重复，每种颜色轮流用。
    const least = Math.min(...Array.from({ length: TONES }, (_, tone) => used.filter((item) => item === tone).length))
    let tone = id % TONES
    while (used.filter((item) => item === tone).length > least) tone = (tone + 1) % TONES
    tones[id] = tone
  }
  return tones
}

export function rememberedTones(ids: number[]): Record<string, number> {
  let known: Record<string, number> = {}
  try {
    known = JSON.parse(local.get(KEY) ?? '{}') as Record<string, number>
  } catch {
    // 存的内容坏了就重新分配
  }
  const tones = assignTones(ids, known)
  const next = JSON.stringify(tones)
  if (next !== local.get(KEY)) local.set(KEY, next)
  return tones
}
