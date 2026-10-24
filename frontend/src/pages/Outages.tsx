import type { DaySchedule, Schedule, Window } from '../api'
import { hhmm, humanMinutes, pad } from '../format'

const AXIS = [0, 3, 6, 9, 12, 15, 18, 21, 24]
const DOW = ['Нд', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб']

const minutes = (hm: string) => +hm.slice(0, 2) * 60 + +hm.slice(3, 5)

/** Вікно → позиція в колонці доби. Вікно через північ обрізаємо до 24:00:
    решта належить наступній добі й приїде в її ж розкладі. */
function block(w: Window) {
  const from = minutes(w.start)
  const to = w.end === '00:00' ? 1440 : Math.max(minutes(w.end), from)
  const dur = to - from
  return {
    top: `${(from / 1440) * 100}%`,
    height: `${(dur / 1440) * 100}%`,
    short: `${w.start}–${w.end === '00:00' ? '24:00' : w.end}`,
    dur: `${(dur / 60).toFixed(dur % 60 ? 1 : 0)} год`,
    minutes: dur,
    maybe: w.kind === 'maybe',
    tall: dur >= 150,
  }
}

const offMinutes = (d: DaySchedule) =>
  d.windows.filter((w) => w.kind === 'off').reduce((s, w) => s + block(w).minutes, 0)

function nowPct() {
  const d = new Date()
  return `${((d.getHours() * 60 + d.getMinutes()) / 1440) * 100}%`
}

export function Outages({ schedule, group }: { schedule: Schedule | null; group: string }) {
  const today = new Date()
  const week = Array.from({ length: 7 }, (_, i) => {
    const date = new Date(today)
    date.setDate(today.getDate() + i)
    const iso = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
    return { iso, date, day: schedule?.days.find((d) => d.date === iso) ?? null, isToday: i === 0 }
  })
  const next = schedule?.next ?? null

  return (
    <div className="cols">
      <section className="card" style={{ flex: '2 1 600px', minWidth: 0 }}>
        <div className="row-split" style={{ marginBottom: 18 }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 12 }}>
            <h2>Графік відключень</h2>
            <span style={{ fontSize: 13, color: 'var(--ink-3)' }}>{group ? `черга ${group}` : 'черга не обрана'}</span>
          </div>
          <div style={{ display: 'flex', gap: 14, fontSize: 12, color: 'var(--ink-2)' }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <i style={{ width: 10, height: 10, borderRadius: 3, background: 'linear-gradient(180deg,#22b582,#147a57)' }} />Без світла
            </span>
            <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <i style={{
                width: 10, height: 10, borderRadius: 3, border: '1px solid rgba(47,197,143,0.5)',
                background: 'repeating-linear-gradient(-45deg,rgba(47,197,143,0.6) 0 2px,rgba(47,197,143,0.15) 2px 4px)',
              }} />Можливо
            </span>
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '40px repeat(7,minmax(0,1fr))', columnGap: 8 }}>
          <div />
          {week.map((w) => (
            <div key={w.iso} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, paddingBottom: 12 }}>
              <span style={{ fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', color: w.isToday ? 'var(--ink)' : 'var(--ink-3)' }}>
                {DOW[w.date.getDay()]}
              </span>
              <span className="mono" style={{
                width: 36, height: 36, borderRadius: '50%', display: 'grid', placeItems: 'center',
                fontSize: 16, fontWeight: 600,
                background: w.isToday ? 'var(--ink)' : 'transparent',
                color: w.isToday ? '#0d0d0d' : 'var(--ink-2)',
              }}>{w.date.getDate()}</span>
            </div>
          ))}

          <div style={{ position: 'relative', height: 440 }}>
            {AXIS.map((t) => (
              <span key={t} className="mono" style={{
                position: 'absolute', right: 0, top: `${(t / 24) * 100}%`,
                transform: 'translateY(-50%)', fontSize: 10, color: 'var(--ink-4)',
              }}>{pad(t)}</span>
            ))}
          </div>

          {week.map((w) => (
            <div key={w.iso} style={{
              position: 'relative', height: 440, borderRadius: 14, overflow: 'hidden',
              background: w.isToday ? 'rgba(255,255,255,0.035)' : 'rgba(255,255,255,0.015)',
              border: `1px solid ${w.isToday ? 'rgba(255,255,255,0.12)' : 'rgba(255,255,255,0.04)'}`,
            }}>
              {AXIS.map((t) => (
                <div key={t} style={{ position: 'absolute', left: 0, right: 0, top: `${(t / 24) * 100}%`, borderTop: '1px solid rgba(255,255,255,0.045)' }} />
              ))}

              {!w.day && (
                <div style={{
                  position: 'absolute', inset: 0, display: 'grid', placeItems: 'center',
                  padding: 8, textAlign: 'center', fontSize: 11, color: 'var(--ink-4)', lineHeight: 1.4,
                }}>розклад ще не опубліковано</div>
              )}

              {w.day?.windows.map((win, i) => {
                const b = block(win)
                return (
                  <div key={i} style={{
                    position: 'absolute', left: 5, right: 5,
                    top: `calc(${b.top} + 2px)`, height: `calc(${b.height} - 4px)`,
                    borderRadius: 10, overflow: 'hidden',
                    padding: b.tall ? '7px 8px' : '0 8px',
                    display: 'flex', flexDirection: 'column',
                    justifyContent: b.tall ? 'flex-start' : 'center', gap: 2,
                    background: b.maybe
                      ? 'repeating-linear-gradient(-45deg,rgba(47,197,143,0.16) 0 6px,rgba(47,197,143,0.05) 6px 12px)'
                      : 'linear-gradient(180deg,#22b582,#147a57)',
                    border: `1px solid ${b.maybe ? 'rgba(47,197,143,0.45)' : 'rgba(120,240,190,0.3)'}`,
                    boxShadow: b.maybe ? 'none' : '0 8px 24px -10px rgba(25,158,112,0.9)',
                  }}>
                    <span className="mono" style={{ fontSize: 11, fontWeight: 600, whiteSpace: 'nowrap', color: b.maybe ? 'var(--bat-bright)' : '#fff' }}>
                      {b.short}
                    </span>
                    {b.tall && <span style={{ fontSize: 11, color: b.maybe ? 'rgba(47,197,143,0.7)' : 'rgba(255,255,255,0.75)' }}>{b.dur}</span>}
                  </div>
                )
              })}

              {w.isToday && (
                <div style={{ position: 'absolute', left: 0, right: 0, top: nowPct(), height: 2, background: '#fff', boxShadow: '0 0 10px rgba(255,255,255,0.7)' }}>
                  <div style={{ position: 'absolute', left: -1, top: -4, width: 10, height: 10, borderRadius: '50%', background: '#fff' }} />
                  <span className="mono" style={{
                    position: 'absolute', right: 4, top: -9, padding: '2px 6px', borderRadius: 6,
                    background: '#fff', color: '#0d0d0d', fontSize: 10, fontWeight: 600,
                  }}>{new Date().toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })}</span>
                </div>
              )}
            </div>
          ))}

          <div />
          {week.map((w) => (
            <div key={w.iso} className="mono" style={{ textAlign: 'center', paddingTop: 10, fontSize: 12, color: 'var(--ink-3)' }}>
              {w.day ? `${(offMinutes(w.day) / 60).toFixed(offMinutes(w.day) % 60 ? 1 : 0)} год` : '—'}
            </div>
          ))}
        </div>
      </section>

      <section className="card" style={{
        flex: '1 1 340px', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 22,
        background: 'radial-gradient(80% 50% at 50% 0%,rgba(25,158,112,0.16),transparent 70%), var(--card)',
        borderColor: 'rgba(25,158,112,0.22)',
      }}>
        <div className="row-split">
          <h2>{next?.active ? 'Відключення триває' : 'Наступне відключення'}</h2>
          {next && <span className="pill">{next.active ? 'зараз' : 'найближче'}</span>}
        </div>

        {!next ? (
          <p className="hint">
            Розклад не завантажено. Оберіть постачальника й чергу в налаштуваннях —
            або введіть вікна вручну, якщо в оператора немає API.
          </p>
        ) : (
          <>
            <div>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 12 }}>
                <span className="mono" style={{ fontSize: 46, fontWeight: 600, letterSpacing: '-0.03em', lineHeight: 1 }}>{hhmm(next.start)}</span>
                <span style={{ width: 22, height: 2, background: 'var(--ink-4)', borderRadius: 2, alignSelf: 'center' }} />
                <span className="mono" style={{ fontSize: 46, fontWeight: 600, letterSpacing: '-0.03em', lineHeight: 1 }}>{hhmm(next.end)}</span>
              </div>
              <div style={{ marginTop: 10, fontSize: 14, color: 'var(--ink-2)' }}>
                {next.active
                  ? <>лишилось <b style={{ color: 'var(--ink)' }}>{humanMinutes(next.hours_left * 60)}</b></>
                  : <>через <b style={{ color: 'var(--ink)' }}>{humanMinutes(next.in_minutes)}</b></>} · {next.hours} год
              </div>
            </div>

            <div className="tile" style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
              <div style={{ flex: 1 }}>
                <div className="k">Заряд після</div>
                <div className="mono" style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 4 }}>
                  <span style={{ fontSize: 15, color: 'var(--ink-3)' }}>{next.soc_now ?? '—'}%</span>
                  {/* Поки чекаємо на вікно, інвертор тихо тягне з АКБ — показуємо,
                      з чим воно реально почнеться, а не з нинішнім зарядом. */}
                  {next.soc_at_start_pct !== null && next.soc_now !== null
                    && Math.abs(next.soc_at_start_pct - next.soc_now) >= 0.5 && (
                    <>
                      <span style={{ color: 'var(--ink-4)' }}>→</span>
                      <span style={{ fontSize: 15, color: 'var(--ink-3)' }} title="заряд на початок вікна">
                        {next.soc_at_start_pct}%
                      </span>
                    </>
                  )}
                  <span style={{ color: 'var(--ink-4)' }}>→</span>
                  <span style={{ fontSize: 24, fontWeight: 600, color: next.depletes_at ? 'var(--crit)' : 'var(--bat-bright)' }}>
                    {next.soc_after_pct ?? '—'}%
                  </span>
                </div>
                <div style={{ position: 'relative', height: 6, borderRadius: 3, background: 'rgba(255,255,255,0.07)', marginTop: 10 }}>
                  <div style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: `${Math.max(0, next.soc_after_pct ?? 0)}%`, borderRadius: '3px 0 0 3px', background: 'var(--bat)' }} />
                  <div style={{
                    position: 'absolute', top: 0, bottom: 0, left: `${Math.max(0, next.soc_after_pct ?? 0)}%`,
                    width: `${Math.max(0, (next.soc_now ?? 0) - (next.soc_after_pct ?? 0))}%`,
                    background: 'repeating-linear-gradient(-45deg,rgba(47,197,143,0.5) 0 3px,rgba(47,197,143,0.15) 3px 6px)',
                  }} />
                  <div style={{ position: 'absolute', top: -3, bottom: -3, left: `${next.cutoff_pct}%`, width: 2, borderRadius: 1, background: 'var(--ink-3)' }} />
                </div>
              </div>
              <div style={{
                width: 44, height: 44, borderRadius: '50%', flex: 'none', display: 'grid', placeItems: 'center',
                background: next.depletes_at ? 'rgba(208,59,59,0.16)' : 'rgba(25,158,112,0.16)',
                boxShadow: `0 0 24px -6px ${next.depletes_at ? 'rgba(208,59,59,0.8)' : 'rgba(25,158,112,0.8)'}`,
                color: next.depletes_at ? 'var(--crit)' : 'var(--bat-bright)', fontSize: 20,
              }}>{next.depletes_at ? '!' : '✓'}</div>
            </div>

            <div style={{ fontSize: 12, color: 'var(--ink-3)' }}>
              тягне {next.draw_w} Вт · {next.draw_source}
            </div>

            <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
              <div style={{ fontSize: 12, color: 'var(--ink-3)', marginBottom: 6 }}>Далі</div>
              {week.flatMap((w) => (w.day?.windows ?? []).map((win) => ({ w, win, b: block(win) })))
                .filter(({ w, b }) => !(w.isToday && minutes(b.short.slice(0, 5)) * 60000 + +new Date().setHours(0, 0, 0, 0) < Date.now()))
                .slice(0, 6)
                .map(({ w, b }, i) => (
                  <div key={i} style={{
                    display: 'grid', gridTemplateColumns: '58px minmax(0,1fr) auto', alignItems: 'center',
                    gap: 12, padding: '11px 0', borderTop: '1px solid rgba(255,255,255,0.05)',
                  }}>
                    <span style={{ fontSize: 13, color: 'var(--ink-2)' }}>{DOW[w.date.getDay()]} {w.date.getDate()}</span>
                    <span className="mono" style={{ fontSize: 14, fontWeight: 600 }}>{b.short}</span>
                    <span className="mono" style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--ink-3)' }}>
                      <span style={{ width: Math.round(b.minutes / 10), height: 6, borderRadius: 3, background: 'linear-gradient(90deg,#22b582,#147a57)' }} />
                      {b.dur}
                    </span>
                  </div>
                ))}
            </div>
          </>
        )}
      </section>
    </div>
  )
}
