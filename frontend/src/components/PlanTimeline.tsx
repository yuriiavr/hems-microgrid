import { useState } from 'react'
import type { PlanLimits, PlanStep } from '../api'
import { hhmm } from '../format'

const W = 1000, H = 190

/** Режим виходу інвертора — кольором, бо назви SBU/UTI/SOL власнику не кажуть нічого. */
export const MODE: Record<string, { label: string; color: string; hint: string }> = {
  SBU: { label: 'з батареї', color: 'var(--bat)', hint: 'дім живиться з АКБ, мережа — як резерв' },
  UTI: { label: 'з мережі', color: 'var(--grid-c)', hint: 'дім живиться з мережі, АКБ не чіпаємо' },
  SOL: { label: 'із сонця', color: 'var(--pv)', hint: 'спершу сонце, брак добирається з мережі' },
}

type Band = { from: number; to: number }

/** Суміжні кроки з однаковою ознакою — в одну смугу. */
function bands(steps: PlanStep[], hit: (s: PlanStep) => boolean): Band[] {
  const out: Band[] = []
  let from: number | null = null
  steps.forEach((s, i) => {
    if (hit(s) && from === null) from = i
    if (!hit(s) && from !== null) { out.push({ from, to: i }); from = null }
  })
  if (from !== null) out.push({ from, to: steps.length })
  return out
}

/** Запланований розряд за календарну добу, в циклах батареї.
 *
 * Ділиться на дві частини, бо вони означають різне. Під відключенням розряд
 * вимушений: батарея живить дім. Поки мережа є — це рішення агента, і саме
 * воно має триматися в межах. Доба з 16 годинами темряви інакше виглядала б
 * порушенням межі, хоча система робила рівно те, заради чого її ставили.
 *
 * Крок беремо з самого горизонту, а не з налаштувань: план уже прийшов із
 * сервера зі своєю сіткою, і друге джерело цього числа могло б із ним розійтися.
 */
export function cyclesPerDay(steps: PlanStep[], limits: PlanLimits) {
  if (steps.length < 2) return []
  const hours = (new Date(steps[1].t).getTime() - new Date(steps[0].t).getTime()) / 3_600_000
  const byDay = new Map<string, { onGrid: number; outage: number; outageHours: number }>()
  for (const s of steps) {
    const day = s.t.slice(0, 10)
    const d = byDay.get(day) ?? { onGrid: 0, outage: 0, outageHours: 0 }
    if (s.grid_ok) d.onGrid += s.discharge_kw * hours
    else { d.outage += s.discharge_kw * hours; d.outageHours += hours }
    byDay.set(day, d)
  }
  return [...byDay.entries()].map(([day, d]) => ({
    day,
    onGrid: d.onGrid / limits.capacity_kwh,
    outage: d.outage / limits.capacity_kwh,
    outageHours: d.outageHours,
  }))
}

/** Горизонт плану: заряд, режими й вікна без мережі на одній шкалі часу.
 *
 * Окремий графік, а не `TimeChart`: той малює минуле за однією величиною, а тут
 * майбутнє, де головне — не крива, а збіг трьох речей. Видно має бути саме те,
 * що план **встигає зарядити батарею до вікна відключення**, і що в цей час
 * інвертор переходить на мережу.
 */
