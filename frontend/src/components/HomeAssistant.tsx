import { useEffect, useState } from 'react'
import {
  getAppliances, getDevices, getHaStatus, getShedding, deviceSwitch, greeAdd, greeDiscover,
  greeRemove, putAppliances, putHaConfig,
  type Appliance, type ApplianceRule, type Devices, type GreeFound, type HaStatus, type Shedding,
} from '../api'

const RULES: { id: ApplianceRule; label: string; note: string }[] = [
  { id: 'keep', label: 'Не вимикати', note: 'критичне: насос котла, роутер, холодильник' },
  { id: 'outage', label: 'На час відключення', note: 'бойлер, пральна машина' },
  { id: 'if_short', label: 'Якщо заряду бракує', note: 'вимкнеться, лише коли прогноз каже, що не дотягнемо' },
]

/** Підключення й керування приладами без жодного рядка коду:
    адреса, токен, перевірка — і далі прилади просто в списку. */
export function HomeAssistant() {
  const [status, setStatus] = useState<HaStatus | null>(null)
  const [devices, setDevices] = useState<Devices | null>(null)
  const [found, setFound] = useState<GreeFound[] | null>(null)
  const [items, setItems] = useState<Appliance[]>([])
  const [shedding, setShedding] = useState<Shedding | null>(null)
  const [url, setUrl] = useState('http://localhost:8123')
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const refresh = () => {
    getHaStatus().then(setStatus).catch(() => {})
    getDevices().then(setDevices).catch(() => {})
    getAppliances().then(setItems).catch(() => {})
    getShedding().then(setShedding).catch(() => {})
  }
  useEffect(refresh, [])
  if (!status) return <div className="card">Завантаження…</div>
  const entities = devices?.entities ?? status.entities

  const connect = async () => {
    setBusy(true); setError(null)
    try {
      const r = await putHaConfig(url, token)
      if (!r.connected) setError(r.error ?? 'не вдалось підключитись')
      else { setToken(''); refresh() }
    } catch { setError('сервер не відповів') } finally { setBusy(false) }
  }

  const toggle = async (entityId: string, on: boolean) => {
    setBusy(true)
    try { await deviceSwitch(entityId, on); refresh() }
    catch { setError('не вдалось перемкнути прилад') } finally { setBusy(false) }
  }

  const ruleOf = (id: string): ApplianceRule => items.find((a) => a.entity_id === id)?.rule ?? 'keep'
  const setRule = (e: { entity_id: string; name: string }, rule: ApplianceRule) => {
    const rest = items.filter((a) => a.entity_id !== e.entity_id)
    setItems(rule === 'keep' ? rest : [...rest, { entity_id: e.entity_id, name: e.name, rule, power_w: 0 }])
    setSaved(false)
  }

  const field = {
    font: 'inherit', padding: '9px 11px', borderRadius: 10, fontSize: 14,
    border: '1px solid rgba(255,255,255,0.08)', background: 'var(--well)', color: 'var(--ink)',
  } as const

  return (
    <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="row-split">
        <h2>Home Assistant</h2>
        <span style={{
          padding: '5px 11px', borderRadius: 999, fontSize: 12, fontWeight: 600,
          border: '1px solid var(--line)',
          color: status.connected ? 'var(--bat-bright)' : 'var(--ink-3)',
        }}>{status.connected ? 'підключено' : 'не підключено'}</span>
      </div>

      {!status.connected ? (
        <>
          <p className="hint">
            Щоб система могла вимикати прилади під час відключень, під'єднайте Home Assistant.
            Токен створюється в ньому: ваше ім'я внизу ліворуч → <b>Безпека</b> →
            <b> Long-lived access tokens</b> → <i>Create token</i>.
          </p>
          <label style={{ display: 'grid', gap: 5, fontSize: 13, color: 'var(--ink-3)' }}>
            Адреса
            <input value={url} onChange={(e) => setUrl(e.target.value)}
                   placeholder="http://localhost:8123" style={field} />
          </label>
          <label style={{ display: 'grid', gap: 5, fontSize: 13, color: 'var(--ink-3)' }}>
            Токен
            <input value={token} onChange={(e) => setToken(e.target.value)} type="password"
                   placeholder="вставте довгий токен із Home Assistant" style={field} />
          </label>
          {error && <p className="hint" style={{ color: 'var(--crit)' }}>{error}</p>}
          <button className="btn-green" style={{ alignSelf: 'flex-start' }}
                  onClick={connect} disabled={busy || !url || !token}>
            {busy ? 'Перевіряю…' : 'Підключити'}
          </button>
        </>
      ) : (
        <>
          {error && <p className="hint" style={{ color: 'var(--crit)' }}>{error}</p>}

          {!entities.length ? (
            <p className="hint">
              Керованих приладів не знайдено. Службові перемикачі самих пристроїв
              (LED, автооновлення) система свідомо не показує.
            </p>
          ) : (
            <>
              <p className="hint">
                Перемикач вмикає прилад просто зараз. Правило нижче каже, що робити
                з ним під час відключення.
              </p>
              {entities.map((e) => (
                <div key={e.entity_id} style={{
                  padding: '12px 14px', borderRadius: 14, background: 'var(--row)',
                  display: 'flex', flexDirection: 'column', gap: 9,
                }}>
                  <div className="row-split" style={{ alignItems: 'center' }}>
                    <div style={{ minWidth: 0 }}>
                      <b style={{ fontSize: 14 }}>{e.name}</b>
                      <span className="mono" style={{ color: 'var(--ink-4)', fontSize: 11, marginLeft: 8 }}>
                        {e.entity_id}
                      </span>
                      {e.detail && (
                        <div className="hint" style={{ marginTop: 2 }}>
                          {e.detail.mode} · задана {e.detail.target_c} °C
                          {e.detail.room_c !== null && <> · у кімнаті {e.detail.room_c} °C</>}
                        </div>
                      )}
                      {e.error && <div className="hint" style={{ color: 'var(--crit)' }}>{e.error}</div>}
                    </div>
                    <button onClick={() => toggle(e.entity_id, e.state !== 'on')} disabled={busy}
                            aria-pressed={e.state === 'on'}
                            style={{
                              width: 52, height: 30, borderRadius: 999, border: 0, cursor: 'pointer',
                              padding: 3, flex: 'none', display: 'flex',
                              justifyContent: e.state === 'on' ? 'flex-end' : 'flex-start',
                              background: e.state === 'on' ? 'var(--bat)' : 'rgba(255,255,255,0.12)',
                            }} title={e.state === 'on' ? 'вимкнути' : 'увімкнути'}>
                      <span style={{ width: 24, height: 24, borderRadius: '50%', background: '#fff' }} />
                    </button>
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

          <div style={{
            padding: '12px 14px', borderRadius: 14, background: 'var(--row)',
            display: 'flex', flexDirection: 'column', gap: 10,
          }}>
            <div className="row-split">
              <b style={{ fontSize: 14 }}>Кондиціонери Gree / Cooper&amp;Hunter</b>
              <button onClick={async () => { setBusy(true); try { setFound(await greeDiscover()) } finally { setBusy(false) } }}
                      disabled={busy}
                      style={{
                        border: '1px solid var(--line)', background: 'transparent', color: 'var(--ink)',
                        borderRadius: 10, padding: '7px 12px', fontSize: 13, cursor: 'pointer',
                      }}>
                {busy ? 'Шукаю…' : 'Знайти в мережі'}
              </button>
            </div>
            <p className="hint">
              Кондиціонери додаються лише вручну: у щільній забудові сканування знаходить
              і сусідські, а вимкнути чужий під час відключення неприпустимо. Звіряйте MAC.
            </p>
            {found?.map((f) => (
              <div key={f.mac} className="row-split" style={{ fontSize: 13 }}>
                <span className="mono" style={{ color: 'var(--ink-2)' }}>
                  {f.ip} · {f.mac}
                </span>
                {f.added ? (
                  <button onClick={async () => { await greeRemove(f.mac); setFound(await greeDiscover()); refresh() }}
                          style={{
                            border: '1px solid var(--line)', background: 'transparent', color: 'var(--ink-3)',
                            borderRadius: 9, padding: '5px 10px', fontSize: 12, cursor: 'pointer',
                          }}>
                    Прибрати
                  </button>
                ) : (
                  <button className="btn-green" style={{ padding: '5px 12px', fontSize: 12 }}
                          onClick={async () => {
                            await greeAdd(f.ip, f.mac, 'Кондиціонер')
                            setFound(await greeDiscover()); refresh()
                          }}>
                    Додати
                  </button>
                )}
              </div>
            ))}
            {found?.length === 0 && <p className="hint">У мережі нічого не знайдено.</p>}
          </div>

          {shedding && (
            <div className="tile">
              <div className="k">План скидання просто зараз</div>
              <div className="v" style={{ fontSize: 15 }}>
                {shedding.outage
                  ? shedding.actions.filter((a) => a.turn_off).length
                    ? `вимкнути ${shedding.actions.filter((a) => a.turn_off).length} прилад(ів) · звільнить ~${shedding.saved_w} Вт`
                    : 'нічого вимикати не треба'
                  : 'світло є — скидання не потрібне'}
              </div>
              <div className="hint" style={{ marginTop: 6 }}>
                Режим «{shedding.mode}»: система лише рахує план і поки нічого не вимикає сама.
              </div>
            </div>
          )}

          <button onClick={async () => { await putHaConfig('', ''); refresh() }}
                  style={{
                    alignSelf: 'flex-start', border: '1px solid var(--line)', background: 'transparent',
                    color: 'var(--ink-3)', borderRadius: 10, padding: '7px 12px', fontSize: 13, cursor: 'pointer',
                  }}>
            Відключити Home Assistant
          </button>
        </>
      )}
    </section>
  )
}
