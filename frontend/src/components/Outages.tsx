import { useEffect, useState } from 'react'
import { getOutageHistory, getSchedule, type OutageHistory, type Schedule } from '../api'

const hhmm = (iso: string) => new Date(iso).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })
const dmy = (iso: string) => new Date(iso).toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit' })

const humanMinutes = (m: number) => {
  const h = Math.floor(m / 60)
  return h ? `${h} год ${m % 60} хв` : `${m} хв`
}

/** Найближче відключення і головне питання: чи вистачить заряду на нього. */
export function NextOutage() {
  const [schedule, setSchedule] = useState<Schedule | null>(null)
  useEffect(() => {
    const load = () => getSchedule().then(setSchedule)
    load()
    const id = setInterval(load, 60_000)
    return () => clearInterval(id)
  }, [])

  const next = schedule?.next
  if (!next) {
    return (
      <div className="card">
        <h2>Найближче відключення</h2>
        <p className="hint">
          Розклад не задано. Оберіть постачальника й чергу в налаштуваннях або введіть
          вікна вручну — тоді система рахуватиме, чи вистачає заряду.
        </p>
      </div>
    )
  }

  const need = next.required_soc_pct
  const have = next.soc_now
  const enough = next.depletes_at === null

  return (
    <div className="card">
      <h2>{next.active ? 'Відключення триває' : 'Найближче відключення'}</h2>
      <div className="value" style={{ fontSize: 27, fontWeight: 600 }}>
        {hhmm(next.start)}–{hhmm(next.end)}
        <span className="unit" style={{ fontSize: 14, color: 'var(--text-secondary)', marginLeft: 8 }}>
          {next.hours} год
        </span>
      </div>
      <div className="sub" style={{ color: 'var(--text-secondary)', marginTop: 4 }}>
        {next.active ? 'почалось' : `через ${humanMinutes(Math.max(0, next.in_minutes))}`}
        {' · '}середнє навантаження {next.avg_load_w} Вт
      </div>

      {need !== null && have !== null && (
        <>
          <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 14, fontSize: 13 }}>
            <span style={{ color: 'var(--text-secondary)' }}>
              {next.active ? 'Залишиться після відключення' : 'Залишиться, якщо почнеться зараз'}
            </span>
            <span style={{ fontVariantNumeric: 'tabular-nums' }}>
              <b style={{ fontSize: 16 }}>{next.soc_after_pct ?? '—'} %</b>
              <span style={{ color: 'var(--text-muted)' }}> ← зараз {have} %</span>
            </span>
          </div>

          {/* Смужка: лишок після вікна, витрата за вікно і недоторканний залишок до відсічки */}
          <div className="meter" style={{ marginTop: 8, display: 'flex' }}>
            <i style={{
              width: `${Math.max(0, Math.min(100, next.soc_after_pct ?? 0))}%`,
              background: enough ? 'var(--good)' : 'var(--critical)', borderRadius: 0,
            }} />
            <i style={{
              width: `${Math.max(0, Math.min(100, have - (next.soc_after_pct ?? have)))}%`,
              background: 'var(--series-2)', opacity: 0.45, borderRadius: 0,
            }} />
            <u style={{ left: `${next.cutoff_pct}%` }} title={`відсічка ${next.cutoff_pct} %`} />
          </div>

          <div className="sub" style={{ color: 'var(--text-muted)', marginTop: 6, fontSize: 12 }}>
            тягне {next.draw_w} Вт · {next.draw_source} · лишилось {next.hours_left} год
            {' · '}відсічка {next.cutoff_pct} %
          </div>

          <div style={{ marginTop: 10 }}>
            {next.depletes_at ? (
              <span className="badge bad">
                <i />Заряду не вистачить — відсічка близько {hhmm(next.depletes_at)}
              </span>
            ) : (
              <span className="badge ok"><i />Заряду вистачає на все вікно</span>
            )}
          </div>
        </>
      )}

      <div style={{ marginTop: 12, fontSize: 12 }}>
        <span className="badge">
          {schedule?.origin === 'yasno' ? 'офіційний розклад постачальника' : 'розклад введено вручну'}
        </span>
      </div>

      {schedule?.days.map((d) => (
        <div key={d.date} style={{ marginTop: 12, fontSize: 12, color: 'var(--text-secondary)' }}>
          <b style={{ color: 'var(--text-muted)', fontWeight: 500 }}>{dmy(d.date)}</b>
          {d.group && <> · черга {d.group}</>}
          {' · '}
          {d.windows.length
            ? d.windows.map((w) => `${w.start}–${w.end}`).join(', ')
            : 'без відключень'}
        </div>
      ))}
    </div>
  )
}

/** Відключення, які система зафіксувала сама, і висновок про потрібний резерв. */
export function MeasuredOutages() {
  const [data, setData] = useState<OutageHistory | null>(null)
  useEffect(() => {
    const load = () => getOutageHistory().then(setData)
    load()
    const id = setInterval(load, 120_000)
    return () => clearInterval(id)
  }, [])

  if (!data) return <div className="card">Завантаження…</div>
  const rec = data.recommendation

  return (
    <div className="card">
      <h2>Виміряні відключення</h2>
      {rec.reserve_pct === null ? (
        <p className="hint">
          Поки жодного відключення не зафіксовано. Система розпізнає їх сама — за зникненням
          напруги мережі — і після кількох випадків порахує, який резерв вам справді потрібен,
          за фактично витраченою енергією, а не за паспортними цифрами.
        </p>
      ) : (
        <>
          <div className="value" style={{ fontSize: 27, fontWeight: 600 }}>
            {rec.reserve_pct}<span className="unit">%</span>
          </div>
          <div className="sub" style={{ color: 'var(--text-secondary)' }}>
            рекомендований резерв — покриває 90 % із {rec.outages} зафіксованих відключень
          </div>
          <div className="sub" style={{ color: 'var(--text-muted)', marginTop: 4 }}>
            найдовше {humanMinutes(Math.round(rec.longest_minutes ?? 0))} · найбільше витрачено {rec.worst_kwh} кВт·год
            {' · '}корисна ємність {data.usable_kwh} кВт·год до відсічки {data.cutoff_pct} %
          </div>
        </>
      )}

      {data.outages.length > 0 && (
        <table className="cells" style={{ marginTop: 12 }}>
          <thead>
            <tr><th>Початок</th><th>Тривалість</th><th>SOC</th><th>кВт·год</th></tr>
          </thead>
          <tbody>
            {data.outages.slice(-8).reverse().map((o) => (
              <tr key={o.start}>
                <td>{dmy(o.start)} {hhmm(o.start)}</td>
                <td>{o.ongoing ? 'триває' : humanMinutes(Math.round(o.minutes))}</td>
                <td>{o.soc_start}→{o.soc_end} %</td>
                <td>{o.energy_kwh}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
