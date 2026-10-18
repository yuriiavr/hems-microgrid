import { useState } from 'react'
import type { HistoryPoint } from '../api'
import { hhmm } from '../format'

const W = 1000, H = 240

export type Series = { key: keyof HistoryPoint; label: string; color: string }

type Band = { left: string; width: string }

const path = (data: HistoryPoint[], key: Series['key'], y: (v: number) => number) =>
  data.map((p, i) => {
    const v = p[key] as number | null
    return `${i ? 'L' : 'M'}${((i / Math.max(1, data.length - 1)) * W).toFixed(1)} ${y(v ?? 0).toFixed(1)}`
  }).join(' ')

/** Проміжки без мережі — підсвічуємо, бо саме вони пояснюють форму кривих. */
function outageBands(data: HistoryPoint[]): Band[] {
  const bands: Band[] = []
  let from: number | null = null
  data.forEach((p, i) => {
    const down = (p.grid_v ?? 999) < 150
    if (down && from === null) from = i
    if (!down && from !== null) {
      bands.push({ left: `${(from / (data.length - 1)) * 100}%`, width: `${((i - from) / (data.length - 1)) * 100}%` })
      from = null
    }
  })
  if (from !== null) bands.push({ left: `${(from / (data.length - 1)) * 100}%`, width: `${((data.length - 1 - from) / (data.length - 1)) * 100}%` })
  return bands
}

/** Крок сітки, кратний 1·2·5 — щоб підписи осі лишались круглими числами. */
function niceStep(span: number): number {
  const raw = Math.max(span, 1) / 6
  const mag = 10 ** Math.floor(Math.log10(raw))
  return [1, 2, 5, 10].find((m) => raw <= m * mag)! * mag
}

