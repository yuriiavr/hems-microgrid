import { useEffect, useState } from 'react'

import {
  getDiagnostics, getDiagnosticsKpi,
  type Diagnostics as Diag, type Kpi4, type DiagRule,
} from '../api'
import { dmy, hhmm, humanHours, humanMinutes, num } from '../format'

/** Як показати останнє значення ознаки. Одиниці живуть тут, а не в бекенді:
    детектор міряє у вольтах і омах, а людині потрібні мілівольти й мілі-оми. */
const VALUE: Record<string, (v: number, stepS: number) => string> = {
  cell_spread: (v) => `${Math.round(v * 1000)} мВ`,
  resistance: (v) => `${(v * 1000).toFixed(1)} мОм`,
  capacity: (v) => `${v.toFixed(2)} % на кВт·год`,
  thermal: (v) => `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(1)} °C`,
  string: (v) => `${Math.round(v * 100)} %`,
  stuck: (v, stepS) => (v > 0 ? humanMinutes((v * stepS) / 60) : 'рухається'),
}

type State = 'alarm' | 'watching' | 'warming' | 'absent'

const STATE: Record<State, { label: string; color: string }> = {
  alarm: { label: 'тривога', color: 'var(--crit)' },
  watching: { label: 'спостерігає', color: 'var(--good)' },
  warming: { label: 'калібрується', color: 'var(--pv)' },
  absent: { label: 'немає даних', color: 'var(--ink-4)' },
}

/** Діагностика батареї та інвертора: що детектори бачать просто зараз.
 *
 * Сторінка свідомо показує і ознаки без тривог. Детектор, який молчить, може
 * означати три різні речі — обладнання справне, детектор ще калібрується або
 * ознаки взагалі немає (стрінги без панелей), — і плутати їх не можна: з
 * першого випливає спокій, з решти не випливає нічого.
 */
