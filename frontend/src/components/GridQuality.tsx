import { useEffect, useState } from 'react'

import { getVoltage, type Voltage, type VoltageEvent, type VoltageQuality } from '../api'
import { hhmm, humanMinutes, num } from '../format'

const KIND: Record<VoltageEvent['kind'], { label: string; color: string }> = {
  trip: { label: 'перейшли на АКБ', color: 'var(--crit)' },
  hold: { label: 'повернули на АКБ', color: 'var(--crit)' },
  release: { label: 'повернули мережу', color: 'var(--good)' },
  forced_release: { label: 'мережа через розряд', color: 'var(--pv)' },
  blocked: { label: 'не вмикали: мало заряду', color: 'var(--pv)' },
}

const MODE: Record<Voltage['mode'], string> = {
  off: 'вимкнено',
  shadow: 'лише журнал',
  active: 'перемикає живлення',
}

/** Якість напруги в мережі й захист від неї.
 *
 * Сенс сторінки в одному числі — частці часу, коли постачальник тримає напругу
 * поза дозволеними 207–253 В. Від такої напруги страдають не лічильники й
 * електроніка, а мотори: компресор не запускається й гріється, доки не згорить.
 * Тому поруч показано, скільки разів система через це перевела дім на батарею.
 */
export function GridQuality() {
  const [v, setV] = useState<Voltage | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    const tick = () =>
      getVoltage()
        .then((d) => alive && (setV(d), setError(null)))
        .catch((e) => alive && setError(String(e)))
    tick()
    const id = setInterval(tick, 10_000)
    return () => {
      alive = false
      clearInterval(id)
    }
  }, [])

  if (error && !v) {
    return (
      <section className="card">
        <h2>Якість напруги</h2>
        <p className="hint" style={{ marginTop: 10 }}>Не вдалося отримати стан захисту: {error}</p>
      </section>
    )
  }
  if (!v) return null

  const g = v.guard
  const protecting = g.state === 'protect'
  const lim = g.limits

  return (
    <div className="cols">
      <section className="card" style={{ flex: '1 1 420px', minWidth: 0 }}>
        <div className="row-split" style={{ alignItems: 'baseline' }}>
          <h2>Захист по напрузі</h2>
          <span className="mono" style={{ fontSize: 12, color: 'var(--ink-3)' }}>{MODE[v.mode]}</span>
        </div>

        <div style={{
          marginTop: 16, padding: 16, borderRadius: 18,
          background: protecting ? 'rgba(208,59,59,0.12)' : 'var(--well)',
          border: `1px solid ${protecting ? 'rgba(208,59,59,0.45)' : 'rgba(255,255,255,0.08)'}`,
        }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <div style={{ fontSize: 12, color: 'var(--ink-3)' }}>Напруга в мережі</div>
              <div className="mono" style={{ fontSize: 30, fontWeight: 600, marginTop: 2, color: protecting ? 'var(--crit)' : 'var(--ink-1)' }}>
                {num(v.grid_v, 1)}<span className="u" style={{ fontFamily: 'Onest, sans-serif', fontSize: 15 }}>В</span>
              </div>
            </div>
            <div style={{ textAlign: 'right' }}>
              <div style={{ fontSize: 12, color: 'var(--ink-3)' }}>Дім живиться</div>
              <div style={{ fontSize: 16, fontWeight: 600, marginTop: 4, color: protecting ? 'var(--crit)' : 'var(--good)' }}>
                {protecting ? 'з батареї' : 'від мережі'}
              </div>
            </div>
          </div>

          {protecting && (
            <p style={{ marginTop: 12, fontSize: 13, color: 'var(--ink-2)' }}>
              Мережа поза межами вже {g.held_s === null ? '—' : humanMinutes(g.held_s / 60)}.
              {v.mode === 'active'
                ? ' Дім відʼєднано від неї, щоб не подавати таку напругу на техніку.'
                : ' Режим «лише журнал» — живлення не перемикаємо, лише фіксуємо.'}
            </p>
          )}
          {!!v.warnings.length && (
            <p style={{ marginTop: 10, fontSize: 13, color: 'var(--pv)' }}>
              Інвертор сигналізує: {v.warnings.join(', ')}
            </p>
          )}
        </div>

        <div style={{ marginTop: 14, display: 'grid', gap: 7, fontSize: 13, color: 'var(--ink-2)' }}>
          <Row label="Переходимо на АКБ, якщо напруга поза" value={`${lim.trip_low_v}–${lim.trip_high_v} В`} />
          <Row label="Повертаємо мережу, коли втримається в" value={`${lim.release_low_v}–${lim.release_high_v} В`} />
          <Row label="Витримка на повернення" value={humanMinutes(lim.release_s / 60)} />
          <Row label="Не вмикати захист, якщо заряд нижче" value={`${lim.min_soc_pct} %`} />
          <Row label="Спрацювань від запуску" value={String(g.trips)} />
        </div>
        <p className="hint" style={{ marginTop: 12 }}>
          Пороги різні навмисне: у просіданні напруга «дрижить», і без запасу між
          ними захист перемикав би дім туди-сюди. Пороги міняються в опціях.
        </p>
      </section>

      <section className="card" style={{ flex: '1 1 420px', minWidth: 0 }}>
        <h2>Яку напругу дає мережа</h2>
        <Quality title="Сьогодні" q={v.quality_today} />
        <Quality title="За 30 діб" q={v.quality} />
        <p className="hint" style={{ marginTop: 12 }}>
          Постачальник зобовʼязаний тримати 230 В ±10 %, тобто 207–253 В
          (ДСТУ EN 50160). Частка часу поза цими межами — порушення, і ці
          зчитування можна додати до звернення.
        </p>

        <h2 style={{ marginTop: 22 }}>Журнал захисту</h2>
        {!v.recent.length ? (
          <p className="hint" style={{ marginTop: 10 }}>Поки що захист не спрацьовував.</p>
        ) : (
          <div style={{ marginTop: 12, display: 'grid', gap: 8 }}>
            {v.recent.slice(0, 12).map((e) => {
              const k = KIND[e.kind]
              return (
                <div key={e.at + e.kind} style={{
                  padding: '9px 12px', borderRadius: 12, background: 'var(--well)',
                  border: '1px solid rgba(255,255,255,0.05)',
                }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, fontSize: 12 }}>
                    <span style={{ color: k.color, fontWeight: 600 }}>{k.label}</span>
                    <span className="mono" style={{ color: 'var(--ink-3)' }}>
                      {hhmm(e.at)} · {num(e.grid_v, 0)} В
                      {e.applied === false && ' · не записано'}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ink-2)', marginTop: 3 }}>{e.reason}</div>
                </div>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}

function Quality({ title, q }: { title: string; q: VoltageQuality }) {
  const bad = q.share_out_of_range_pct
  const color = bad === null ? 'var(--ink-3)' : bad > 5 ? 'var(--crit)' : bad > 1 ? 'var(--pv)' : 'var(--good)'
  return (
    <div style={{ marginTop: 14 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
        <span style={{ fontSize: 13, color: 'var(--ink-2)' }}>{title}</span>
        <span className="mono" style={{ fontSize: 11, color: 'var(--ink-4)' }}>{q.samples} зчитувань</span>
      </div>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 4 }}>
        <span className="mono" style={{ fontSize: 24, fontWeight: 600, color }}>{num(bad, 1)}</span>
        <span style={{ fontSize: 12, color: 'var(--ink-3)' }}>% часу поза 207–253 В</span>
      </div>
      <div style={{ display: 'grid', gap: 5, marginTop: 7, fontSize: 12, color: 'var(--ink-2)' }}>
        <Row label="нижче 200 В" value={`${num(q.share_below_200_pct, 1)} %`} />
        <Row label="нижче 180 В — мотори не запускаються" value={`${num(q.share_below_180_pct, 1)} %`} />
        <Row label="мінімум / максимум" value={`${num(q.min_v, 0)} / ${num(q.max_v, 0)} В`} />
      </div>
    </div>
  )
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10 }}>
      <span style={{ color: 'var(--ink-3)' }}>{label}</span>
      <span className="mono" style={{ whiteSpace: 'nowrap' }}>{value}</span>
    </div>
  )
}
