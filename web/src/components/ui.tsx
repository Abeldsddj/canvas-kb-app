import { CircleAlert, Ellipsis, LoaderCircle, X, type LucideIcon } from 'lucide-react'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type CSSProperties,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from 'react'
import { createPortal, flushSync } from 'react-dom'
import { Link, useNavigate, type LinkProps } from 'react-router-dom'

export function Icon({ of: Glyph, small }: { of: LucideIcon; small?: boolean }) {
  return <Glyph size={small ? 15 : 18} strokeWidth={1.7} aria-hidden />
}

/* ---------- 链接：只有打开一门课时，颜色才接着走 ---------- */

const still = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

/**
 * 与 Link 相同。band：点的是首页课程卡，色块会收进课程页顶栏课号旁的那个色点。
 * 换周、换段、换分区一天要点几十次，一律立刻到，不加过渡。
 */
export function Go({ band, onClick, ...props }: LinkProps & { band?: boolean }) {
  const navigate = useNavigate()
  const go = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event)
    const plain = event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
    if (!band || event.defaultPrevented || !plain || !document.startViewTransition || still()) return
    event.preventDefault()
    const block = event.currentTarget.closest('.card')?.querySelector<HTMLElement>('.band')
    if (block) block.style.viewTransitionName = 'band'
    document.startViewTransition(() => {
      if (block) block.style.viewTransitionName = ''
      flushSync(() => void navigate(props.to, { replace: props.replace }))
    })
  }
  return <Link {...props} onClick={go} />
}

/* ---------- 分段控制器 ---------- */

/** 各段等宽，选中块按段数平移，不用量尺寸；中途改主意也能从当前位置折返。short 是窄屏上只留的后半截。 */
export function Segments({ label, className, items }: { label: string; className: string; items: { to: string; label: string; short?: string; on: boolean }[] }) {
  const at = items.findIndex(({ on }) => on)
  return (
    <nav className={`${className} ${at < 0 ? 'unset' : ''}`.trim()} aria-label={label} style={{ '--n': items.length, '--i': Math.max(0, at) } as CSSProperties}>
      {items.map((item) => (
        <Go key={item.label} to={item.to} aria-current={item.on ? 'page' : undefined}><span>
          {item.short && <i className="wide">{item.label.slice(0, -item.short.length)}</i>}{item.short ?? item.label}
        </span></Go>
      ))}
    </nav>
  )
}

/* ---------- 按钮 ---------- */

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { look?: 'plain' | 'main' | 'tint' | 'bare'; busy?: boolean }

export function Button({ look = 'plain', busy = false, disabled, className = '', children, type = 'button', ...props }: ButtonProps) {
  return (
    <button {...props} type={type} disabled={disabled || busy} aria-busy={busy || undefined}
      className={`btn ${look === 'plain' ? '' : look} ${className}`.trim()}>
      {busy && <LoaderCircle size={14} className="turn" aria-hidden />}
      {children}
    </button>
  )
}

export function IconButton({ label, children, className = '', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button {...props} type="button" aria-label={label} title={props.title ?? label} className={`icon-btn ${className}`.trim()}>
      {children}
    </button>
  )
}

export function Switch({ on, label, busy, onChange }: { on: boolean; label: string; busy?: boolean; onChange: (on: boolean) => void }) {
  return <button type="button" role="switch" className="sw" aria-checked={on} aria-label={label} disabled={busy} onClick={() => onChange(!on)} />
}

/* ---------- 空状态 ---------- */

/** 一句话说清现在怎么了；live 表示正在进行。 */
export function Calm({ title, text, live, children }: { title: string; text?: ReactNode; live?: boolean; children?: ReactNode }) {
  return (
    <div className="calm" role={live ? 'status' : undefined}>
      {live && <i className="breath" />}
      <h2>{title}</h2>
      {text && <p>{text}</p>}
      {children}
    </div>
  )
}

