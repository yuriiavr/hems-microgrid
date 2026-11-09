import { useCallback, useEffect, useState } from 'react'
import { getPlan, type PlanState } from '../api'
import { hhmm, humanHours } from '../format'
import { ControlMode } from '../components/ControlMode'
import { MODE, PlanTimeline, cyclesPerDay } from '../components/PlanTimeline'

/** Що система збирається зробити з інвертором — і чи вона це вже робить.
 *
 * Сторінка потрібна перед активним керуванням, не після. План рахувався й
 * писався в журнал із першого дня тіньового режиму, але подивитися на нього
 * можна було лише через `curl`: для продукту це означає, що плану не існує.
 * Власник не має погоджуватися на записи в своє обладнання, не побачивши, що
 * саме туди піде.
 */
export function Plan() {
  const [data, setData] = useState<PlanState | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(() => {
    getPlan().then((d) => { setData(d); setError(null) }).catch((e) => setError(String(e)))
  }, [])

  useEffect(() => {
    load()
    const id = setInterval(load, 60_000)
    return () => clearInterval(id)
  }, [load])

  if (error) return <div className="card">План недоступний: {error}</div>
  if (!data) return <div className="card">Завантаження…</div>

  const p = data.current
  const active = data.writes_registers

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div className="row-split">
          <h2>План керування</h2>
          <span style={{
            padding: '5px 11px', borderRadius: 999, fontSize: 12, fontWeight: 600,
            background: active ? 'rgba(208,59,59,0.16)' : 'rgba(255,255,255,0.06)',
            color: active ? 'var(--crit)' : 'var(--ink-2)', border: '1px solid var(--line)',
          }}>
            {data.mode === 'off' ? 'керування вимкнене'
              : active ? 'пише в інвертор' : 'тіньовий режим — не пише'}
          </span>
        </div>

        <ControlMode mode={data.mode} limits={data.limits} onChange={load} />

        {!p ? (
          <p className="hint">Плану ще немає — перший з'явиться після зчитування з інвертора.</p>
        ) : (
          <>
            <p style={{ fontSize: 15, color: 'var(--ink)', margin: 0 }}>{p.reason}</p>
            <div className="grid-auto" style={{ display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))' }}>
              <Fact label="режим виходу" value={MODE[p.command.output_priority]?.label ?? p.command.output_priority}
                    hint={MODE[p.command.output_priority]?.hint} color={MODE[p.command.output_priority]?.color} />
              <Fact label="заряд з мережі"
                    value={p.command.ac_charge_current_a ? `${p.command.ac_charge_current_a} А` : 'ні'}
                    hint={p.command.ac_charge_current_a ? 'струм заряду від мережі' : 'мережею не заряджаємо'} />
              <Fact label="поріг на мережу" value={`${p.command.bat_to_uti_pct} %`}
                    hint="нижче цього заряду інвертор сам перейде на мережу" />
              <Fact label="відключень попереду" value={humanHours(p.outage_hours_ahead)}
                    hint={`на горизонті ${p.horizon_hours.toFixed(0)} год`} />
              <Fact label="розв'язок" value={`${p.solve_time_s.toFixed(2)} с`} hint={p.status} />
            </div>
          </>
        )}
      </section>

      {p && (
        <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="row-split">
            <h2>Горизонт на {p.horizon_hours.toFixed(0)} год</h2>
            <span className="hint" style={{ margin: 0 }}>складено {hhmm(p.at)}</span>
          </div>
          <PlanTimeline steps={p.horizon} limits={data.limits} />
          <Cycles data={data} />
        </section>
      )}

      {data.apply && (
        <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <h2>Що пішло в інвертор</h2>
          <p className="hint" style={{ margin: 0 }}>{data.apply.reason}</p>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {Object.entries(data.apply.registers).map(([reg, v]) => (
              <span key={reg} className="mono" style={{
                padding: '4px 9px', borderRadius: 7, background: 'var(--row)',
                border: '1px solid var(--line)', fontSize: 12,
                color: data.apply!.write ? 'var(--ink)' : 'var(--ink-3)',
              }}>{reg} = {v}</span>
            ))}
            {!Object.keys(data.apply.registers).length && <span className="hint">нічого міняти не треба</span>}
          </div>
          {data.apply.issues.length > 0 && (
            <ul style={{ margin: 0, paddingLeft: 18, color: 'var(--crit)', fontSize: 13 }}>
              {data.apply.issues.map((s) => <li key={s}>{s}</li>)}
            </ul>
          )}
          <p className="hint" style={{ margin: 0 }}>
            Записів за весь час: {data.writes_total}. Межа — {data.limits.max_writes_per_hour} на годину.
            {data.last_write && ` Останній запис ${hhmm(data.last_write.ts)}.`}
          </p>
        </section>
      )}

      <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <h2>Журнал рішень</h2>
        {!data.recent.length ? <p className="hint" style={{ margin: 0 }}>Журнал порожній.</p> : (
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr style={{ color: 'var(--ink-3)', textAlign: 'left' }}>
                  <th style={TH}>час</th><th style={TH}>режим</th><th style={TH}>заряд</th>
                  <th style={TH}>SOC</th><th style={TH}>рішення</th><th style={TH}>записано</th>
                </tr>
              </thead>
              <tbody>
                {data.recent.map((r) => (
                  <tr key={r.ts} style={{ borderTop: '1px solid var(--line-soft)' }}>
                    <td style={{ ...TD, whiteSpace: 'nowrap' }} className="mono">{hhmm(r.ts)}</td>
                    <td style={{ ...TD, color: MODE[r.mode]?.color ?? 'var(--ink)' }}>{MODE[r.mode]?.label ?? r.mode}</td>
                    <td style={TD} className="mono">{r.charge_a ? `${r.charge_a} А` : '—'}</td>
                    <td style={TD} className="mono">{r.soc_pct.toFixed(0)} %</td>
                    <td style={{ ...TD, color: 'var(--ink-2)' }}>{r.reason}</td>
                    <td style={TD}>{r.applied ? 'так' : 'ні'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

const TH: React.CSSProperties = { padding: '6px 10px 8px 0', fontWeight: 500 }
const TD: React.CSSProperties = { padding: '7px 10px 7px 0', verticalAlign: 'top' }

/** Добові цикли плану проти межі. Межа приходить з бекенду разом із планом.
 *
 * Червоним позначається тільки розряд під мережею: він необов'язковий, це
 * рішення агента. Розряд під відключенням показується поряд як довідка — за
 * нього система не відповідає, вона в цей час просто тримає світло в домі.
 */
function Cycles({ data }: { data: PlanState }) {
  const days = cyclesPerDay(data.current!.horizon, data.limits)
  if (!days.length) return null
  const limit = data.limits.max_cycles_per_day
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <span className="hint" style={{ margin: 0 }}>
        Цикли АКБ за добу — з мережею (межа {limit.toFixed(1)}) і під відключенням:
      </span>
      <div style={{ display: 'flex', gap: 18, flexWrap: 'wrap' }}>
        {days.map((d) => (
          <span key={d.day} style={{ display: 'flex', alignItems: 'center', gap: 7, fontSize: 13 }}>
            <span className="mono" style={{ color: 'var(--ink-3)' }}>{d.day.slice(8)}.{d.day.slice(5, 7)}</span>
            <span className="mono" style={{ color: d.onGrid > limit + 1e-6 ? 'var(--crit)' : 'var(--bat-bright)', fontWeight: 600 }}>
              {d.onGrid.toFixed(2)}
            </span>
            {d.outage > 0.005 && (
              <span className="hint" style={{ margin: 0 }}>
                + {d.outage.toFixed(2)} за {humanHours(d.outageHours)} без мережі
              </span>
            )}
          </span>
        ))}
      </div>
    </div>
  )
}

function Fact({ label, value, hint, color }: { label: string; value: string; hint?: string; color?: string }) {
  return (
    <div style={{ background: 'var(--well)', borderRadius: 10, padding: '10px 12px', border: '1px solid var(--line-soft)' }}>
      <div style={{ fontSize: 11, color: 'var(--ink-4)', textTransform: 'uppercase', letterSpacing: '0.04em' }}>{label}</div>
      <div style={{ fontSize: 17, fontWeight: 600, color: color ?? 'var(--ink)', margin: '3px 0' }}>{value}</div>
      {hint && <div style={{ fontSize: 11, color: 'var(--ink-4)', lineHeight: 1.4 }}>{hint}</div>}
    </div>
  )
}