export function Diagnostics() {
  const [d, setD] = useState<Diag | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [kpi, setKpi] = useState<Kpi4 | null>(null)
  const [running, setRunning] = useState(false)
  const [kpiError, setKpiError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    const tick = () =>
      getDiagnostics()
        .then((x) => alive && (setD(x), setError(null)))
        .catch((e) => alive && setError(String(e)))
    tick()
    const id = setInterval(tick, 300_000)  // бекенд і сам кешує півгодини
    return () => { alive = false; clearInterval(id) }
  }, [])

  if (error && !d) {
    return (
      <section className="card">
        <h2>Діагностика</h2>
        <p className="hint" style={{ marginTop: 10 }}>Не вдалося отримати стан детекторів: {error}</p>
      </section>
    )
  }
  if (!d) return null

  const byDetector = new Map(d.alarms.map((a) => [a.detector, a]))
  const stateOf = (r: DiagRule): State => {
    if (byDetector.has(r.name)) return 'alarm'
    if (!(r.name in d.latest)) return 'absent'
    return d.detectors[r.name] ? 'watching' : 'warming'
  }
  const left = Math.max(0, d.baseline_h - d.days * 24)

  const runKpi = () => {
    setRunning(true)
    setKpiError(null)
    getDiagnosticsKpi()
      .then(setKpi)
      .catch((e) => setKpiError(String(e)))
      .finally(() => setRunning(false))
  }

  return (
    <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="row-split" style={{ alignItems: 'baseline' }}>
        <h2>Діагностика</h2>
        <span className="mono" style={{ fontSize: 12, color: 'var(--ink-3)' }}>
          {num(d.days, 1)} діб · {d.samples.toLocaleString('uk-UA')} проб
        </span>
      </div>

      {d.alarms.length === 0 ? (
        <p className="hint" style={{ margin: 0 }}>
          {d.ready
            ? 'Відхилень від звичної поведінки обладнання немає.'
            : `Детектори ще калібруються: базова лінія знімається за перші ${humanHours(d.baseline_h)}` +
              `, лишилося ${humanHours(left)}.`}
        </p>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {d.alarms.map((a) => (
            <div key={a.detector} style={{
              display: 'flex', gap: 12, padding: 14, borderRadius: 14,
              background: 'rgba(208,59,59,0.08)', border: '1px solid rgba(208,59,59,0.35)',
            }}>
              <span style={{
                width: 8, height: 8, borderRadius: '50%', marginTop: 6, flexShrink: 0,
                background: 'var(--crit)', boxShadow: '0 0 10px var(--crit)',
              }} />
              <div style={{ minWidth: 0 }}>
                <b style={{ fontSize: 14, fontWeight: 600 }}>{a.message}</b>
                <div className="hint" style={{ marginTop: 4 }}>
                  {dmy(a.at)} {hhmm(a.at)} · відхилення {num(a.severity, 1)} MAD від звичного для цього обладнання
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
        {d.rules.map((r) => {
          const st = STATE[stateOf(r)]
          const value = d.latest[r.name]
          return (
            <div key={r.name} style={{
              display: 'flex', alignItems: 'baseline', gap: 12, padding: '11px 14px',
              background: 'var(--row)', borderRadius: 10,
            }}>
              <span style={{
                width: 7, height: 7, borderRadius: '50%', background: st.color, flexShrink: 0,
              }} />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 13.5, fontWeight: 500 }}>{r.title}</div>
                <div className="hint" style={{ fontSize: 11.5, marginTop: 2 }}>{r.watches}</div>
              </div>
              <span className="mono" style={{ fontSize: 13, whiteSpace: 'nowrap' }}>
                {value === undefined ? '—' : (VALUE[r.name]?.(value, d.step_s) ?? num(value, 3))}
              </span>
              <span style={{ fontSize: 11, color: st.color, minWidth: 92, textAlign: 'right' }}>{st.label}</span>
            </div>
          )
        })}
      </div>

      <div className="row-split" style={{ alignItems: 'center' }}>
        <p className="hint" style={{ margin: 0, maxWidth: 520 }}>
          Перевірка вносить у телеметрію цього ж обладнання дев'ять несправностей, що
          розвиваються поступово, і міряє, чи встигає детектор попередити за добу до
          того, як спрацює захист.
        </p>
        <button onClick={runKpi} disabled={running} style={{
          border: '1px solid rgba(25,158,112,0.4)', background: 'rgba(25,158,112,0.1)',
          color: running ? 'var(--ink-3)' : 'var(--bat-bright)',
          cursor: running ? 'progress' : 'pointer',
          padding: '9px 14px', borderRadius: 10, fontSize: 12.5, fontWeight: 600, whiteSpace: 'nowrap',
        }}>{running ? 'рахую…' : 'Перевірити детектори'}</button>
      </div>
      {kpiError && <p className="hint" style={{ color: 'var(--crit)', margin: 0 }}>{kpiError}</p>}
      {kpi && <Kpi report={kpi} />}
    </section>
  )
}

function Kpi({ report }: { report: Kpi4 }) {
  // Вимоги приходять із бекенду разом із результатом, тож порівняння тут —
  // просто їх застосування, а не друга копія порогів KPI 4.
  const need = report.required
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="kpis">
        <Box label="Виявлено" value={`${num(report.recall_pct, 0)} %`}
             ok={report.recall_pct >= need.recall_pct} />
        <Box label="Названо причину" value={`${num(report.attributed_pct, 0)} %`}
             ok={report.attributed_pct >= need.recall_pct} />
        <Box label="Хибних на тиждень" value={num(report.false_per_week, 2)}
             ok={report.false_per_week <= need.false_per_week} />
        <Box label="Найменший запас"
             value={report.worst_lead_h === null ? '—' : humanHours(report.worst_lead_h)}
             ok={report.worst_lead_h !== null && report.worst_lead_h >= need.lead_h} />
      </div>

      <div style={{ overflowX: 'auto' }}>
        <table className="mono" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
          <thead>
            <tr style={{ color: 'var(--ink-3)', textAlign: 'left' }}>
              <th style={{ padding: '6px 8px', fontWeight: 500 }}>Несправність</th>
              <th style={{ padding: '6px 8px', fontWeight: 500 }}>Детектор</th>
              <th style={{ padding: '6px 8px', fontWeight: 500 }}>Реакція</th>
              <th style={{ padding: '6px 8px', fontWeight: 500 }}>Запас до захисту</th>
            </tr>
          </thead>
          <tbody>
            {report.faults.map((f) => (
              <tr key={f.name} style={{ borderTop: '1px solid rgba(255,255,255,0.06)' }}>
                <td style={{ padding: '7px 8px' }} title={f.name}>{f.description}</td>
                <td style={{ padding: '7px 8px', color: f.attributed ? 'var(--good)' : 'var(--crit)' }}>
                  {f.detector ?? 'не виявлено'}
                </td>
                <td style={{ padding: '7px 8px' }}>{f.reaction_h === null ? '—' : humanHours(f.reaction_h)}</td>
                <td style={{ padding: '7px 8px' }}>
                  {!f.has_protection ? <span style={{ color: 'var(--ink-4)' }}>захисту не існує</span>
                    : f.trip === null ? <span style={{ color: 'var(--good)' }}>захист не настав</span>
                    : humanHours(f.lead_h ?? 0)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
        {Object.entries(report.checks).map(([label, ok]) => (
          <div key={label} style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12.5 }}>
            <span style={{ color: ok ? 'var(--good)' : 'var(--crit)', fontWeight: 700 }}>{ok ? '✓' : '✕'}</span>
            <span style={{ color: 'var(--ink-2)' }}>{label}</span>
          </div>
        ))}
        <p className="hint" style={{ margin: '4px 0 0' }}>
          Хибні тривоги міряються на {num(report.clean_days, 1)} доби тієї самої телеметрії
          без внесених несправностей; перші {humanHours(report.baseline_h)} йдуть на калібрування
          й у підрахунок не входять.
        </p>
      </div>
    </div>
  )
}

function Box({ label, value, ok }: { label: string; value: string; ok: boolean | undefined }) {
  const color = ok === undefined ? 'var(--ink-3)' : ok ? 'var(--good)' : 'var(--crit)'
  return (
    <div className="kpi">
      <div className="k" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        {label}<span style={{ width: 8, height: 8, borderRadius: '50%', background: color }} />
      </div>
      <div className="v mono" style={{ fontSize: 22 }}>{value}</div>
    </div>
  )
}