export function LiveLine({ children }: { children: ReactNode }) {
  return (
    <p className="live" role="status">
      <i className="breath" />
      <span>{children}</span>
    </p>
  )
}

/** 本机读取通常一眨眼就完成，过一会儿还没好才出现。 */
export function Loading() {
  return <div className="loading" role="status"><i className="breath" /><span className="sr">正在读取</span></div>
}

export function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <Calm title="没有读取成功" text={message}>
      <Button onClick={onRetry}>再试一次</Button>
    </Calm>
  )
}

/* ---------- 浮层 ---------- */

interface PopoverProps {
  label: string
  /** 触发按钮的内容 */
  trigger: ReactNode
  triggerClass: string
  triggerLabel?: string
  className: string
  role: 'menu' | 'dialog'
  /** 与按钮右侧对齐 */
  right?: boolean
  /** 方向键上下一次走几格 */
  step?: number
  children: (close: () => void) => ReactNode
}

/** 面板放到页面最外层：不受顶栏和卡片裁切，玻璃也只取一次背景，不会叠在另一层玻璃里。 */
export function Popover({ label, trigger, triggerClass, triggerLabel, className, role, right, step = 1, children }: PopoverProps) {
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const close = useCallback(() => setOpen(false), [])

  const place = useCallback(() => {
    const box = panel.current
    if (!box || !button.current) return
    const from = button.current.getBoundingClientRect()
    const x = Math.max(12, Math.min(right ? from.right - box.offsetWidth : from.left, window.innerWidth - box.offsetWidth - 12))
    const below = from.bottom + 8
    const up = below + box.offsetHeight > window.innerHeight - 10
    const y = up ? Math.max(10, from.top - box.offsetHeight - 8) : below
    box.style.left = `${x}px`
    box.style.top = `${y}px`
    // 从按钮所在的那一角长出来
    box.style.transformOrigin = `${from.left + from.width / 2 - x}px ${up ? '100%' : '0'}`
  }, [right])

  useLayoutEffect(() => {
    const box = panel.current
    if (!open || !box) return
    place()
    ;(box.querySelector<HTMLElement>('[aria-current]') ?? box.querySelector<HTMLElement>('a,button'))?.focus({ preventScroll: true })
    // 窗口变窄时跟着按钮走，不留在屏幕外面
    window.addEventListener('resize', place)
    return () => window.removeEventListener('resize', place)
  }, [open, place])

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      close()
      button.current?.focus()
      return
    }
    const items = [...panel.current!.querySelectorAll<HTMLElement>('a,button')]
    const at = items.indexOf(document.activeElement as HTMLElement)
    const move = { ArrowDown: step, ArrowUp: -step, ArrowRight: 1, ArrowLeft: -1 }[event.key]
    if (event.key === 'Tab') {
      event.preventDefault()
      items[(at + (event.shiftKey ? -1 : 1) + items.length) % items.length]?.focus()
    } else if (move) {
      event.preventDefault()
      items[Math.max(0, Math.min(items.length - 1, at + move))]?.focus()
    }
  }

  return (
    <>
      <button ref={button} type="button" className={triggerClass} aria-haspopup={role} aria-expanded={open}
        aria-label={triggerLabel} title={triggerLabel} onClick={() => setOpen(!open)}>
        {trigger}
      </button>
      {open && createPortal(
        <div className="layer" data-tone={button.current?.closest<HTMLElement>('[data-tone]')?.dataset.tone}>
          <div className={`scrim ${role === 'dialog' ? 'dim' : ''}`} onClick={close} />
          <div ref={panel} className={`pop glass ${className}`} role={role} aria-label={label} onKeyDown={onKeyDown}>
            {children(close)}
          </div>
        </div>,
        document.body,
      )}
    </>
  )
}

export interface MenuItem {
  label: string
  icon: LucideIcon
  run: () => void
}

