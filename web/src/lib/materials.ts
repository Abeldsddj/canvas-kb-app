import type { SourceKind, SourceSummary } from '../api/types'

/** 与后端允许交给系统打开的格式一致；字幕标题不带扩展名，总是可以打开。 */
const OPENABLE = new Set(['pdf', 'pptx', 'docx', 'html', 'htm', 'txt', 'vtt', 'srt'])

/** 拖入或选择文件时，扩展名决定它是课件还是字幕。 */
export const UPLOAD_KINDS: Record<string, SourceKind> = {
  pdf: 'slide',
  pptx: 'slide',
  docx: 'slide',
  html: 'slide',
  vtt: 'transcript',
  srt: 'transcript',
  txt: 'transcript',
}

type Named = Pick<SourceSummary, 'kind' | 'title'>

export const extOf = (name: string) => /\.([a-z0-9]{1,8})$/i.exec(name)?.[1]?.toLowerCase() ?? ''

const MARKS: Record<string, string> = { ppt: 'PPT', pptx: 'PPT', pdf: 'PDF', doc: 'Word', docx: 'Word', html: '网页', htm: '网页', xlsx: 'Excel', xls: 'Excel' }
/** 封面与色标上的类型 */
export const markOf = (item: Named) =>
  item.kind === 'transcript' ? '字幕' : (MARKS[extOf(item.title)] ?? (extOf(item.title).toUpperCase() || '文件'))

/** 下划线换成空格，长文件名才会在词与词之间换行，不会断成「DE / MO9001」。 */
const spaced = (name: string) => name.replace(/_+/g, ' ').trim() || name
const bare = (item: Named) => (item.kind === 'transcript' ? item.title : item.title.replace(/\.[a-z0-9]{1,8}$/i, ''))

/** 类型已经写在色标上，文件名里不再重复扩展名。 */
export const displayName = (item: Named) => spaced(bare(item))

/** 课件标题再去掉开头的「Week 5 -」「Week5_」，周次已经写在上方。 */
export const coverName = (item: Named) =>
  spaced(bare(item).replace(/^\s*(?:week|wk)\s*\d+\s*(?:[-–—:]\s*|_+(?![\d_]))/i, '')) || displayName(item)

export const canOpen = (item: Named & Pick<SourceSummary, 'missing'>) =>
  !item.missing && (item.kind === 'transcript' || OPENABLE.has(extOf(item.title)))
