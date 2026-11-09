import { useState } from 'react'
import { getSettings, putSettings, type PlanLimits, type PlanState } from '../api'

type Mode = PlanState['mode']

const MODES: { key: Mode; label: string; what: string }[] = [
  { key: 'off', label: 'Вимкнено', what: 'система нічого не рахує і нічого не чіпає' },
  { key: 'shadow', label: 'Тіньовий', what: 'рахує план і пише в журнал, інвертор не чіпає' },
  { key: 'active', label: 'Активний', what: 'записує команди в регістри інвертора' },
]

/** Перемикач режиму керування — єдиний спосіб дозволити системі писати в інвертор.
 *
 * Стоїть тут, а не в налаштуваннях, навмисно: вмикати записи власник має,
 * дивлячись на план і на перелік регістрів, які підуть в обладнання, а не в
 * списку полів поруч із адресою Home Assistant.
 *
 * Перехід в «активний» вимагає окремого підтвердження. Решта переходів — ні:
 * вимкнути або повернутися в тіньовий завжди можна одним рухом, і ставити
 * перепону на шляху до безпечнішого стану не можна.
 */
export function ControlMode({ mode, limits, onChange }: {
  mode: Mode
  limits: PlanLimits
  onChange: () => void
}) {
  const [ask, setAsk] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const apply = async (next: Mode) => {
    setBusy(true)
    setError(null)
    try {
      const s = await getSettings()
      await putSettings({ ...s, control_mode: next })
      setAsk(false)
      onChange()
    } catch (e) {
      setError(String(e))
    } finally {
      setBusy(false)
    }
  }

  const pick = (next: Mode) => (next === 'active' && mode !== 'active' ? setAsk(true) : apply(next))

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {MODES.map((m) => (
          <button key={m.key} onClick={() => pick(m.key)} disabled={busy || m.key === mode}
                  title={m.what}
                  style={{
                    padding: '8px 14px', borderRadius: 10, fontSize: 13, fontWeight: 600,
                    cursor: m.key === mode ? 'default' : 'pointer',
                    background: m.key === mode ? 'var(--pop)' : 'transparent',
                    color: m.key === mode ? 'var(--ink)' : 'var(--ink-3)',
                    border: `1px solid ${m.key === mode ? 'var(--line)' : 'var(--line-soft)'}`,
                  }}>{m.label}</button>
        ))}
      </div>
      <p className="hint" style={{ margin: 0 }}>{MODES.find((m) => m.key === mode)?.what}</p>

      {ask && (
        <div style={{
          borderRadius: 12, padding: '14px 16px', background: 'var(--well)',
          border: '1px solid rgba(208,59,59,0.35)', display: 'flex', flexDirection: 'column', gap: 10,
        }}>
          <strong style={{ fontSize: 14 }}>Дозволити запис у ваш інвертор?</strong>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, color: 'var(--ink-2)', lineHeight: 1.6 }}>
            <li>Система змінюватиме режим виходу, струм заряду й пороги переходу на мережу.</li>
            <li>Не частіше ніж {limits.max_writes_per_hour} записів на годину.</li>
            <li>{limits.optimizer_mode === 'reserve_only'
              ? 'Батарея лишається зарядженою: розряджати її заради тарифу система не буде.'
              : `Заряд не опуститься під резерв ${limits.reserve_soc_pct.toFixed(0)} %, поки є мережа.`}</li>
            <li>Кожен запис видно в журналі нижче; вимкнути можна будь-якої миті.</li>
          </ul>
          <div style={{ display: 'flex', gap: 8 }}>
            <button onClick={() => apply('active')} disabled={busy}
                    style={{
                      padding: '8px 14px', borderRadius: 10, fontSize: 13, fontWeight: 600,
                      background: 'rgba(208,59,59,0.18)', color: 'var(--crit)',
                      border: '1px solid rgba(208,59,59,0.45)', cursor: 'pointer',
                    }}>{busy ? 'Вмикаю…' : 'Так, дозволяю'}</button>
            <button onClick={() => setAsk(false)} disabled={busy}
                    style={{
                      padding: '8px 14px', borderRadius: 10, fontSize: 13,
                      background: 'transparent', color: 'var(--ink-3)',
                      border: '1px solid var(--line)', cursor: 'pointer',
                    }}>Не зараз</button>
          </div>
        </div>
      )}

      {error && <p style={{ margin: 0, fontSize: 13, color: 'var(--crit)' }}>Не вдалося змінити режим: {error}</p>}
    </div>
  )
}
