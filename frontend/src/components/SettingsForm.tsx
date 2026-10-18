import { useEffect, useState } from 'react'
import { getGroups, getProviders, getSettings, putSettings,
         type Catalog, type Groups, type Settings } from '../api'
import { ScheduleEditor } from './ScheduleEditor'
import { AddressLookup } from './AddressLookup'

const TARIFFS: Record<Settings['tariff_kind'], string> = {
  flat: 'Однозонний',
  two_zone: 'Двозонний (ніч/день)',
  three_zone: 'Тризонний',
  dynamic: 'Динамічний',
}

const MODES: { id: Settings['mode']; title: string; note: string }[] = [
  { id: 'reserve_only', title: 'Тільки резерв',
    note: 'Інвертор потрібен лише на час відключень. Батарея тримається зарядженою, система нею не торгує.' },
  { id: 'optimize', title: 'Оптимізація',
    note: 'Планувальник заряджає й розряджає АКБ заради економії на тарифі, не опускаючись нижче резерву.' },
]

export function SettingsForm() {
  const [form, setForm] = useState<Settings | null>(null)
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [groups, setGroups] = useState<Groups>({ groups: [], live: false, error: null })
  const [saved, setSaved] = useState(false)
  const providerId = form?.outage_provider ?? ''

  useEffect(() => { getSettings().then(setForm); getProviders().then(setCatalog) }, [])

  // Черги тягнемо від постачальника: зашитий список застаріває (у Києві їх 60).
  useEffect(() => {
    if (!providerId) { setGroups({ groups: [], live: false, error: null }); return }
    getGroups(providerId).then(setGroups)
  }, [providerId])

  if (!form) return <div className="card">Завантаження…</div>

  const provider = catalog?.regions.flatMap((r) => r.providers).find((p) => p.id === form.outage_provider)

  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => {
    setForm({ ...form, [k]: v })
    setSaved(false)
  }

  return (
    <div className="card">
      <h2>Налаштування</h2>
      <form className="settings" onSubmit={async (e) => {
        e.preventDefault()
        setForm(await putSettings(form))
        setSaved(true)
      }}>
        <fieldset style={{ border: 0, padding: 0, margin: 0, display: 'grid', gap: 8 }}>
          <legend style={{ fontSize: 13, color: 'var(--text-secondary)', padding: 0 }}>Режим роботи</legend>
          {MODES.map((m) => (
            <label key={m.id} style={{
              display: 'flex', gap: 10, alignItems: 'flex-start', padding: '10px 12px',
              border: `1px solid ${form.mode === m.id ? 'var(--series-1)' : 'var(--border)'}`,
              borderRadius: 9, cursor: 'pointer',
            }}>
              <input type="radio" name="mode" checked={form.mode === m.id}
                     onChange={() => set('mode', m.id)} style={{ marginTop: 3 }} />
              <span>
                <b style={{ color: 'var(--text-primary)' }}>{m.title}</b>
                <span className="hint" style={{ display: 'block' }}>{m.note}</span>
              </span>
            </label>
          ))}
        </fieldset>

        <label>
          Тариф
          <select value={form.tariff_kind}
                  onChange={(e) => set('tariff_kind', e.target.value as Settings['tariff_kind'])}>
            {Object.entries(TARIFFS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>

        <div className="row">
          <label>
            Базова ціна, грн/кВт·год
            <input type="number" step="0.01" min="0.01" value={form.base_price_uah}
                   onChange={(e) => set('base_price_uah', Number(e.target.value))} />
          </label>
          <label>
            Резерв заряду, %
            <input type="number" min="0" max="100" value={form.reserve_soc_pct}
                   onChange={(e) => set('reserve_soc_pct', Number(e.target.value))} />
          </label>
        </div>
        <p className="hint">
          Резерв — рівень заряду, нижче якого планувальник не розряджає АКБ, щоб залишався
          запас на відключення.
        </p>

        <label>
          Опитування інвертора, с
          <input type="number" min="2" max="300" value={form.poll_interval_s}
                 onChange={(e) => set('poll_interval_s', Number(e.target.value))} />
        </label>

        <h2 style={{ marginTop: 10 }}>Графік відключень</h2>
        <div className="row">
          <label>
            Постачальник
            <select value={form.outage_provider}
                    onChange={(e) => set('outage_provider', e.target.value)}>
              <option value="">— не обрано —</option>
              {catalog?.regions.map((r) => (
                <optgroup key={r.region} label={r.region}>
                  {r.providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </optgroup>
              ))}
            </select>
          </label>
          <label>
            Черга
            <select value={form.outage_group} onChange={(e) => set('outage_group', e.target.value)}
                    disabled={!groups.groups.length}>
              <option value="">— не обрано —</option>
              {groups.groups.map((g) => <option key={g} value={g}>{g}</option>)}
            </select>
          </label>
        </div>
        {groups.live && providerId && (
          <div style={{
            border: '1px solid var(--border)', borderRadius: 9, padding: 12,
            display: 'grid', gap: 10,
          }}>
            <b style={{ fontSize: 13 }}>Не знаєте свою чергу? Знайдіть за адресою</b>
            <AddressLookup providerId={providerId} onPick={(g) => set('outage_group', g)} />
          </div>
        )}

        <label>
          Оновлювати графік кожні, хв
          <input type="number" min="5" max="360" value={form.outage_refresh_minutes}
                 onChange={(e) => set('outage_refresh_minutes', Number(e.target.value))} />
        </label>
        <p className="hint">
          {groups.error
            ? `Не вдалось отримати черги від постачальника: ${groups.error}`
            : groups.live
              ? `Розклад завантажується автоматично. Черг у постачальника: ${groups.groups.length}.`
              : providerId
                ? 'У цього постачальника немає машинного джерела розкладу — список черг орієнтовний, а вікна вводяться вручну нижче.'
                : 'Оберіть постачальника, щоб побачити список черг.'}
          {provider?.url && <> Свою чергу можна знайти за адресою на <a href={provider.url} target="_blank" rel="noreferrer">сайті постачальника</a>.</>}
        </p>

        <button className="primary" type="submit">{saved ? 'Збережено' : 'Зберегти'}</button>
      </form>

      {!groups.live && (
        <>
          <h2 style={{ marginTop: 22 }}>Вікна відключень вручну</h2>
          <ScheduleEditor provider={form.outage_provider} group={form.outage_group} />
        </>
      )}
    </div>
  )
}
