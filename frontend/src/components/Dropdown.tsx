import { useEffect, useRef, useState } from 'react'

/** Випадаючий список у стилі макета: кнопка з шевроном і спливаюча панель. */
export function Dropdown({ label, value, options, disabled, onPick, width = 170 }: {
  label: string
  value: string
  options: { id: string; label: string }[]
  disabled?: boolean
  onPick: (id: string) => void
  width?: number
}) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [open])

  return (
    <div ref={box} style={{ position: 'relative' }}>
      <div className="setting-row">
        {label}
        <button type="button" disabled={disabled} onClick={() => setOpen((o) => !o)}
                style={{
                  display: 'flex', alignItems: 'center', gap: 10, justifyContent: 'space-between',
                  border: `1px solid ${open ? 'var(--bat)' : 'rgba(255,255,255,0.08)'}`,
                  background: 'var(--well)', color: disabled ? 'var(--ink-4)' : 'var(--ink)',
                  cursor: disabled ? 'default' : 'pointer', padding: '8px 12px',
                  borderRadius: 10, fontSize: 14, minWidth: width,
                }}>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{value}</span>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--ink-3)" strokeWidth="2.5"
               strokeLinecap="round" strokeLinejoin="round"
               style={{ transform: open ? 'rotate(180deg)' : 'none', transition: 'transform .15s', flex: 'none' }}>
            <path d="m6 9 6 6 6-6" />
          </svg>
        </button>
      </div>
      {open && (
        <div className="pop" style={{ right: 8, top: 'calc(100% + 6px)', minWidth: 220 }}>
          {options.map((o) => (
            <button key={o.id} data-active={o.label === value}
                    onClick={() => { onPick(o.id); setOpen(false) }}>
              <span>{o.label}</span>
              <span style={{ color: 'var(--bat-bright)' }}>{o.label === value ? '✓' : ''}</span>
            </button>
          ))}
          {!options.length && <div className="hint" style={{ padding: '8px 10px' }}>порожньо</div>}
        </div>
      )}
    </div>
  )
}