/** 「⋯」：一组相关操作写在一起，组与组之间一条细线。空组不占位。 */
export function MoreMenu({ label, groups, className = '' }: { label: string; groups: MenuItem[][]; className?: string }) {
  const filled = groups.filter((group) => group.length > 0)
  if (filled.length === 0) return null
  return (
    <Popover label={label} role="menu" right className="menu" triggerClass={`icon-btn ${className}`.trim()} triggerLabel={label} trigger={<Icon of={Ellipsis} />}>
      {(close) => filled.map((group, index) => (
        <div key={index} role="group">
          {index > 0 && <hr />}
          {group.map(({ label: text, icon, run }) => (
            <button key={text} type="button" role="menuitem" onClick={() => {
              close()
              run()
            }}>
              <Icon of={icon} small />
              {text}
            </button>
          ))}
        </div>
      ))}
    </Popover>
  )
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const box = useRef<HTMLDialogElement>(null)
  const heading = useId()
  const shut = useRef(onClose)
  shut.current = onClose

  useEffect(() => {
    const dialog = box.current!
    const before = document.activeElement as HTMLElement | null
    dialog.showModal()
    return () => {
      dialog.close()
      before?.focus?.({ preventScroll: true })
    }
  }, [])

  return (
    <dialog ref={box} className="box glass" aria-labelledby={heading}
      onCancel={(event) => {
        event.preventDefault()
        shut.current()
      }}
      onMouseDown={(event) => {
        if (event.target === box.current) shut.current()
      }}>
      <div className="box-in">
        <header>
          <h2 id={heading}>{title}</h2>
          <IconButton label="关闭" onClick={onClose}><Icon of={X} /></IconButton>
        </header>
        {children}
      </div>
    </dialog>
  )
}

/* ---------- 表单 ---------- */

interface FieldInput {
  id: string
  'aria-describedby': string | undefined
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (props: FieldInput) => ReactNode }) {
  const id = useId()
  return (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      {children({ id, 'aria-describedby': hint ? `${id}-hint` : undefined })}
      {hint && <p id={`${id}-hint`} className="sub">{hint}</p>}
    </div>
  )
}

/* ---------- 轻提示 ---------- */

interface ToastOptions {
  bad?: boolean
  action?: { label: string; run: () => void }
}
type Toast = (text: string, options?: ToastOptions) => void

const ToastContext = createContext<Toast | null>(null)

export function ToastProvider({ children }: { children: ReactNode }) {
  const [current, setCurrent] = useState<{ key: number; text: string; options: ToastOptions; leaving?: boolean } | null>(null)
  const next = useRef(0)

  const toast = useCallback<Toast>((text, options = {}) => setCurrent({ key: next.current++, text, options }), [])

  // 到时间先原路退下，再移走；这期间来了新的一条，就直接换成新的。
  useEffect(() => {
    if (!current) return
    const { bad, action } = current.options
    const stay = current.leaving ? 200 : action ? 9000 : bad ? 6000 : 2800
    const timer = window.setTimeout(() => setCurrent(current.leaving ? null : { ...current, leaving: true }), stay)
    return () => window.clearTimeout(timer)
  }, [current])

  const view = useMemo(() => current && (
    <div key={current.key} className={`toast glass ${current.options.bad ? 'is-bad' : ''} ${current.leaving ? 'leaving' : ''}`.trim()} role={current.options.bad ? 'alert' : 'status'}>
      {current.options.bad && <Icon of={CircleAlert} />}
      <span>{current.text}</span>
      {current.options.action && (
        <button type="button" onClick={() => {
          setCurrent(null)
          current.options.action!.run()
        }}>
          {current.options.action.label}
        </button>
      )}
    </div>
  ), [current])

  return (
    <ToastContext value={toast}>
      {children}
      {view}
    </ToastContext>
  )
}

export function useToast(): Toast {
  const value = useContext(ToastContext)
  if (!value) throw new Error('ToastProvider 缺失')
  return value
}
