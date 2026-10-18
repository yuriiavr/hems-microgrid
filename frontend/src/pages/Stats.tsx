import type { OutageHistory } from '../api'
import { humanMinutes, pad } from '../format'

export function Stats({ data, reserve, onApply }: {
  data: OutageHistory | null; reserve: number; onApply: (pct: number) => void
}) {
  if (!data) return <div className="card">Завантаження…</div>
  const { stats: st, recommendation: rec, outages } = data

  if (!st.count) {
    return (
      <section className="card">
        <h2>Виміряні відключення</h2>
        <p className="hint" style={{ marginTop: 10 }}>
          Жодного відключення ще не зафіксовано. Система розпізнає їх сама — за зникненням
          напруги мережі — і після кількох випадків порахує, який резерв вам справді потрібен,
          за фактично витраченою енергією.
        </p>
      </section>
    )
  }

  const maxHour = Math.max(...st.by_hour, 1)
  const maxKwh = Math.max(...outages.map((o) => o.energy_kwh), 0.1)
  const maxMin = Math.max(...outages.map((o) => o.minutes), 1)
  const recPct = rec.reserve_pct ?? st.cutoff_pct

  return (
    <>
      <div className="kpis">
        <Kpi label="Відключень" value={String(st.count)} />
        <Kpi label="Без світла" value={String(Math.round(st.total_minutes / 60))} unit="год" />
        <Kpi label="Найдовше" value={humanMinutes(st.longest_minutes)} />
        <Kpi label="Віддала АКБ" value={st.energy_kwh.toFixed(1)} unit="кВт·год" />
      </div>

      <div className="cols">
        <section className="card" style={{
          flex: '1 1 360px', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 18,
          background: 'linear-gradient(160deg,#10261d 0%,#141413 65%)', borderColor: 'rgba(25,158,112,0.28)',
        }}>
          <h2>Рекомендований резерв</h2>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 14 }}>
            <div style={{ fontSize: 72, fontWeight: 600, letterSpacing: '-0.04em', lineHeight: 1, color: 'var(--bat-bright)' }}>
              {recPct}<span style={{ fontSize: 28 }}>%</span>
            </div>
            <div style={{ fontSize: 13, color: 'var(--ink-2)' }}>покриває 90 % із {rec.outages} випадків</div>
          </div>
          <div>
            <div style={{ position: 'relative', height: 14, borderRadius: 7, background: 'rgba(255,255,255,0.07)' }}>
              <div style={{
                position: 'absolute', left: 0, top: 0, bottom: 0, width: `${st.cutoff_pct}%`, borderRadius: '7px 0 0 7px',
                background: 'repeating-linear-gradient(-45deg,rgba(208,59,59,0.6) 0 4px,rgba(208,59,59,0.25) 4px 8px)',
              }} />
              <div style={{ position: 'absolute', left: `${st.cutoff_pct}%`, top: 0, bottom: 0, width: `${Math.max(0, recPct - st.cutoff_pct)}%`, background: 'var(--bat)' }} />
              <div style={{ position: 'absolute', top: -5, bottom: -5, left: `${reserve}%`, width: 2, background: '#fff' }} />
            </div>
            <div style={{ display: 'flex', gap: 18, marginTop: 12, fontSize: 12, color: 'var(--ink-3)', flexWrap: 'wrap' }}>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <i style={{ width: 10, height: 10, borderRadius: 3, background: 'var(--crit)' }} />Відсічка {st.cutoff_pct} %
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <i style={{ width: 2, height: 12, background: '#fff' }} />Зараз {reserve} %
              </span>
            </div>
          </div>
          <button className="btn-green" style={{ marginTop: 'auto', alignSelf: 'flex-start' }}
                  onClick={() => onApply(recPct)}>
            Встановити {recPct} %
          </button>
        </section>

        <section className="card" style={{ flex: '2 1 560px', minWidth: 0 }}>
          <h2 style={{ marginBottom: 20 }}>Коли зникає світло</h2>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(24,minmax(0,1fr))', gap: 4 }}>
            {st.by_hour.map((n, h) => (
              <div key={h} style={{ display: 'flex', flexDirection: 'column', gap: 8 }} title={`${pad(h)}:00 — ${n} раз`}>
                <div className="mono" style={{
                  height: 88, borderRadius: 7, display: 'flex', alignItems: 'flex-end', justifyContent: 'center',
                  paddingBottom: 6, fontSize: 10, color: 'rgba(255,255,255,0.75)',
                  background: n ? `rgba(47,197,143,${(0.15 + 0.85 * n / maxHour).toFixed(2)})` : 'rgba(255,255,255,0.045)',
                }}>{n || ''}</div>
                <div className="mono" style={{ fontSize: 10, color: 'var(--ink-4)', height: 12 }}>{h % 3 === 0 ? pad(h) : ''}</div>
              </div>
            ))}
          </div>
          <div style={{
            display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: 1,
            background: 'var(--line)', borderRadius: 14, overflow: 'hidden', marginTop: 22,
          }}>
            <Cell label="Середнє" value={humanMinutes(st.avg_minutes)} />
            <Cell label="Медіана витрати" value={`${st.median_kwh.toFixed(2)} кВт·год`} mono />
            <Cell label="Найбільше" value={`${st.worst_kwh.toFixed(2)} кВт·год`} mono />
          </div>
        </section>
      </div>

      <section className="card">
        <h2 style={{ marginBottom: 16 }}>Виміряні відключення</h2>
        <div style={{
          display: 'grid', gridTemplateColumns: '110px minmax(140px,1.2fr) minmax(180px,1.6fr) 100px',
          gap: 20, padding: '0 4px 10px', fontSize: 12, color: 'var(--ink-4)', borderBottom: '1px solid rgba(255,255,255,0.06)',
        }}>
          <span>Початок</span><span>Тривалість</span><span>Заряд АКБ</span><span style={{ textAlign: 'right' }}>кВт·год</span>
        </div>
        {outages.slice().reverse().map((o) => (
          <div key={o.start} style={{
            display: 'grid', gridTemplateColumns: '110px minmax(140px,1.2fr) minmax(180px,1.6fr) 100px',
            gap: 20, alignItems: 'center', padding: '13px 4px',
            borderBottom: '1px solid rgba(255,255,255,0.045)', fontSize: 13,
          }}>
            <span className="mono">
              <span style={{ color: 'var(--ink-3)' }}>{new Date(o.start).toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit' })}</span>
              {' '}{new Date(o.start).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })}
            </span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <div style={{ flex: 1, height: 6, borderRadius: 3, background: 'rgba(255,255,255,0.06)' }}>
                <div style={{ height: '100%', width: `${(o.minutes / maxMin) * 100}%`, borderRadius: 3, background: 'var(--grid-c)' }} />
              </div>
              <span style={{ width: 92, color: 'var(--ink-2)', fontSize: 12 }}>{o.ongoing ? 'триває' : humanMinutes(o.minutes)}</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <div style={{ position: 'relative', flex: 1, height: 6, borderRadius: 3, background: 'rgba(255,255,255,0.06)' }}>
                <div style={{
                  position: 'absolute', top: 0, bottom: 0, left: `${o.soc_end ?? 0}%`,
                  width: `${Math.max(0, (o.soc_start ?? 0) - (o.soc_end ?? 0))}%`,
                  borderRadius: 3, background: 'linear-gradient(90deg,#d03b3b,#199e70)',
                }} />
              </div>
              <span className="mono" style={{ width: 82, fontSize: 12, color: 'var(--ink-2)' }}>{o.soc_start} → {o.soc_end} %</span>
            </div>
            <span className="mono" style={{ textAlign: 'right', fontWeight: 600 }}>{o.energy_kwh.toFixed(2)}</span>
          </div>
        ))}
        <div style={{ marginTop: 10, fontSize: 12, color: 'var(--ink-4)' }}>
          максимум на шкалі — {maxKwh.toFixed(2)} кВт·год
        </div>
      </section>
    </>
  )
}

function Kpi({ label, value, unit }: { label: string; value: string; unit?: string }) {
  return (
    <div className="kpi">
      <div className="k">{label}</div>
      <div className="v">{value}{unit && <span className="u">{unit}</span>}</div>
    </div>
  )
}

function Cell({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div style={{ background: '#1a1a19', padding: '12px 16px' }}>
      <div style={{ fontSize: 11, color: 'var(--ink-3)' }}>{label}</div>
      <div className={mono ? 'mono' : ''} style={{ fontSize: 16, fontWeight: 600, marginTop: 2 }}>{value}</div>
    </div>
  )
}