export function PlanTimeline({ steps, limits }: { steps: PlanStep[]; limits: PlanLimits }) {
  const [hover, setHover] = useState<number | null>(null)
  if (steps.length < 2) return <div className="empty" style={{ height: 230, display: 'grid', placeItems: 'center' }}>Плану ще немає</div>

  const n = steps.length - 1
  const x = (i: number) => (i / n) * W
  const y = (pct: number) => H - (pct / 100) * H
  const left = (i: number) => `${(i / n) * 100}%`
  const width = (b: Band) => `${((b.to - b.from) / n) * 100}%`
  const soc = steps.map((s, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(s.soc_pct).toFixed(1)}`).join(' ')
  const maxCharge = Math.max(0.1, ...steps.map((s) => s.grid_charge_kw))
  const p = hover === null ? null : steps[hover]
  const frac = hover === null ? 0 : hover / n
  const hourTicks = steps
    .map((s, i) => ({ i, d: new Date(s.t) }))
    .filter(({ d }) => d.getMinutes() === 0 && d.getHours() % 6 === 0)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div style={{ position: 'relative', height: 190, marginLeft: 34 }}>
        {[100, 75, 50, 25, 0].map((v) => (
          <div key={v} style={{ position: 'absolute', left: 0, right: 0, top: `${100 - v}%`, borderTop: '1px solid var(--grid)' }}>
            <span className="mono" style={{ position: 'absolute', right: 'calc(100% + 8px)', top: -7, fontSize: 10, color: 'var(--ink-4)' }}>{v}</span>
          </div>
        ))}

        {/* Вікна без мережі — те, під що план і готується. */}
        {bands(steps, (s) => !s.grid_ok).map((b, k) => (
          <div key={k} style={{
            position: 'absolute', top: 0, bottom: 0, left: left(b.from), width: width(b),
            background: 'rgba(208,59,59,0.09)',
            borderLeft: '1px dashed rgba(208,59,59,0.45)', borderRight: '1px dashed rgba(208,59,59,0.45)',
          }} />
        ))}

        {/* Межі, нижче яких план не має права опускатися. */}
        {[
          {
            v: limits.reserve_soc_pct,
            label: limits.optimizer_mode === 'reserve_only'
              ? 'тримаємо зарядженою (тільки резерв)'
              : `резерв ${limits.reserve_soc_pct.toFixed(0)} %`,
            color: 'rgba(255,255,255,0.4)',
          },
          { v: limits.cutoff_soc_pct, label: `відсічка ${limits.cutoff_soc_pct.toFixed(0)} %`, color: 'rgba(208,59,59,0.55)' },
        ].map((r) => (
          <div key={r.label} style={{ position: 'absolute', left: 0, right: 0, top: `${100 - r.v}%`, borderTop: `1px dashed ${r.color}` }}>
            <span style={{ position: 'absolute', right: 0, top: -15, fontSize: 11, color: 'var(--ink-3)' }}>{r.label}</span>
          </div>
        ))}

        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none"
             style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', overflow: 'hidden' }}>
          <defs>
            <linearGradient id="planFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="var(--bat-bright)" stopOpacity="0.3" />
              <stop offset="1" stopColor="var(--bat-bright)" stopOpacity="0" />
            </linearGradient>
          </defs>
          {/* Заряд з мережі — стовпчиками: видно, коли саме система купує енергію. */}
          {steps.map((s, i) => s.grid_charge_kw > 0.01 && (
            <rect key={i} x={x(i)} y={H - (s.grid_charge_kw / maxCharge) * H * 0.35}
                  width={Math.max(1, W / n)} height={(s.grid_charge_kw / maxCharge) * H * 0.35}
                  fill="var(--grid-c)" opacity="0.35" />
          ))}
          <path d={`${soc} L${W} ${H} L0 ${H} Z`} fill="url(#planFill)" />
          <path d={soc} fill="none" stroke="var(--bat-bright)" strokeWidth="2.5"
                vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
        </svg>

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
            <div style={{ position: 'absolute', top: 0, bottom: 0, left: left(hover!), width: 1, background: 'rgba(255,255,255,0.35)', pointerEvents: 'none' }} />
            <div style={{
              position: 'absolute', top: 8, left: left(hover!),
              transform: frac > 0.7 ? 'translateX(calc(-100% - 14px))' : 'translateX(14px)',
              minWidth: 170, padding: '10px 12px', borderRadius: 12,
              background: 'rgba(30,30,28,0.96)', border: '1px solid rgba(255,255,255,0.1)',
              boxShadow: '0 12px 30px rgba(0,0,0,0.5)', pointerEvents: 'none', zIndex: 5,
            }}>
              <div className="mono" style={{ fontSize: 11, color: 'var(--ink-3)', marginBottom: 6 }}>
                {hhmm(p.t)}{p.grid_ok ? '' : ' · без мережі'}
              </div>
              <Row label="заряд" value={`${p.soc_pct.toFixed(0)} %`} color="var(--bat-bright)" />
              <Row label="режим" value={MODE[p.mode]?.label ?? p.mode} color={MODE[p.mode]?.color ?? 'var(--ink)'} />
              {p.grid_charge_kw > 0.01 && <Row label="заряд з мережі" value={`${p.grid_charge_kw.toFixed(2)} кВт`} color="var(--grid-c)" />}
              {p.discharge_kw > 0.01 && <Row label="розряд" value={`${p.discharge_kw.toFixed(2)} кВт`} color="var(--ink-2)" />}
              {p.pv_kw > 0.01 && <Row label="сонце" value={`${p.pv_kw.toFixed(2)} кВт`} color="var(--pv)" />}
              <Row label="ціна" value={`${p.price.toFixed(2)} грн`} color="var(--ink-3)" />
            </div>
          </>
        )}
      </div>

      {/* Смуга режимів під графіком: що інвертор робитиме в кожен проміжок. */}
      <div style={{ position: 'relative', height: 16, marginLeft: 34, borderRadius: 4, overflow: 'hidden', background: 'var(--well)' }}>
        {Object.keys(MODE).flatMap((key) =>
          bands(steps, (s) => s.mode === key).map((b, k) => (
            <div key={`${key}${k}`} title={MODE[key].hint} style={{
              position: 'absolute', top: 0, bottom: 0, left: left(b.from), width: width(b),
              background: MODE[key].color, opacity: 0.75,
            }} />
          )))}
      </div>

      <div style={{ position: 'relative', height: 14, marginLeft: 34 }}>
        {hourTicks.map(({ i, d }) => (
          <span key={i} className="mono" style={{
            position: 'absolute', left: left(i), transform: 'translateX(-50%)',
            fontSize: 10, color: 'var(--ink-4)',
          }}>{String(d.getHours()).padStart(2, '0')}:00</span>
        ))}
      </div>

      <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginLeft: 34, marginTop: 4 }}>
        {Object.entries(MODE).map(([key, m]) => (
          <span key={key} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--ink-3)' }}>
            <i style={{ width: 10, height: 10, borderRadius: 3, background: m.color }} />{m.label}
          </span>
        ))}
        <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--ink-3)' }}>
          <i style={{ width: 10, height: 10, borderRadius: 3, background: 'rgba(208,59,59,0.35)' }} />без мережі
        </span>
      </div>
    </div>
  )
}

function Row({ label, value, color }: { label: string; value: string; color: string }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 14, fontSize: 12, lineHeight: 1.7 }}>
      <span style={{ color: 'var(--ink-3)' }}>{label}</span>
      <span className="mono" style={{ color, fontWeight: 600 }}>{value}</span>
    </div>
  )
}
