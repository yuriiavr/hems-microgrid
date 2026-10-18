import { useEffect, useState } from 'react'
import { getSchedule, putSchedule, type DaySchedule, type Window } from '../api'
import { pad } from '../format'

const iso = (offsetDays: number) => {
  const d = new Date()
  d.setDate(d.getDate() + offsetDays)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

const empty = (date: string, provider: string, group: string): DaySchedule =>
  ({ date, provider, group, source: 'manual', updated_at: '', windows: [] })

/** Ручне введення вікон — для операторів, у яких немає машинного джерела розкладу.
    Макет цього випадку не описує, тож тримаємось його ж стилю рядків і кнопок. */
export function ScheduleEditor({ provider, group }: { provider: string; group: string }) {
  const [date, setDate] = useState(iso(0))
  const [day, setDay] = useState<DaySchedule | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    getSchedule().then((s) => {
      setDay(s.days.find((d) => d.date === date) ?? empty(date, provider, group))
      setSaved(false)
    }).catch(() => setDay(empty(date, provider, group)))
  }, [date, provider, group])

  if (!day) return <p className="hint">Завантаження…</p>
  const patch = (windows: Window[]) => { setDay({ ...day, windows }); setSaved(false) }

  const timeInput = {
    background: 'var(--well)', border: '1px solid rgba(255,255,255,0.08)', color: 'var(--ink)',
    borderRadius: 10, padding: '7px 10px', fontSize: 14, fontFamily: 'var(--mono)',
  } as const

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div className="setting-row">
        Доба
        <div className="seg" style={{ background: 'var(--well)' }}>
          {[['Сьогодні', iso(0)], ['Завтра', iso(1)]].map(([label, value]) => (
            <button key={value} aria-pressed={date === value} onClick={() => setDate(value)}
                    style={{ padding: '7px 12px', fontSize: 13 }}>{label}</button>
          ))}
        </div>
      </div>

      {day.windows.map((w, i) => (
        <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input type="time" value={w.start} style={timeInput}
                 onChange={(e) => patch(day.windows.map((x, k) => (k === i ? { ...x, start: e.target.value } : x)))} />
          <span style={{ color: 'var(--ink-4)' }}>–</span>
          <input type="time" value={w.end} style={timeInput}
                 onChange={(e) => patch(day.windows.map((x, k) => (k === i ? { ...x, end: e.target.value } : x)))} />
          <button onClick={() => patch(day.windows.filter((_, k) => k !== i))} style={{
            marginLeft: 'auto', border: '1px solid rgba(255,255,255,0.08)', background: 'transparent',
            color: 'var(--ink-3)', borderRadius: 10, padding: '7px 12px', fontSize: 13, cursor: 'pointer',
          }}>Прибрати</button>
        </div>
      ))}

      <div style={{ display: 'flex', gap: 8 }}>
        <button onClick={() => patch([...day.windows, { start: '18:00', end: '22:00', kind: 'off' }])} style={{
          border: '1px solid rgba(255,255,255,0.08)', background: 'transparent', color: 'var(--ink)',
          borderRadius: 10, padding: '9px 14px', fontSize: 14, cursor: 'pointer',
        }}>Додати вікно</button>
        <button className="btn-green" onClick={async () => {
          setDay(await putSchedule({ ...day, provider, group }))
          setSaved(true)
        }}>{saved ? 'Збережено' : 'Зберегти розклад'}</button>
      </div>
      {!day.windows.length && <p className="hint">Вікон немає — доба без відключень.</p>}
    </div>
  )
}
