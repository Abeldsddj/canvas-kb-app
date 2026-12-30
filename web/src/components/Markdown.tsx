import { Square, SquareCheckBig } from 'lucide-react'
import { useMemo } from 'react'
import ReactMarkdown from 'react-markdown'
import { Link } from 'react-router-dom'
import remarkGfm from 'remark-gfm'
import { safeHref } from '../lib/browser'
import { Icon } from './ui'

interface Node {
  type: string
  value?: string
  tagName?: string
  properties?: Record<string, unknown>
  children?: Node[]
}

const CITE = /(\[(?:S\d+(?:\s+p\.\s*[\d\s,，、\-–—]+)?|R\d+\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[-–—]\s*\d{1,2}:\d{2}(?::\d{2})?)?)\])/

/** 纯文字前缀后面必须有冒号或空格，否则“注意力机制”会被切成“力机制”。 */
const CALLOUT = /^\s*(?:\[!(exam|note)\]|【(考点|考點|注意|老师课堂提醒)】|(考点|考點|注意|老师课堂提醒)(?=[\s:：]))\s*[:：]?\s*/i
/** 引用块以它开头就一定是提醒，AI 漏写空格也算。 */
const ASIDE = /^\s*老师课堂提醒\s*[:：]?\s*/

const textOf = (node: Node): string => node.value ?? (node.children ?? []).map(textOf).join('')

/** 从头删去 count 个字符，可跨过加粗等行内标记；删空的外壳一并去掉。 */
function trimStart(node: Node, count: number): number {
  if (node.type === 'text' && node.value !== undefined) {
    const cut = Math.min(count, node.value.length)
    node.value = node.value.slice(cut)
    return count - cut
  }
  if (!node.children || node.tagName === 'code') return 0
  for (const child of node.children) {
    if (count === 0) break
    count = trimStart(child, count)
  }
  node.children = node.children.filter((child) =>
    child.type === 'text' ? child.value !== '' : !/^(?:p|strong|em)$/.test(child.tagName ?? '') || child.children?.length)
  return count
}

function labelCallout(node: Node) {
  const text = textOf(node)
  const match = text.match(CALLOUT) ?? (node.tagName === 'blockquote' ? text.match(ASIDE) : null)
  if (!match) return
  const name = match[1] ?? match[2] ?? match[3] ?? '老师课堂提醒'
  const [className, label] = /^(?:exam|考点|考點)$/i.test(name)
    ? ['is-exam', '考点']
    : /^(?:note|注意)$/i.test(name) ? ['is-note', '注意'] : ['is-aside', '老师课堂提醒']

  trimStart(node, match[0].length)
  const paragraph = (children: Node[]): Node => ({ type: 'element', tagName: 'p', properties: {}, children })
  if (node.tagName === 'p') node.children = [paragraph(node.children!)]
  let first = node.children!.find((child) => child.type === 'element')
  if (first?.tagName !== 'p') node.children!.unshift((first = paragraph([])))
  first.children!.unshift(
    { type: 'element', tagName: 'strong', properties: {}, children: [{ type: 'text', value: label! }] },
    { type: 'text', value: ' ' },
  )
  node.tagName = 'blockquote'
  node.properties = { ...node.properties, className }
}

/** 把作业解析的 [S1]、旧文档的 [S1 p.12] 与 [R1 00:12:33] 收成小标签，并认出“老师课堂提醒”“考点”“注意”。 */
function rehypeStudyDoc() {
  const walk = (node: Node, inQuote = false) => {
    if (!node.children || node.tagName === 'code') return
    if (node.tagName === 'blockquote' || (!inQuote && node.tagName === 'p')) labelCallout(node)
    node.children = node.children.flatMap((child): Node[] => {
      if (child.type !== 'text' || !child.value) {
        walk(child, inQuote || node.tagName === 'blockquote')
        return [child]
      }
      return child.value
        .split(CITE)
        .filter(Boolean)
        .map((value) =>
          CITE.test(value)
            ? {
                type: 'element',
                tagName: 'span',
                properties: { className: 'cite' },
                children: [{ type: 'text', value: value.slice(1, -1) }],
              }
            : { type: 'text', value },
        )
    })
  }
  return (tree: Node) => walk(tree)
}

/**
 * 后端统一用两个空格表示第二层，而 Markdown 要求缩进越过「1. 」才算子项，
 * 否则子项会掉出来，编号列表也断成好几截。编号项下面缩进不够的，整段再推进两格。
 */
