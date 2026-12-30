import { useState } from 'react'
import type { CourseModuleGroup } from '../api/types'
import { MoveFiles } from '../components/MoveFiles'
import { Button, Calm } from '../components/ui'
import { DropZone, useUploads } from '../components/uploads'
import { useOpenFile } from '../lib/actions'
import { useCourse, useTop } from '../lib/course'
import { canOpen, displayName, markOf } from '../lib/materials'

/** 不属于某一周的文件，按 Canvas 原来的模块排好，未归类的垫底。 */
export function FilesPage() {
  const { course, data, reload } = useCourse()
  const openFile = useOpenFile()
  const uploads = useUploads(course.id, reload)
  const [moving, setMoving] = useState<string | null>(null)
  useTop(`${course.code} 课程资料`)
  const last = ({ kind }: CourseModuleGroup) => (kind === 'unsorted' ? 1 : 0)
  const groups = [...data.module_groups].sort((a, b) => last(a) - last(b))
  const target = groups.find(({ key }) => key === moving)

  return (
    <DropZone label="放进课程资料" onFiles={(files) => void uploads.add(files, { week: null })}>
      {groups.length === 0
        ? <Calm title="还没有课程资料" text="大纲、样卷这类不属于某一周的文件，会出现在这里。">
            <Button busy={uploads.busy > 0} onClick={() => uploads.pick({ week: null })}>自己放文件进来</Button>
          </Calm>
        : (
          <main className="wrap mods">
            {groups.map(({ key, name, sources }) => (
              <section key={key} aria-label={name}>
                <h2>{name}<button type="button" className="link quiet" onClick={() => setMoving(key)}>放到某一周</button></h2>
                <ul className="mfiles group">
                  {sources.map((item) => (
                    <li key={item.id}>
                      <button type="button" className={canOpen(item) ? '' : 'off'} title={canOpen(item) ? item.title : `${item.title}（请在课程文件夹里打开）`} onClick={() => void openFile(item)}>
                        <span className="ext">{markOf(item)}</span>
                        <span className="fn">{displayName(item)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </main>
        )}
      {uploads.picker}
      {moving !== null && <MoveFiles title={target?.name ?? '课程资料'} sources={target?.sources ?? []} week={null} onClose={() => setMoving(null)} />}
    </DropZone>
  )
}
