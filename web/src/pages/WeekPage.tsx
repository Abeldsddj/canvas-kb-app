import { ArrowRightLeft, FileText, FolderOpen, Plus, Presentation, RotateCw, Sparkles } from 'lucide-react'
import { useEffect, useLayoutEffect, useState } from 'react'
import { Navigate, useNavigationType, useParams } from 'react-router-dom'
import type { CourseWeek, SourceSummary, WeeklyKind } from '../api/types'
import { DocSheet } from '../components/DocSheet'
import { MoveFiles } from '../components/MoveFiles'
import { Button, Calm, Go, Icon, LiveLine, MoreMenu, type MenuItem } from '../components/ui'
import { DropZone, useUploads } from '../components/uploads'
import { WeekBar } from '../components/WeekBar'
import { useJobError, useOpen, useOpenFile, useWrite } from '../lib/actions'
import { autoRuns, needsAi, useApp } from '../lib/app'
import { useCourse } from '../lib/course'
import { useResource } from '../lib/live'
import { api } from '../api/client'
import { canOpen, coverName, extOf, markOf } from '../lib/materials'
import { docView, KIND_NAME, NEED, segmentOf, unwritten } from '../lib/study'

export function WeekPage() {
  const params = useParams()
  const { course, data, reload, topics } = useCourse()
  const week = Number(params.week)
  const segment = segmentOf(params.segment)
  const valid = Number.isInteger(week) && week > 0 && week <= 60
  const back = useNavigationType() === 'POP'
  const [moving, setMoving] = useState(false)
  const uploads = useUploads(course.id, reload)
  const { write, busy } = useWrite(course.id, reload)
  const open = useOpen()

  // 换周、换段都从这一段的开头看起；后退时交给浏览器还原位置。
  useLayoutEffect(() => {
    if (!back) window.scrollTo(0, 0)
  }, [week, segment.key, back])
  useEffect(() => {
    document.title = `${course.code} 第 ${week} 周 · Canvas-KB`
  }, [course.code, week])

  if (!valid) return <Navigate to={`/courses/${course.id}`} replace />
  const entry = data.weeks.find((item) => item.week === week)
  const kind = segment.kind
  const view = entry ? docView(entry, kind) : null
  const name = `「${KIND_NAME[kind]}」`

  const doc: MenuItem[] = !view ? [] : view.show === 'doc' && view.note !== 'rewriting'
    ? [{ label: `重新生成${name}`, icon: RotateCw, run: () => void write([{ week, kind }]) }]
    : view.show === 'empty' || view.show === 'failed'
      ? [{ label: `生成${name}`, icon: Sparkles, run: () => void write([{ week, kind }]) }]
      : []
  const files: MenuItem[] = [
    { label: '添加课件或字幕', icon: Plus, run: () => uploads.pick({ week }) },
    ...(entry?.sources.length ? [{ label: '移动文件到其他周', icon: ArrowRightLeft, run: () => setMoving(true) }] : []),
  ]
  const folder: MenuItem[] = [{ label: '打开课程文件夹', icon: FolderOpen, run: () => void open({ type: 'course_folder', id: course.id }, '正在打开课程文件夹') }]
  const topic = topics.get(week)

  return (
    <DropZone label={`放进第 ${week} 周`} onFiles={(dropped) => void uploads.add(dropped, { week })}>
      <WeekBar week={week} segment={segment.key} more={<MoreMenu label="更多操作" groups={[doc, files, folder]} />} onFill={(items) => void write(items)} />
      <main className="wrap body">
        {uploads.busy > 0 && <LiveLine>正在放入 {uploads.busy} 份文件</LiveLine>}
        {!entry
          ? <Calm title="这一周还没有内容" text="老师放出课件后，会自动出现在这里。">
              {uploads.busy === 0 && <Button onClick={() => uploads.pick({ week })}>自己放文件进来</Button>}
            </Calm>
          : <>
              {segment.key === 'slides' && <Slides sources={entry.sources} />}
              <Doc key={`${week}-${kind}`} entry={entry} kind={kind} busy={busy}
                title={kind === 'preview' || !topic?.written ? KIND_NAME[kind] : topic.text}
                onWrite={(kinds) => void write(kinds.map((item) => ({ week, kind: item })))}
                onAdd={(need) => uploads.pick({ week }, need)} />
            </>}
      </main>
      {uploads.picker}
      {moving && entry && <MoveFiles title={`第 ${week} 周的文件`} sources={entry.sources} week={week} onClose={() => setMoving(false)} />}
    </DropZone>
  )
}

