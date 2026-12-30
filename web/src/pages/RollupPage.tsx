import { ChevronRight, RotateCw } from 'lucide-react'
import { useMemo, useState } from 'react'
import { api } from '../api/client'
import { errorMessage } from '../api/http'
import { Checks } from '../components/DocSheet'
import Markdown from '../components/Markdown'
import { Button, Calm, Go, Icon, LiveLine, Loading, LoadError, MoreMenu, useToast } from '../components/ui'
import { useOpen } from '../lib/actions'
import { needsAi, useApp } from '../lib/app'
import { useCourse, useTop, weekPath } from '../lib/course'
import { useLive } from '../lib/live'
import { parseRollup, rollupNote, rollupProgress } from '../lib/rollup'

/** 一整页：W01 起按周往下，读完接着是期末复习主线。 */
export function RollupPage() {
  const { course, data: weeks, rollup } = useCourse()
  const { settings } = useApp()
  const { jobs, track } = useLive()
  const open = useOpen()
  const toast = useToast()
  const [starting, setStarting] = useState(false)
  useTop(`${course.code} 全课录播汇总`)
  const data = rollup.data
  const page = useMemo(() => (data?.markdown ? parseRollup(data.markdown) : null), [data?.markdown])

  if (rollup.error && !data) return <LoadError message={rollup.error} onRetry={rollup.reload} />
  if (!data) return <Loading />

  const generate = async (force = false) => {
    setStarting(true)
    try {
      const { job_id } = await api.generateRecordingRollup(course.id, force ? { force } : {})
      await track(job_id)
      rollup.reload()
    } catch (error) {
      toast(errorMessage(error), { bad: true })
    } finally {
      setStarting(false)
    }
  }
  const cancel = () => {
    if (data.job_id === null) return
    api.cancelJob(data.job_id).then(rollup.reload, (error: unknown) => toast(errorMessage(error), { bad: true }))
  }

  const working = data.status === 'generating'
  const progress = rollupProgress(data.job_id === null ? undefined : jobs.get(data.job_id))
  const cancelled = data.error_message?.includes('已取消')
  const usable = data.ready_weeks.length + data.pending_weeks.length

  if (!page) {
    if (working) {
      return (
        <Calm live title={progress} text="写好后会直接出现在这里，可以先去看别的。">
          <button type="button" className="link quiet" onClick={cancel}>取消</button>
        </Calm>
      )
    }
    if (usable === 0) {
      return data.transcript_week_count > 0
        ? <Calm title="录音字幕还读不完整" text="补上完整的字幕后，就能汇总。" />
        : <Calm title="还没有录音" text="录音字幕到了以后，可以把每周重点汇总成一页。" />
    }
    if (needsAi(settings.data)) {
      return <Calm title="把全课录音汇总成一页" text="先填好 AI 的 API Key。"><Go className="btn main" to="/settings#ai">去填写</Go></Calm>
    }
    return (
      <Calm title={data.status === 'failed' && !cancelled ? '汇总没有完成' : '把全课录音汇总成一页'}
        text={data.status === 'failed' && !cancelled ? data.error_message : `现在有 ${usable} 周录音可以汇总。`}>
        <Button busy={starting} onClick={() => void generate()}>{data.status === 'failed' && !cancelled ? '再试一次' : '生成汇总'}</Button>
      </Calm>
    )
  }

  const known = new Set(weeks.weeks.map(({ week }) => week))
  const weekTo = (week: number) => (known.has(week) ? weekPath(course.id, week, 'review') : null)
  const note = rollupNote(data)
  return (
    <main className="wrap">
      <article className="sheet roll">
        <header>
          <h1>全课录播汇总</h1>
          <div className="acts">
            {data.docx_path && <Button look="tint" onClick={() => void open({ type: 'rollup', id: course.id }, '正在打开 Word')}>打开 Word</Button>}
            {!working && <MoreMenu label="更多操作" groups={[[{ label: '全部重新生成', icon: RotateCw, run: () => void generate(true) }]]} />}
          </div>
        </header>
        {working && <LiveLine>{progress} <button type="button" className="link" onClick={cancel}>取消</button></LiveLine>}
        {!working && data.status === 'failed' && !cancelled && (
          <p className="live">上次更新没有完成：{data.error_message ?? '请重试'} <button type="button" className="link" disabled={starting} onClick={() => void generate()}>再试一次</button></p>
        )}
        {!working && note && (data.status !== 'failed' || cancelled) && (
          <p className="live">{note}<span aria-hidden> · </span><button type="button" className="link" disabled={starting} onClick={() => void generate()}>更新汇总</button></p>
        )}
        <div className="wt">
          <div className="r h" aria-hidden><div /><div>核心知识点</div><div>考点与老师强调</div></div>
          {page.rows.map((row) => {
            const to = weekTo(row.week)
            const head = <><span className="wno">第 {row.week} 周</span><b>{row.note && !row.points ? '录音不完整' : row.title}{to && <Icon of={ChevronRight} small />}</b></>
            return (
              <section key={row.week} className="r" aria-label={`第 ${row.week} 周`}>
                <div>{to ? <Go className="rw" to={to}>{head}</Go> : <div className="rw">{head}</div>}</div>
                {row.points || row.stresses
                  ? <>
                      <div><span className="lab">核心知识点</span><Markdown text={row.points} weekTo={weekTo} /></div>
                      <div><span className="lab">考点与老师强调</span><Markdown text={row.stresses} weekTo={weekTo} /></div>
                    </>
                  : <div className="gap"><Markdown text={row.note} weekTo={weekTo} /></div>}
              </section>
            )
          })}
        </div>
        {page.review && (
          <section className="line" aria-labelledby="line">
            <h2 id="line">期末复习主线</h2>
            <Markdown text={page.review} weekTo={weekTo} />
          </section>
        )}
        <Checks items={data.warnings.filter(({ code }) => code !== 'incomplete_transcript')} />
      </article>
    </main>
  )
}
