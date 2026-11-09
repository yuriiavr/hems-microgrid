import type { Sample } from '../api'
import { Diagnostics } from '../components/Diagnostics'
import { GridQuality } from '../components/GridQuality'
import { InverterClock } from '../components/InverterClock'
import { num } from '../format'

/** Здоров'я обладнання: якість мережі, діагностика, годинник, комірки АКБ.
 *
 * Комірки показані відхиленням від середнього, а не стовпчиками від нуля: саме
 * так видно ту, що починає відставати — на шкалі від нуля всі п'ятнадцять
 * виглядають однаково.
 */
export function Health({ sample }: { sample: Sample }) {
  const cells = sample.cells ?? []
  const common = (
    <>
      <GridQuality />
      <div className="cols">
        <div style={{ flex: '2 1 560px', minWidth: 0 }}><Diagnostics /></div>
        <div style={{ flex: '1 1 320px', minWidth: 0 }}><InverterClock /></div>
      </div>
    </>
  )

  if (!cells.length) {
    return (
      <>
        {common}
        <section className="card">
          <h2>Комірки АКБ</h2>
          <p className="hint" style={{ marginTop: 10 }}>Дані зʼявляться, коли інвертор матиме звʼязок із BMS.</p>
        </section>
      </>
    )
  }

  const mean = cells.reduce((a, b) => a + b, 0) / cells.length
  const devs = cells.map((v) => Math.round((v - mean) * 1000))
  const worst = Math.max(10, ...devs.map(Math.abs))
  const spread = Math.max(...devs) - Math.min(...devs)
  const minIdx = devs.indexOf(Math.min(...devs))
  const maxIdx = devs.indexOf(Math.max(...devs))
  const t = sample.telemetry ?? {}

  return (
    <>
      {common}

      <div className="kpis">
        <HKpi label="Розбаланс" value={String(spread)} unit="мВ" dot={spread < 30 ? 'var(--good)' : 'var(--pv)'} />
        <HKpi label="Мін / макс" value={`${minIdx + 1} / ${maxIdx + 1}`} dot="var(--load)" />
        <HKpi label="Температура" value={num(t.bms_temp, 0)} unit="°C" dot="var(--good)" />
        <HKpi label="Пакет" value={num(sample.battery_v, 2)} unit="В" dot="var(--good)" />
      </div>

      <div className="cols">
        <section className="card" style={{ flex: '2 1 600px', minWidth: 0 }}>
          <div className="row-split" style={{ alignItems: 'baseline' }}>
            <h2>Відхилення комірок, мВ</h2>
            <span className="mono" style={{ fontSize: 12, color: 'var(--ink-3)' }}>± від {mean.toFixed(3)} В</span>
          </div>
          <div style={{ position: 'relative', height: 280, margin: '22px 0 0 34px' }}>
            {[worst, worst / 2, 0, -worst / 2, -worst].map((v, i) => (
              <div key={i} style={{
                position: 'absolute', left: 0, right: 0, top: `${i * 25}%`,
                borderTop: `1px solid ${v === 0 ? '#3a3a37' : '#1f1f1d'}`,
              }}>
                <span className="mono" style={{ position: 'absolute', right: 'calc(100% + 8px)', top: -7, fontSize: 10, color: 'var(--ink-4)' }}>
                  {v > 0 ? `+${Math.round(v)}` : Math.round(v)}
                </span>
              </div>
            ))}
            <div style={{ position: 'absolute', inset: 0, display: 'grid', gridTemplateColumns: `repeat(${cells.length},minmax(0,1fr))`, gap: 10, padding: '0 6px' }}>
              {devs.map((d, i) => {
                const pct = (Math.abs(d) / worst) * 50
                const color = d >= 0 ? 'var(--load)' : 'var(--crit)'
                return (
                  <div key={i} style={{ position: 'relative' }} title={`комірка ${i + 1}: ${cells[i].toFixed(3)} В`}>
                    <div style={{
                      position: 'absolute', left: '12%', right: '12%',
                      top: d >= 0 ? `${50 - pct}%` : '50%', height: `${Math.max(pct, 0.8)}%`,
                      background: color, borderRadius: 5, boxShadow: `0 0 18px -4px ${color}`,
                    }} />
                  </div>
                )
              })}
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: `repeat(${cells.length},minmax(0,1fr))`, gap: 10, padding: '0 6px', margin: '10px 0 0 34px' }}>
            {devs.map((d, i) => (
              <div key={i} style={{ textAlign: 'center' }}>
                <div className="mono" style={{ fontSize: 11, fontWeight: 600, color: d >= 0 ? 'var(--load)' : 'var(--crit)' }}>
                  {d > 0 ? `+${d}` : d}
                </div>
                <div style={{ fontSize: 10, color: 'var(--ink-4)', marginTop: 2 }}>{i + 1}</div>
              </div>
            ))}
          </div>
        </section>

        <section className="card" style={{ flex: '1 1 340px', minWidth: 0 }}>
          <h2 style={{ marginBottom: 18 }}>Пакет · Dyness DL5.0C</h2>
          <div style={{
            padding: 14, borderRadius: 18, background: 'var(--well)',
            border: '1px solid rgba(255,255,255,0.08)',
            display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: 8,
          }}>
            {cells.map((v, i) => {
              const d = devs[i]
              const edge = i === minIdx || i === maxIdx
              const color = d >= 0 ? 'var(--load)' : 'var(--crit)'
              return (
                <div key={i} style={{
                  padding: '10px 10px 9px', borderRadius: 10,
                  background: edge ? (d > 0 ? 'rgba(57,135,229,0.14)' : 'rgba(208,59,59,0.14)') : '#191918',
                  border: `1px solid ${edge ? (d > 0 ? 'rgba(57,135,229,0.45)' : 'rgba(208,59,59,0.45)') : 'rgba(255,255,255,0.05)'}`,
                }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: 'var(--ink-3)' }}>
                    <span>{i + 1}</span>
                    <span className="mono" style={{ color }}>{d > 0 ? `+${d}` : d}</span>
                  </div>
                  <div className="mono" style={{ fontSize: 13, fontWeight: 600, marginTop: 3, whiteSpace: 'nowrap' }}>{v.toFixed(3)}</div>
                </div>
              )
            })}
          </div>
          <p className="hint" style={{ marginTop: 14 }}>
            Інвертор віддає 15 із 16 комірок пакета — один слот у його карті регістрів порожній.
          </p>
        </section>
      </div>
    </>
  )
}

function HKpi({ label, value, unit, dot }: { label: string; value: string; unit?: string; dot: string }) {
  return (
    <div className="kpi">
      <div className="k" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        {label}<span style={{ width: 8, height: 8, borderRadius: '50%', background: dot }} />
      </div>
      <div className="v mono">{value}{unit && <span className="u" style={{ fontFamily: 'Onest, sans-serif' }}>{unit}</span>}</div>
    </div>
  )
}
