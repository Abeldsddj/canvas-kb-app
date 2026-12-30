import { Upload } from 'lucide-react'
import { useRef, useState, type DragEvent, type ReactNode } from 'react'
import { api } from '../api/client'
import { errorMessage } from '../api/http'
import type { SourceKind } from '../api/types'
import { extOf, UPLOAD_KINDS } from '../lib/materials'
import { Icon, useToast } from './ui'

const FORMATS = Object.keys(UPLOAD_KINDS)
const accept = (kind?: SourceKind) =>
  // 作业附件与课件支持同样的格式。
  FORMATS.filter((ext) => !kind || UPLOAD_KINDS[ext] === (kind === 'task' ? 'slide' : kind)).map((ext) => `.${ext}`).join(',')

type Target = { week: number | null } | { assignmentId: number }

/** 放文件进来：拖入或挑选，逐个上传，放完说一声。返回的 picker 要放进页面里。 */
export function useUploads(courseId: number, onUploaded: () => void) {
  const toast = useToast()
  const input = useRef<HTMLInputElement>(null)
  const target = useRef<Target>({ week: null })
  const [busy, setBusy] = useState(0)

  const add = async (files: File[], where: Target) => {
    const task = 'assignmentId' in where
    const accepted = files.flatMap((file) => {
      const known = UPLOAD_KINDS[extOf(file.name)]
      const kind: SourceKind | undefined = task ? (known === 'slide' ? 'task' : undefined) : known
      return kind ? [{ file, kind }] : []
    })
    if (accepted.length < files.length) {
      toast(task ? '作业说明请用 PDF、PPTX、DOCX 或 HTML' : '课件用 PDF、PPTX、DOCX、HTML，字幕用 VTT、SRT、TXT', { bad: true })
    }
    if (accepted.length === 0) return
    setBusy((count) => count + accepted.length)
    // 逐个上传，避免几个大文件同时占满本机服务。
    let done = 0
    const failed: string[] = []
    for (const { file, kind } of accepted) {
      try {
        await api.uploadSource(task
          ? { file, kind, course_id: courseId, assignment_id: where.assignmentId }
          : { file, kind, course_id: courseId, week: where.week })
        done++
        onUploaded()
      } catch (error) {
        failed.push(`${file.name}：${errorMessage(error)}`)
      } finally {
        setBusy((count) => count - 1)
      }
    }
    if (failed.length > 0) toast(failed.join('；'), { bad: true })
    else if (task) toast('作业说明放好了')
    else toast(where.week === null ? `放好了 ${done} 份文件` : `放好了 ${done} 份，在第 ${where.week} 周`)
  }

  const pick = (where: Target, kind?: SourceKind) => {
    target.current = where
    if (!input.current) return
    input.current.accept = accept(kind)
    input.current.click()
  }

  const picker = (
    <input ref={input} type="file" multiple hidden aria-label="选择文件" onChange={(event) => {
      void add([...(event.target.files ?? [])], target.current)
      event.target.value = ''
    }} />
  )
  return { add, pick, picker, busy }
}

/** 整块区域都能接住文件；拖入时才出现提示。 */
export function DropZone({ label, onFiles, children }: { label: string; onFiles: (files: File[]) => void; children: ReactNode }) {
  const [over, setOver] = useState(false)
  const depth = useRef(0)
  const hasFiles = (event: DragEvent) => event.dataTransfer.types.includes('Files')
  return (
    <div className="drop"
      onDragEnter={(event) => {
        if (!hasFiles(event)) return
        depth.current++
        setOver(true)
      }}
      onDragLeave={(event) => {
        if (!hasFiles(event)) return
        depth.current = Math.max(0, depth.current - 1)
        if (depth.current === 0) setOver(false)
      }}
      onDrop={(event) => {
        depth.current = 0
        setOver(false)
        const files = [...event.dataTransfer.files]
        if (files.length > 0) onFiles(files)
      }}>
      {children}
      {over && <div className="drop-hint"><span><Icon of={Upload} />{label}</span></div>}
    </div>
  )
}
