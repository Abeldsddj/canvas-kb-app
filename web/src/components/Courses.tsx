import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { errorMessage } from '../api/http'
import type { Course } from '../api/types'
import { useApp } from '../lib/app'
import { Button, Dialog, Field, Switch, useToast } from './ui'

/** 第一次识别到很多门课时，先勾选这学期的再下载。 */
export function CoursePicker({ courses, busy, onSync }: { courses: Course[]; busy: boolean; onSync: (ids: number[]) => void }) {
  const [selected, setSelected] = useState<number[]>([])
  const ids = courses.map(({ id }) => id)
  const checked = ids.filter((id) => selected.includes(id))
  const all = checked.length === courses.length
  return (
    <fieldset disabled={busy} className="picker group">
      <legend>这学期上哪几门课？</legend>
      <p className="sub">只下载勾选的课，以后可以在设置里改。</p>
      <ul>
        {courses.map(({ id, code, name }) => (
          <li key={id}>
            <label>
              <input type="checkbox" checked={checked.includes(id)}
                onChange={(event) => setSelected(event.target.checked ? [...checked, id] : checked.filter((item) => item !== id))} />
              <span><b>{code}</b> {name !== code && name}</span>
            </label>
          </li>
        ))}
      </ul>
      <div className="acts">
        <Button look="main" busy={busy} disabled={checked.length === 0} onClick={() => onSync(checked)}>
          {checked.length > 0 ? `同步这 ${checked.length} 门` : '同步'}
        </Button>
        <Button look="bare" onClick={() => setSelected(all ? [] : ids)}>{all ? '都不选' : '全选'}</Button>
      </div>
    </fieldset>
  )
}

/** 设置里的「我的课程」：开着的才同步，也才出现在首页。 */
export function CourseSwitches() {
  const { courses, overview, toneOf } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState<number | null>(null)
  const [creating, setCreating] = useState(false)
  const list = courses.data ?? []

  const toggle = async (course: Course, active: boolean) => {
    setBusy(course.id)
    try {
      await api.patchCourse(course.id, { active })
      courses.set((all) => all.map((item) => (item.id === course.id ? { ...item, active } : item)))
      overview.reload()
    } catch (error) {
      toast(errorMessage(error), { bad: true })
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className="mine">
      {list.length > 0 && (
        <ul className="group rows">
          {list.map((course) => (
            <li key={course.id} className="row" data-tone={toneOf(course.id)}>
              <span><i className="chip" /><b>{course.code}</b>{course.name !== course.code && <span className="nm">{course.name}</span>}</span>
              <Switch on={course.active} busy={busy === course.id} label={`${course.code} 参与同步`} onChange={(on) => void toggle(course, on)} />
            </li>
          ))}
        </ul>
      )}
      <button type="button" className="link quiet" onClick={() => setCreating(true)}>手动新建一门课</button>
      {creating && <CreateCourse onClose={() => setCreating(false)} />}
    </div>
  )
}

export function CreateCourse({ onClose }: { onClose: () => void }) {
  const { courses, overview } = useApp()
  const navigate = useNavigate()
  const [code, setCode] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return (
    <Dialog title="新建课程" onClose={onClose}>
      <form className="stack" onSubmit={async (event) => {
        event.preventDefault()
        setBusy(true)
        setError(null)
        try {
          const course = await api.createCourse({ code: code.trim(), name: name.trim() })
          courses.reload()
          overview.reload()
          onClose()
          navigate(`/courses/${course.id}/week/1/slides`)
        } catch (cause) {
          setError(errorMessage(cause))
          setBusy(false)
        }
      }}>
        <Field label="课程代码">
          {(props) => <input {...props} className="field" autoFocus autoComplete="off" placeholder="例如 CS101" value={code} onChange={(event) => setCode(event.target.value)} />}
        </Field>
        <Field label="课程名称">
          {(props) => <input {...props} className="field" autoComplete="off" placeholder="例如 数据结构与算法" value={name} onChange={(event) => setName(event.target.value)} />}
        </Field>
        {error && <p role="alert" className="bad">{error}</p>}
        <div className="acts">
          <Button type="submit" look="main" busy={busy} disabled={!code.trim() || !name.trim()}>新建</Button>
          <Button look="bare" onClick={onClose}>取消</Button>
        </div>
      </form>
    </Dialog>
  )
}
