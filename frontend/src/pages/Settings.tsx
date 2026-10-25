import { useEffect, useState } from 'react'
import { getGroups, getProviders, getSettings, putSettings, type Catalog, type Groups, type Settings as S } from '../api'
import { Dropdown } from '../components/Dropdown'
import { AddressLookup } from '../components/AddressLookup'
import { ScheduleEditor } from '../components/ScheduleEditor'
import { ControlPanel } from '../components/ControlPanel'
import { HomeAssistant } from '../components/HomeAssistant'

const MODES: { id: S['mode']; title: string; note: string }[] = [
  { id: 'reserve_only', title: 'Тільки резерв', note: 'Інвертор потрібен лише на час відключень. Батарея тримається зарядженою.' },
  { id: 'optimize', title: 'Оптимізація', note: 'Планувальник заряджає й розряджає АКБ заради тарифу, не нижче резерву.' },
]
const TARIFFS: [S['tariff_kind'], string][] = [
  ['flat', 'Однозонний'], ['two_zone', 'Двозонний'], ['three_zone', 'Тризонний'], ['dynamic', 'Динамічний'],
]
const REFRESH = [15, 30, 60, 120]
const POLL = [2, 5, 10, 30]

export function Settings({ cutoff, recommended, onSaved }: {
  cutoff: number; recommended: number | null; onSaved: (s: S) => void
}) {
  const [form, setForm] = useState<S | null>(null)
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [groups, setGroups] = useState<Groups>({ groups: [], live: false, error: null })
  const [saved, setSaved] = useState(false)
  const providerId = form?.outage_provider ?? ''

  useEffect(() => { getSettings().then(setForm); getProviders().then(setCatalog) }, [])
  useEffect(() => {
    if (!providerId) { setGroups({ groups: [], live: false, error: null }); return }
    getGroups(providerId).then(setGroups).catch(() => setGroups({ groups: [], live: false, error: 'немає звʼязку' }))
  }, [providerId])

  if (!form) return <div className="card">Завантаження…</div>
  const set = <K extends keyof S>(k: K, v: S[K]) => { setForm({ ...form, [k]: v }); setSaved(false) }

  const providers = catalog?.regions.flatMap((r) => r.providers.map((p) => ({ id: p.id, label: `${p.name} · ${p.region}` }))) ?? []
  const providerLabel = providers.find((p) => p.id === form.outage_provider)?.label ?? '— не обрано —'

  const save = async () => { const next = await putSettings(form); setForm(next); setSaved(true); onSaved(next) }

  return (
    <>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(380px,1fr))', gap: 16, alignItems: 'start' }}>
        <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <h2 style={{ marginBottom: 4 }}>Режим роботи</h2>
          {MODES.map((m) => (
            <button key={m.id} onClick={() => set('mode', m.id)} style={{
              display: 'flex', gap: 14, alignItems: 'flex-start', textAlign: 'left', cursor: 'pointer',
              padding: 16, borderRadius: 16, color: 'var(--ink)',
              background: form.mode === m.id ? 'rgba(25,158,112,0.10)' : 'var(--row)',
              border: `1px solid ${form.mode === m.id ? 'var(--bat)' : 'rgba(255,255,255,0.08)'}`,
            }}>
              <span style={{
                width: 20, height: 20, borderRadius: '50%', flex: 'none', marginTop: 2,
                border: `2px solid ${form.mode === m.id ? 'var(--bat)' : 'rgba(255,255,255,0.08)'}`,
                display: 'grid', placeItems: 'center',
              }}>
                <span style={{ width: 10, height: 10, borderRadius: '50%', background: form.mode === m.id ? 'var(--bat)' : 'transparent' }} />
              </span>
              <span>
                <b style={{ fontSize: 15, fontWeight: 600 }}>{m.title}</b>
                <span className="hint" style={{ display: 'block', marginTop: 3 }}>{m.note}</span>
              </span>
            </button>
          ))}
        </section>

        <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="row-split" style={{ alignItems: 'baseline' }}>
            <h2>Резерв заряду</h2>
            <span className="mono" style={{ fontSize: 28, fontWeight: 600, color: 'var(--bat-bright)' }}>{form.reserve_soc_pct}%</span>
          </div>
          <input type="range" min={cutoff} max={100} value={form.reserve_soc_pct}
                 onChange={(e) => set('reserve_soc_pct', +e.target.value)} style={{ width: '100%', margin: 0 }} />
          <div className="row-split">
            <span className="mono" style={{ fontSize: 12, color: 'var(--ink-3)' }}>{cutoff} · 100</span>
            {recommended !== null && (
              <button onClick={() => set('reserve_soc_pct', recommended)} style={{
                border: '1px solid rgba(25,158,112,0.4)', background: 'rgba(25,158,112,0.1)',
                color: 'var(--bat-bright)', cursor: 'pointer', padding: '7px 12px',
                borderRadius: 10, fontSize: 12, fontWeight: 600,
              }}>Рекомендовано {recommended} %</button>
            )}
          </div>
          <p className="hint">
            Нижче цього рівня планувальник не розряджає АКБ, щоб лишався запас на відключення.
            Доступна для відключення частина — різниця між резервом і відсічкою {cutoff} %.
          </p>
        </section>

        <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <h2>Тариф</h2>
          <div className="seg" style={{ display: 'grid', gridTemplateColumns: 'repeat(4,minmax(0,1fr))' }}>
            {TARIFFS.map(([id, label]) => (
              <button key={id} aria-pressed={form.tariff_kind === id} onClick={() => set('tariff_kind', id)}
                      style={{ padding: '9px 6px', fontSize: 13 }}>{label}</button>
            ))}
          </div>
          <div className="setting-row">
            Ціна за кВт·год
            <div style={{
              display: 'flex', alignItems: 'center', gap: 8, padding: '0 12px', height: 36,
              borderRadius: 10, background: 'var(--well)', border: '1px solid rgba(255,255,255,0.08)',
            }}>
              <input inputMode="decimal" value={form.base_price_uah}
                     onChange={(e) => set('base_price_uah', Number(e.target.value) || 0)}
                     className="mono"
                     style={{ width: 52, background: 'transparent', border: 0, color: 'var(--ink)', textAlign: 'right', fontSize: 14, outline: 'none' }} />
              <span style={{ color: 'var(--ink-3)', fontSize: 13 }}>₴</span>
            </div>
          </div>
        </section>

        <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <h2 style={{ marginBottom: 6 }}>Графік відключень</h2>
          <Dropdown label="Постачальник" value={providerLabel} options={providers} width={210}
                    onPick={(id) => { set('outage_provider', id); set('outage_group', '') }} />
          <Dropdown label="Черга" value={form.outage_group || '— не обрано —'} disabled={!groups.groups.length}
                    options={groups.groups.map((g) => ({ id: g, label: g }))}
                    onPick={(g) => set('outage_group', g)} />
          <div className="setting-row">
            Оновлення, хв
            <div className="seg" style={{ background: 'var(--well)' }}>
              {REFRESH.map((n) => (
                <button key={n} aria-pressed={form.outage_refresh_minutes === n}
                        onClick={() => set('outage_refresh_minutes', n)}
                        className="mono" style={{ minWidth: 44, padding: '7px 10px', fontSize: 13 }}>{n}</button>
              ))}
            </div>
          </div>
          {groups.live && providerId && (
            <AddressLookup providerId={providerId} current={form.outage_group}
                           onPick={(g) => set('outage_group', g)} />
          )}
          {!groups.live && providerId && (
            <ScheduleEditor provider={providerId} group={form.outage_group} />
          )}
          <p className="hint">
            {groups.error ? `Постачальник не відповів: ${groups.error}`
              : groups.live ? `Розклад завантажується автоматично. Черг у постачальника: ${groups.groups.length}.`
              : providerId ? 'У цього оператора немає машинного джерела розкладу — вікна доведеться вводити вручну.'
              : 'Оберіть постачальника, щоб побачити список черг.'}
          </p>
        </section>

        <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <h2 style={{ marginBottom: 6 }}>Інвертор</h2>
          <div className="setting-row">
            Опитування, с
            <div className="seg" style={{ background: 'var(--well)' }}>
              {POLL.map((n) => (
                <button key={n} aria-pressed={form.poll_interval_s === n} onClick={() => set('poll_interval_s', n)}
                        className="mono" style={{ minWidth: 44, padding: '7px 10px', fontSize: 13 }}>{n}</button>
              ))}
            </div>
          </div>
          <p className="hint">
            Протокол інвертора вимагає щонайменше 0.85 с між командами, тож частіше за 2 с
            опитувати немає сенсу.
          </p>
        </section>
      </div>

      <ControlPanel />

      <HomeAssistant />

      <div style={{ display: 'flex', gap: 12 }}>
        <button onClick={save} className="btn-green" style={{
          padding: '13px 26px', borderRadius: 14, fontSize: 15,
          background: saved ? 'var(--bat-bright)' : 'var(--bat)',
        }}>{saved ? 'Збережено' : 'Зберегти'}</button>
      </div>
    </>
  )
}
