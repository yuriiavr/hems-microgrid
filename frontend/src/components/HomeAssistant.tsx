import { useEffect, useState } from 'react'
import {
  getAppliances, getHaStatus, getShedding, putAppliances,
  type Appliance, type ApplianceRule, type HaStatus, type Shedding,
} from '../api'

const RULES: { id: ApplianceRule; label: string; note: string }[] = [
  { id: 'keep', label: 'Не вимикати', note: 'критичне: насос котла, роутер, холодильник' },
  { id: 'outage', label: 'На час відключення', note: 'бойлер, пральна машина' },
  { id: 'if_short', label: 'Якщо заряду бракує', note: 'вимкнеться, лише коли прогноз каже, що не дотягнемо' },
]

export function HomeAssistant() {
  const [status, setStatus] = useState<HaStatus | null>(null)
  const [items, setItems] = useState<Appliance[]>([])
  const [shedding, setShedding] = useState<Shedding | null>(null)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    getHaStatus().then(setStatus).catch(() => {})
    getAppliances().then(setItems).catch(() => {})
    getShedding().then(setShedding).catch(() => {})
  }, [])

  if (!status) return <div className="card">Завантаження…</div>

  const ruleOf = (id: string): ApplianceRule =>
    items.find((a) => a.entity_id === id)?.rule ?? 'keep'

  const setRule = (e: { entity_id: string; name: string }, rule: ApplianceRule) => {
    const rest = items.filter((a) => a.entity_id !== e.entity_id)
    setItems(rule === 'keep' ? rest : [...rest, { entity_id: e.entity_id, name: e.name, rule, power_w: 0 }])
    setSaved(false)
  }

  return (
    <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="row-split">
        <h2>Home Assistant</h2>
        <span className={`badge ${status.connected ? 'ok' : 'bad'}`} style={{
          padding: '5px 11px', borderRadius: 999, fontSize: 12, fontWeight: 600,
          border: '1px solid var(--line)', color: status.connected ? 'var(--bat-bright)' : 'var(--crit)',
        }}>
          {status.connected ? 'підключено' : status.configured ? 'немає звʼязку' : 'не налаштовано'}
        </span>
      </div>

      {status.error && <p className="hint" style={{ color: 'var(--crit)' }}>{status.error}</p>}

      {!status.connected ? (
        <p className="hint">
          Вкажіть адресу й токен Home Assistant у <code>data/settings.json</code>, щоб система
          могла керувати приладами під час відключень.
        </p>
      ) : !status.entities.length ? (
        <p className="hint">
          Керованих приладів не знайдено. Службові перемикачі самих пристроїв
          (LED, автооновлення) система свідомо не показує — вимикати їх безглуздо.
        </p>
      ) : (
        <>
          <p className="hint">
            Для кожного приладу оберіть, що з ним робити, коли зникає світло.
          </p>
          {status.entities.map((e) => (
            <div key={e.entity_id} style={{
              padding: '12px 14px', borderRadius: 14, background: 'var(--row)',
              display: 'flex', flexDirection: 'column', gap: 9,
            }}>
              <div className="row-split" style={{ alignItems: 'baseline' }}>
                <div>
                  <b style={{ fontSize: 14 }}>{e.name}</b>
                  <span className="mono" style={{ color: 'var(--ink-4)', fontSize: 11, marginLeft: 8 }}>
                    {e.entity_id}
                  </span>
                </div>
                <span className="hint">зараз {e.state === 'on' ? 'увімкнено' : 'вимкнено'}</span>
              </div>
              <div className="seg" style={{ background: 'var(--well)' }}>
                {RULES.map((r) => (
                  <button key={r.id} aria-pressed={ruleOf(e.entity_id) === r.id}
                          onClick={() => setRule(e, r.id)}
                          style={{ padding: '7px 10px', fontSize: 12.5 }} title={r.note}>
                    {r.label}
                  </button>
                ))}
              </div>
            </div>
          ))}

          <button className="btn-green" style={{ alignSelf: 'flex-start' }}
                  onClick={async () => {
                    setItems(await putAppliances(items))
                    setShedding(await getShedding())
                    setSaved(true)
                  }}>
            {saved ? 'Збережено' : 'Зберегти правила'}
          </button>
        </>
      )}

      {shedding && (
        <div className="tile">
          <div className="k">План скидання просто зараз</div>
          <div className="v" style={{ fontSize: 15 }}>
            {shedding.outage
              ? shedding.actions.length
                ? `вимкнути ${shedding.actions.filter((a) => a.turn_off).length} прилад(ів), звільнить ~${shedding.saved_w} Вт`
                : 'нічого вимикати не треба'
              : 'світло є — скидання не потрібне'}
          </div>
          <div className="hint" style={{ marginTop: 6 }}>
            Режим «{shedding.mode}»: система поки лише рахує план і нічого не вимикає.
          </div>
        </div>
      )}
    </section>
  )
}
