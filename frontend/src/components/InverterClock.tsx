import { useEffect, useState } from 'react'

import { getClock, getSettings, putSettings, syncClock, type Clock, type ClockSync } from '../api'
import { humanMinutes } from '../format'

const sign = (s: number) => (s >= 0 ? 'поспішає на' : 'відстає на')

/** Годинник інвертора і кнопка його виставити.
 *
 * Інвертор не знає про часові зони: після осіннього переведення часу він
 * лишається на годину попереду, а далі додається власний хід його RTC. За цим
 * годинником працюють програми 3–6 — вікна живлення дому від мережі й заряду
 * від мережі, — тож годинник, що біжить на годину, зсуває їх на годину.
 */
export function InverterClock() {
  const [c, setC] = useState<Clock | null>(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<ClockSync | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = (fresh = false) =>
    getClock(fresh).then((x) => { setC(x); setError(null) }).catch((e) => setError(String(e)))

  useEffect(() => {
    load()
    const id = setInterval(() => load(), 60_000)
    return () => clearInterval(id)
  }, [])

  const run = async (force: boolean) => {
    setBusy(true)
    setError(null)
    try {
      setResult(await syncClock(force))
      await load(true)
    } catch (e) {
      setError(String(e))
    } finally {
      setBusy(false)
    }
  }

  const toggleAuto = async () => {
    if (!c) return
    const s = await getSettings()
    await putSettings({ ...s, clock_autosync: !c.autosync })
    setC({ ...c, autosync: !c.autosync })
  }

  if (!c) {
    return (
      <section className="card">
        <h2>Годинник інвертора</h2>
        <p className="hint" style={{ marginTop: 10 }}>{error ?? 'Читаю регістри…'}</p>
      </section>
    )
  }

  const drift = c.drift_s
  const off = drift !== null && Math.abs(drift) >= c.tolerance_s
  const color = drift === null ? 'var(--ink-4)' : off ? 'var(--pv)' : 'var(--good)'

  return (
    <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="row-split" style={{ alignItems: 'baseline' }}>
        <h2>Годинник інвертора</h2>
        <span className="mono" style={{ fontSize: 12, color: 'var(--ink-3)' }}>регістри 45–50</span>
      </div>

      <div className="row-split">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span style={{ width: 8, height: 8, borderRadius: '50%', background: color, boxShadow: `0 0 10px ${color}` }} />
          <span className="mono" style={{ fontSize: 18, fontWeight: 600 }}>
            {c.inverter ? c.inverter.replace('T', ' ') : '—'}
          </span>
        </div>
        <button onClick={() => run(off)} disabled={busy} style={{
          border: `1px solid ${off ? 'rgba(250,178,25,0.45)' : 'rgba(255,255,255,0.12)'}`,
          background: off ? 'rgba(250,178,25,0.12)' : 'var(--row)',
          color: off ? 'var(--pv)' : 'var(--ink-2)',
          cursor: busy ? 'progress' : 'pointer',
          padding: '9px 14px', borderRadius: 10, fontSize: 12.5, fontWeight: 600,
        }}>{busy ? 'виставляю…' : 'Виставити за системним часом'}</button>
      </div>

      <p className="hint" style={{ margin: 0 }}>
        {drift === null
          ? 'Годинник не прочитався — інвертор не відповів на читання регістрів.'
          : off
            ? `Годинник ${sign(drift)} ${humanMinutes(Math.abs(drift) / 60)}. ` +
              'За ним інвертор відпрацьовує власні вікна живлення від мережі й заряду ' +
              'від мережі, тож поки він бреше, вікна зсунуті на стільки ж.'
            : `Годинник ${sign(drift)} ${Math.round(Math.abs(drift))} с — у межах допуску ` +
              `${Math.round(c.tolerance_s)} с. Образ регістра оновлюється грубо, і менші значення ` +
              'тут просто не вимірюються.'}
      </p>

      <label className="setting-row" style={{ cursor: 'pointer' }}>
        <span>
          Виставляти самому
          <span className="hint" style={{ display: 'block', marginTop: 2 }}>
            Раз на годину звіряється й виправляє, якщо розходження більше за допуск.
          </span>
        </span>
        <input type="checkbox" checked={c.autosync} onChange={toggleAuto}
               style={{ width: 18, height: 18, accentColor: 'var(--bat)', cursor: 'pointer' }} />
      </label>

      {error && <p className="hint" style={{ color: 'var(--crit)', margin: 0 }}>{error}</p>}
      {result && (
        <p className="hint" style={{ margin: 0, color: result.write ? 'var(--good)' : 'var(--ink-3)' }}>
          {result.write
            ? `Виставлено: було ${Math.round(result.before.drift_s ?? 0)} с, стало ` +
              `${Math.round(result.after.drift_s ?? 0)} с.`
            : result.reason}
        </p>
      )}
    </section>
  )
}
