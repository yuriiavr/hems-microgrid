import { useEffect, useState } from 'react'
import { getControl, type Control } from '../api'
import { hhmm } from '../format'

/** Тіньовий режим: контур показує, що зробив би, але інвертора не чіпає.
    Поки власник не погодиться з рішеннями, записувати в регістри не можна. */
export function ControlPanel() {
  const [data, setData] = useState<Control | null>(null)

  useEffect(() => {
    const load = () => getControl().then(setData).catch(() => {})
    load()
    const id = setInterval(load, 60_000)
    return () => clearInterval(id)
  }, [])

  if (!data) return <div className="card">Завантаження…</div>
  const c = data.current

  return (
    <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="row-split">
        <h2>Контур керування</h2>
        <span className="badge" style={{
          padding: '5px 11px', borderRadius: 999, fontSize: 12, fontWeight: 600,
          background: data.writes_registers ? 'rgba(208,59,59,0.16)' : 'rgba(255,255,255,0.06)',
          color: data.writes_registers ? 'var(--crit)' : 'var(--ink-2)',
          border: '1px solid var(--line)',
        }}>
          {data.writes_registers ? 'керує інвертором' : 'тіньовий режим'}
        </span>
      </div>

      {!c ? (
        <p className="hint">Контур ще не прийняв жодного рішення — зачекайте перше зчитування.</p>
      ) : (
        <>
          <div style={{
            display: 'flex', alignItems: 'center', gap: 14, padding: '14px 16px', borderRadius: 16,
            background: 'rgba(255,255,255,0.035)', border: '1px solid rgba(255,255,255,0.06)',
          }}>
            <div style={{
              width: 44, height: 44, borderRadius: '50%', flex: 'none', display: 'grid', placeItems: 'center',
              background: c.charge ? 'rgba(25,158,112,0.16)' : 'rgba(255,255,255,0.06)',
              color: c.charge ? 'var(--bat-bright)' : 'var(--ink-3)', fontSize: 20,
            }}>{c.charge ? '↓' : '⏸'}</div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 15, fontWeight: 600 }}>
                {c.charge ? 'Заряджав би від мережі' : 'Заряд не потрібен'}
              </div>
              <div className="hint" style={{ marginTop: 3 }}>{c.reason}</div>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(140px,1fr))', gap: 10 }}>
            <div className="tile"><div className="k">Заряд зараз</div><div className="v mono">{c.soc_pct ?? '—'} %</div></div>
            <div className="tile">
              <div className="k">Треба на вікно</div>
              <div className="v mono">{c.required_soc_pct ?? '—'} %</div>
            </div>
            <div className="tile">
              <div className="k">Тариф</div>
              <div className="v">{c.cheap_hour ? 'дешева зона' : 'дорога зона'}</div>
            </div>
          </div>

          <div>
            <div className="hint" style={{ marginBottom: 6 }}>Журнал рішень</div>
            {data.recent.slice(0, 10).map((d, i) => (
              <div key={i} style={{
                display: 'grid', gridTemplateColumns: '58px 18px minmax(0,1fr) auto', gap: 10,
                alignItems: 'center', padding: '9px 0', borderTop: '1px solid rgba(255,255,255,0.05)', fontSize: 13,
              }}>
                <span className="mono" style={{ color: 'var(--ink-3)' }}>{hhmm(d.at)}</span>
                <span style={{ color: d.charge ? 'var(--bat-bright)' : 'var(--ink-4)' }}>{d.charge ? '↓' : '⏸'}</span>
                <span style={{ color: 'var(--ink-2)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {d.reason}
                </span>
                <span className="mono" style={{ color: 'var(--ink-4)', fontSize: 12 }}>{d.soc_pct ?? '—'}%</span>
              </div>
            ))}
            {!data.recent.length && <p className="hint">Поки порожньо.</p>}
          </div>

          <p className="hint">
            Контур нічого не змінює в інверторі. Коли рішення в журналі виглядатимуть
            розумно кілька днів поспіль — вмикаємо запис у регістри.
          </p>
        </>
      )}
    </section>
  )
}