/** 一排紧凑的附件：左边类型徽标（PPT 实色，其余浅色），右边标题。点一下用本机程序打开，不和下面的正文抢地方。 */
function Slides({ sources }: { sources: SourceSummary[] }) {
  const openFile = useOpenFile()
  const slides = sources.filter(({ kind }) => kind !== 'transcript')
  if (slides.length === 0) return null
  return (
    <ul className="slides">
      {slides.map((item) => {
        const deck = ['ppt', 'pptx'].includes(extOf(item.title))
        return (
          <li key={item.id} className={`slide ${item.excluded || item.missing ? 'off' : ''}`}>
            <button type="button" className={`cover ${deck ? '' : 'pdf'}`.trim()} disabled={!canOpen(item) && !item.missing} title={item.title} onClick={() => void openFile(item)}>
              <i className="badge" aria-hidden><Icon of={deck ? Presentation : FileText} /></i>
              <span>
                <b>{coverName(item)}</b>
                <small>{markOf(item)}{item.missing ? '　文件不在了' : item.excluded ? '　不用来写' : ''}</small>
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}

function Doc({ entry, kind, title, busy, onWrite, onAdd }: {
  entry: CourseWeek
  kind: WeeklyKind
  title: string
  busy: boolean
  onWrite: (kinds: WeeklyKind[]) => void
  onAdd: (need: 'slide' | 'transcript') => void
}) {
  const { settings } = useApp()
  const view = docView(entry, kind)
  const name = KIND_NAME[kind]
  const auto = autoRuns(settings.data)
  switch (view.show) {
    case 'doc':
      return <DocSheet id={view.id} kind={kind} title={title} note={view.note} onRewrite={() => onWrite([kind])} />
    case 'writing':
      return <Calm live title={kind === 'lecture' ? '正在整理老师讲了啥' : `正在写${name}`} text="写好后会直接出现在这里。" />
    case 'failed':
      return <Failed id={view.id} name={name} busy={busy} onRetry={() => onWrite([kind])} />
    case 'missing':
      if (view.why === 'reading') return <Calm live title="正在读取材料" text="读完就能整理。" />
      if (view.why === 'missing_text') {
        return (
          <Calm title="材料缓存缺失" text="请重新同步或导入材料。">
            <button type="button" className="link quiet" onClick={() => onAdd(NEED[kind])}>{NEED[kind] === 'slide' ? '放入课件' : '放入录音字幕'}</button>
          </Calm>
        )
      }
      if (view.why === 'transcript') {
        return (
          <Calm title="这周的录音还没到" text={auto ? '录音一到，这里会自动整理好。' : '录音到了以后，可以在这里整理。'}>
            <button type="button" className="link quiet" onClick={() => onAdd('transcript')}>放入录音字幕</button>
          </Calm>
        )
      }
      return (
        <Calm title={view.why === 'scan' ? '这周的课件是扫描件' : '这周的课件还没到'}
          text={view.why === 'scan' ? '图片里的字读不出来。放一份能选中文字的课件，就能整理。' : auto ? '课件一到，这里会自动整理好。' : '课件到了以后，可以在这里整理。'}>
          <button type="button" className="link quiet" onClick={() => onAdd('slide')}>放入课件</button>
        </Calm>
      )
    case 'empty':
      return needsAi(settings.data)
        ? <Calm title="这一周还没整理" text="填好 AI 的 API Key，同步后就会自动写好。">
            <Go className="btn main" to="/settings#ai">去填写</Go>
          </Calm>
        : <Calm title="这一周还没整理">
            <Button look="main" busy={busy} onClick={() => onWrite(unwritten(entry))}>整理这一周</Button>
          </Calm>
  }
}

function Failed({ id, name, busy, onRetry }: { id: number | null; name: string; busy: boolean; onRetry: () => void }) {
  const doc = useResource(id === null ? null : `doc:${id}`, (signal) => api.getStudyDoc(id!, signal), { scopes: [] })
  const reason = useJobError(doc.data?.job_id)
  return (
    <Calm title={`${name}没有整理成功`} text={reason ?? undefined}>
      <Button busy={busy} onClick={onRetry}>再试一次</Button>
    </Calm>
  )
}
