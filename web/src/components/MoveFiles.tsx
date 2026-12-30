import { useState } from 'react'
import { api } from '../api/client'
import { errorMessage } from '../api/http'
import type { SourceSummary } from '../api/types'
import { useOpenFile } from '../lib/actions'
import { useCourse } from '../lib/course'
import { displayName, markOf } from '../lib/materials'
import { weekCount } from '../lib/study'
import { Dialog, useToast } from './ui'

/** 放错周的文件在这里挪；不想用来写文档的也在这里取消勾选。 */
export function MoveFiles({ title, sources, week, onClose }: { title: string; sources: SourceSummary[]; week: number | null; onClose: () => void }) {
  const { data, reload } = useCourse()
  const toast = useToast()
  const openFile = useOpenFile()
  const [busy, setBusy] = useState<number | null>(null)

  const save = async (item: SourceSummary, patch: { week?: number | null; excluded?: boolean }, done: string) => {
    setBusy(item.id)
    try {
      await api.patchSource(item.id, patch)
      reload()
      toast(done)
    } catch (error) {
      toast(errorMessage(error), { bad: true })
    } finally {
      setBusy(null)
    }
  }
  return (
    <Dialog title={title} onClose={onClose}>
      {sources.length === 0 ? <p className="sub">这里已经没有文件了。</p> : (
        <ul className="move">
          {sources.map((item) => {
            const name = displayName(item)
            return (
              <li key={item.id}>
                <button type="button" className="fn" title="打开文件" onClick={() => void openFile(item)}>
                  <span className="ext s">{markOf(item)}</span><span>{name}</span>
                </button>
                <div className="set-week">
                  <select className="field" aria-label={`${name} 放在第几周`} value={week ?? ''} disabled={busy === item.id}
                    onChange={({ target: { value } }) => {
                      const next = value === '' ? null : Number(value)
                      void save(item, { week: next }, next === null ? `${name} 放到了课程资料` : `${name} 移到了第 ${next} 周`)
                    }}>
                    <option value="">{week === null ? '不分周' : '不分周（课程资料）'}</option>
                    {Array.from({ length: weekCount(data.weeks) }, (_, index) => <option key={index} value={index + 1}>第 {index + 1} 周</option>)}
                  </select>
                  {week !== null && (
                    <label className="use">
                      <input type="checkbox" checked={!item.excluded} disabled={busy === item.id}
                        onChange={({ target: { checked } }) => void save(item, { excluded: !checked }, checked ? `写文档时会用到 ${name}` : `写文档时不再用 ${name}`)} />
                      用来写文档
                    </label>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </Dialog>
  )
}