export function nestLists(text: string): string {
  let numbered = false
  /** 当前编号项下的内容要补几格；还没遇到子项时为 null */
  let pad: number | null = null
  let fence: string | null = null
  return text
    .split('\n')
    .map((line) => {
      const mark = line.match(/^ *(`{3,}|~{3,})/)?.[1]
      const inside = fence !== null
      if (fence === null) fence = mark ?? null
      else if (mark?.startsWith(fence)) fence = null
      if (!inside && line.trim() !== '' && !line.startsWith(' ')) {
        numbered = /^\d+[.)]\s/.test(line)
        pad = null
        return line
      }
      const depth = line.match(/^( *)(?:[-+*]|\d+[.)])\s/)?.[1]!.length
      if (!inside && numbered && pad === null && depth !== undefined) pad = depth === 2 || depth === 3 ? 2 : 0
      return numbered && pad && line.startsWith('  ') ? ' '.repeat(pad) + line : line
    })
    .join('\n')
}

const element = (tagName: string, children: Node[], properties: Record<string, unknown> = {}): Node =>
  ({ type: 'element', tagName, properties, children })

/** 术语表的一条：「English Term — 中文」 */
const TERM = /^\s*(.+?)\s+[—–-]{1,2}\s+([\s\S]+?)\s*$/
/** 【考核结构】【易错点】这类短标签 */
const TAG = /(【[^【】\n]{1,10}】)/
/** 句末那句英文原话 */
const QUOTE = /^([\s\S]*?)“([\x20-\x7e]{12,})”[。.]?\s*$/
const WEEK = /(W\d{2}(?!\d))/

/** 版面上的三处加工：给二级标题编号供目录跳转、术语表排成两栏、标签与原话各有样子。weeks 为真时 W05 可点。 */
function rehypeLayout({ weeks = false }: { weeks?: boolean } = {}) {
  const inline = (node: Node) => {
    if (!node.children || ['code', 'a', 'h2'].includes(node.tagName ?? '')) return
    const last = node.children.at(-1)
    if ((node.tagName === 'li' || node.tagName === 'p') && last?.type === 'text' && last.value) {
      const quote = last.value.match(QUOTE)
      // 原话前面是「老师说」这类引子时留在句子里，单独成行会读断。
      if (quote && /[。；！？.!?”）)]\s*$/.test(quote[1]!)) {
        last.value = quote[1]!
        node.children.push(element('q', [{ type: 'text', value: `“${quote[2]}”` }], { lang: 'en' }))
      }
    }
    node.children = node.children.flatMap((child): Node[] => {
      if (child.type !== 'text' || !child.value) {
        inline(child)
        return [child]
      }
      return child.value.split(TAG).filter(Boolean).flatMap((value): Node[] => {
        if (TAG.test(value)) return [element('span', [{ type: 'text', value: value.slice(1, -1) }], { className: 'tag' })]
        if (!weeks) return [{ type: 'text', value }]
        return value.split(WEEK).filter(Boolean).map((part) =>
          WEEK.test(part) ? element('a', [{ type: 'text', value: part }], { dataWeek: Number(part.slice(1)) }) : { type: 'text', value: part })
      })
    })
  }
  const items = (list: Node) => (list.children ?? []).filter(({ tagName }) => tagName === 'li')

  return (tree: Node) => {
    let count = 0
    let terms = false
    for (const node of tree.children ?? []) {
      if (node.tagName === 'h2') {
        node.properties = { ...node.properties, id: `s${count++}` }
        terms = textOf(node).includes('术语')
      } else if (terms && node.tagName === 'ul' && items(node).every((item) => TERM.test(textOf(item)))) {
        node.tagName = 'dl'
        node.properties = { className: 'terms' }
        node.children = items(node).flatMap((item) => {
          const [, term, meaning] = textOf(item).match(TERM)!
          return [element('dt', [{ type: 'text', value: term! }], { lang: 'en' }), element('dd', [{ type: 'text', value: meaning! }])]
        })
      }
    }
    inline(tree)
  }
}

export interface Heading {
  id: string
  text: string
}

/** 目录用的二级标题，编号与正文里的 id 一一对应。 */
export function headings(text: string): Heading[] {
  let fence: string | null = null
  const found: Heading[] = []
  for (const line of text.split('\n')) {
    const mark = line.match(/^ {0,3}(`{3,}|~{3,})/)?.[1]
    if (fence === null && !mark) {
      const title = line.match(/^##\s+(.+?)\s*#*\s*$/)?.[1]
      if (title) found.push({ id: `s${found.length}`, text: title.replace(/[*`]/g, '').replace(/^[一二三四五六七八九十]+、\s*/, '') })
    } else if (fence === null) fence = mark!
    else if (mark?.startsWith(fence)) fence = null
  }
  return found
}

/** 页眉已经写着标题，正文开头的一级标题不再重复；【全文完】只是给程序看的。 */
export const bodyOf = (text: string) => text.replace(/^\s*#\s[^\n]*\n+/, '').replace(/\s*【全文完】\s*$/, '')

/** 不渲染原始 HTML，也不加载外部图片：正文来自外部 AI，不能让它在本站源下发请求。 */
export default function Markdown({ text, weekTo }: { text: string; weekTo?: (week: number) => string | null }) {
  const linked = weekTo !== undefined
  const source = useMemo(() => nestLists(bodyOf(text)), [text])
  return (
    <article className="prose">
      <ReactMarkdown
        // 单个波浪号是「2~3 条」这样的范围，不是删除线。
        remarkPlugins={[[remarkGfm, { singleTilde: false }]]}
        rehypePlugins={[rehypeStudyDoc, [rehypeLayout, { weeks: linked }]]}
        components={{
          a: ({ href, node, children }) => {
            const week = node?.properties.dataWeek
            const inside = typeof week === 'number' ? weekTo?.(week) : null
            if (inside) return <Link className="wl" to={inside}>{children}</Link>
            const url = safeHref(href)
            return url ? <a className="link" href={url} target="_blank" rel="noreferrer">{children}</a> : <>{children}</>
          },
          // 提交清单只供阅读，不做成点不动的复选框。
          input: ({ checked }) => <span className="box-mark" role="img" aria-label={checked ? '已完成' : '待完成'}><Icon of={checked ? SquareCheckBig : Square} small /></span>,
          img: ({ alt }) => <span>[图片{alt ? `：${alt}` : ''}]</span>,
          table: ({ children }) => (
            <div className="table-wrap">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {source}
      </ReactMarkdown>
    </article>
  )
}
