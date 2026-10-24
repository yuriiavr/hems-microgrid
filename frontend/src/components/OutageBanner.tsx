import { useEffect, useState } from 'react'
import { getOutageNow, type OutageNow } from '../api'
import { hhmm, humanMinutes } from '../format'

/** Смуга поверх сторінок: світла немає просто зараз.
    Аварійне відключення відрізняється від планового тим, що кінець невідомий —
    і це треба показувати чесно, а не малювати порожній графік. */
export function OutageBanner() {
  const [now, setNow] = useState<OutageNow | null>(null)

  useEffect(() => {
    const load = () => getOutageNow().then(setNow).catch(() => {})
    load()
    const id = setInterval(load, 30_000)
    return () => clearInterval(id)
  }, [])

  if (!now?.active) return null
  const emergency = now.kind === 'emergency'
  const color = emergency ? 'var(--crit)' : 'var(--grid-c)'

  return (
    <div className="card" style={{
      borderColor: `${color}66`,
      background: `radial-gradient(120% 140% at 0% 0%, ${color}22, transparent 70%), var(--card)`,
      display: 'flex', gap: 18, alignItems: 'center', flexWrap: 'wrap',
    }}>
      <div style={{
        width: 44, height: 44, borderRadius: '50%', flex: 'none', display: 'grid', placeItems: 'center',
        background: `${color}26`, color, fontSize: 22, fontWeight: 700,
      }}>{emergency ? '!' : '⏻'}</div>

      <div style={{ flex: '1 1 240px', minWidth: 0 }}>
        <div style={{ fontSize: 15, fontWeight: 600 }}>
          {emergency ? 'Аварійне відключення' : 'Планове відключення'}
          <span style={{ color: 'var(--ink-3)', fontWeight: 400, marginLeft: 8 }}>
            триває {humanMinutes(now.minutes ?? 0)}
          </span>
        </div>
        <div className="hint" style={{ marginTop: 4 }}>
          {emergency
            ? now.end
              ? `Немає в графіку — кінець невідомий. За минулими випадками орієнтовно до ${hhmm(now.end)}.`
              : 'Немає в графіку — кінець невідомий, і минулих випадків для оцінки ще замало.'
            : now.end ? `За графіком світло мають дати о ${hhmm(now.end)}.` : ''}
        </div>
      </div>

      {now.soc_at_end !== null && now.soc_at_end !== undefined && (
        <div style={{ textAlign: 'right' }}>
          <div className="hint">{emergency ? 'якщо триватиме як зазвичай' : 'заряд на кінець'}</div>
          <div className="mono" style={{ fontSize: 24, fontWeight: 600, color: now.enough ? 'var(--bat-bright)' : 'var(--crit)' }}>
            {now.soc_now}% → {now.soc_at_end}%
          </div>
          {!now.enough && (
            <div className="hint" style={{ color: 'var(--crit)' }}>
              заряду не вистачить до кінця
            </div>
          )}
        </div>
      )}
    </div>
  )
}
