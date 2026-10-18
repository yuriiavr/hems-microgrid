import { useEffect, useState } from 'react'
import { getSchedule, putSchedule, type DaySchedule, type Window } from '../api'

const iso = (offsetDays: number) => {
  const d = new Date()
  d.setDate(d.getDate() + offsetDays)
  return d.toISOString().slice(0, 10)
}

const empty = (date: string, provider: string, group: string): DaySchedule =>
  ({ date, provider, group, source: 'manual', updated_at: '', windows: [] })

/** Ручне введення вікон: працює для будь-якого постачальника, навіть коли
    машинного джерела розкладу не існує. */
export function ScheduleEditor({ provider, group }: { provider: string; group: string }) {
  const [date, setDate] = useState(iso(0))
  const [day, setDay] = useState<DaySchedule | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    getSchedule().then((s) => {
      setDay(s.days.find((d) => d.date === date) ?? empty(date, provider, group))
      setSaved(false)
    })
  }, [date, provider, group])

  if (!day) return <p className="hint">Завантаження…</p>

  const patch = (windows: Window[]) => { setDay({ ...day, windows }); setSaved(false) }
  const edit = (i: number, field: 'start' | 'end', value: string) =>
    patch(day.windows.map((w, k) => (k === i ? { ...w, [field]: value } : w)))

  return (
    <div style={{ display: 'grid', gap: 12 }}>
      <label style={{ display: 'grid', gap: 5, fontSize: 13, color: 'var(--text-secondary)' }}>
        Дата
        <select value={date} onChange={(e) => setDate(e.target.value)}>
          <option value={iso(0)}>Сьогодні</option>
          <option value={iso(1)}>Завтра</option>
        </select>
      </label>

      {day.windows.map((w, i) => (
        <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input type="time" value={w.start} onChange={(e) => edit(i, 'start', e.target.value)} />
          <span style={{ color: 'var(--text-muted)' }}>–</span>
          <input type="time" value={w.end} onChange={(e) => edit(i, 'end', e.target.value)} />
          <button type="button" onClick={() => patch(day.windows.filter((_, k) => k !== i))}
                  style={{
                    font: 'inherit', border: '1px solid var(--border)', background: 'transparent',
                    color: 'var(--text-secondary)', borderRadius: 7, padding: '6px 10px', cursor: 'pointer',
                  }}>
            Прибрати
          </button>
        </div>
      ))}

      <div style={{ display: 'flex', gap: 8 }}>
        <button type="button"
                onClick={() => patch([...day.windows, { start: '18:00', end: '22:00', kind: 'off' }])}
                style={{
                  font: 'inherit', border: '1px solid var(--border)', background: 'transparent',
                  color: 'var(--text-primary)', borderRadius: 8, padding: '8px 14px', cursor: 'pointer',
                }}>
          Додати вікно
        </button>
        <button className="primary" type="button" onClick={async () => {
          setDay(await putSchedule({ ...day, provider, group }))
          setSaved(true)
        }}>
          {saved ? 'Збережено' : 'Зберегти розклад'}
        </button>
      </div>
      {day.windows.length === 0 && <p className="hint">Вікон немає — день без відключень.</p>}
    </div>
  )
}