export function TimeChart({ data, series, min, max, fixed, unit, reference, shadeOutages }: {
  data: HistoryPoint[]
  series: Series[]
  /** Бажані межі. Якщо дані виходять за них — шкала розсувається, а не обрізає піки. */
  min: number
  max: number
  fixed?: boolean
  unit: string
  reference?: { value: number; label: string }
  shadeOutages?: boolean
}) {
  const [hover, setHover] = useState<number | null>(null)
  if (data.length < 2) return <div className="empty" style={{ height: 230, display: 'grid', placeItems: 'center' }}>Даних ще мало</div>

  const values = series.flatMap((sr) => data.map((p) => p[sr.key] as number | null))
    .filter((v): v is number => v !== null && Number.isFinite(v))
  let lo = min, hi = max
  if (!fixed && values.length) {
    const dataLo = Math.min(...values), dataHi = Math.max(...values)
    const step = niceStep(dataHi - Math.min(dataLo, min))
    // Межі розсуваємо лише в той бік, куди дані справді вийшли, щоб не з'являлась
    // порожня смуга під нулем, коли розряду не було.
    if (dataLo < lo) lo = Math.floor(dataLo / step) * step
    if (dataHi > hi) hi = Math.ceil(dataHi / step) * step
  }
  const step = niceStep(hi - lo)
  const ticks: number[] = fixed
    ? [max, max * 0.75, max * 0.5, max * 0.25, min]
    : []
  if (!fixed) for (let v = hi; v >= lo - 1e-9; v -= step) ticks.push(v)

  const y = (v: number) => H - ((v - lo) / (hi - lo)) * H
  const pct = (v: number) => `${(((hi - v) / (hi - lo)) * 100).toFixed(2)}%`
  const n = data.length - 1
  const xTicks = [0, 1, 2, 3, 4, 5, 6].map((k) => Math.round((k / 6) * n))
  const p = hover === null ? null : data[hover]
  const frac = hover === null ? 0 : hover / n

  return (
    <div style={{ position: 'relative', height: 230, marginLeft: 40 }}>
      {ticks.map((t) => (
        <div key={t} style={{ position: 'absolute', left: 0, right: 0, top: pct(t), borderTop: '1px solid var(--grid)' }}>
          <span className="mono" style={{ position: 'absolute', right: 'calc(100% + 8px)', top: -7, fontSize: 10, color: 'var(--ink-4)' }}>{t}</span>
        </div>
      ))}
      {reference && (
        <div style={{ position: 'absolute', left: 0, right: 0, top: pct(reference.value), borderTop: '1px dashed rgba(255,255,255,0.35)' }}>
          <span style={{ position: 'absolute', right: 0, top: -16, fontSize: 11, color: 'var(--ink-3)' }}>{reference.label}</span>
        </div>
      )}
      {shadeOutages && outageBands(data).map((b, i) => (
        <div key={i} style={{
          position: 'absolute', top: 0, bottom: 0, left: b.left, width: b.width,
          background: 'rgba(208,59,59,0.08)',
          borderLeft: '1px dashed rgba(208,59,59,0.4)', borderRight: '1px dashed rgba(208,59,59,0.4)',
        }} />
      ))}

      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none"
           style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', overflow: 'hidden' }}>
        {series.length === 1 && (
          <>
            <defs>
              <linearGradient id="areaFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor={series[0].color} stopOpacity="0.35" />
                <stop offset="1" stopColor={series[0].color} stopOpacity="0" />
              </linearGradient>
            </defs>
            <path d={`${path(data, series[0].key, y)} L${W} ${H} L0 ${H} Z`} fill="url(#areaFill)" />
          </>
        )}
        {series.map((s) => (
          <path key={String(s.key)} d={path(data, s.key, y)} fill="none" stroke={s.color}
                strokeWidth={series.length === 1 ? 2.5 : 2} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
        ))}
      </svg>

      {xTicks.map((i) => (
        <span key={i} className="mono" style={{
          position: 'absolute', top: 'calc(100% + 8px)', left: `${(i / n) * 100}%`,
          transform: 'translateX(-50%)', fontSize: 10, color: 'var(--ink-4)',
        }}>{hhmm(data[i].ts)}</span>
      ))}

      <div
        onMouseMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect()
          setHover(Math.max(0, Math.min(n, Math.round(((e.clientX - r.left) / r.width) * n))))
        }}
        onMouseLeave={() => setHover(null)}
        style={{ position: 'absolute', inset: 0, cursor: 'crosshair', zIndex: 4 }}
      />

      {p && (
        <>
          <div style={{ position: 'absolute', top: 0, bottom: 0, left: `${frac * 100}%`, width: 1, background: 'rgba(255,255,255,0.35)', pointerEvents: 'none' }} />
          {series.map((s) => (
            <div key={String(s.key)} style={{
              position: 'absolute', left: `${frac * 100}%`, top: pct((p[s.key] as number) ?? 0),
              width: 10, height: 10, margin: '-5px 0 0 -5px', borderRadius: '50%',
              background: s.color, border: '2px solid var(--card)', boxShadow: `0 0 8px ${s.color}`, pointerEvents: 'none',
            }} />
          ))}
          <div style={{
            position: 'absolute', top: 8, left: `${frac * 100}%`,
            transform: frac > 0.7 ? 'translateX(calc(-100% - 14px))' : 'translateX(14px)',
            minWidth: 150, padding: '10px 12px', borderRadius: 12,
            background: 'rgba(30,30,28,0.96)', border: '1px solid rgba(255,255,255,0.1)',
            boxShadow: '0 12px 30px rgba(0,0,0,0.5)', pointerEvents: 'none', zIndex: 5,
          }}>
            <div className="mono" style={{ fontSize: 11, color: 'var(--ink-3)', marginBottom: 6 }}>{hhmm(p.ts)}</div>
            {series.map((s) => (
              <div key={String(s.key)} style={{ display: 'flex', justifyContent: 'space-between', gap: 14, fontSize: 12, padding: '2px 0' }}>
                <span style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--ink-2)' }}>
                  <i style={{ width: 8, height: 8, borderRadius: 2, background: s.color }} />{s.label}
                </span>
                <b className="mono" style={{ fontWeight: 600 }}>{Math.round((p[s.key] as number) ?? 0)} {unit}</b>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
