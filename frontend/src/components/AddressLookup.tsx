import { useEffect, useRef, useState } from 'react'
import { findGroup, getHouses, getStreets, type House, type Street } from '../api'

/** Пошук черги за адресою: вулиця → будинок → черга.
    Потрібен, бо користувач зазвичай не знає свого номера черги напамʼять. */
export function AddressLookup({ providerId, onPick }: {
  providerId: string
  onPick: (group: string) => void
}) {
  const [query, setQuery] = useState('')
  const [streets, setStreets] = useState<Street[]>([])
  const [street, setStreet] = useState<Street | null>(null)
  const [houses, setHouses] = useState<House[]>([])
  const [result, setResult] = useState<{ group: string | null; matches: string[]; error: string | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  // Пошук із затримкою: інакше запит летить на кожну літеру.
  useEffect(() => {
    if (street || query.trim().length < 2) { setStreets([]); return }
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      getStreets(providerId, query).then(setStreets).catch(() => setStreets([]))
    }, 300)
    return () => window.clearTimeout(timer.current)
  }, [query, street, providerId])

  const pickStreet = async (s: Street) => {
    setStreet(s); setStreets([]); setQuery(s.value); setResult(null); setBusy(true)
    try { setHouses(await getHouses(providerId, s.id)) } finally { setBusy(false) }
  }

  const pickHouse = async (houseId: number) => {
    if (!street || !houseId) return
    setBusy(true)
    try { setResult(await findGroup(providerId, street.id, houseId)) }
    catch { setResult({ group: null, matches: [], error: 'не вдалось звʼязатись із постачальником' }) }
    finally { setBusy(false) }
  }

  const reset = () => {
    setStreet(null); setQuery(''); setHouses([]); setResult(null); setStreets([])
  }

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <label style={{ display: 'grid', gap: 5, fontSize: 13, color: 'var(--text-secondary)', position: 'relative' }}>
        Вулиця
        <input value={query} placeholder="почніть вводити назву"
               onChange={(e) => { setQuery(e.target.value); setStreet(null); setHouses([]); setResult(null) }} />
        {streets.length > 0 && (
          <ul style={{
            position: 'absolute', top: '100%', left: 0, right: 0, zIndex: 5, margin: '4px 0 0',
            padding: 4, listStyle: 'none', maxHeight: 220, overflowY: 'auto',
            background: 'var(--surface-1)', border: '1px solid var(--border)', borderRadius: 9,
            boxShadow: '0 6px 18px rgba(0,0,0,.10)',
          }}>
            {streets.map((s) => (
              <li key={s.id}>
                <button type="button" onClick={() => pickStreet(s)}
                        style={{
                          display: 'block', width: '100%', textAlign: 'left', font: 'inherit',
                          padding: '7px 9px', border: 0, borderRadius: 6, cursor: 'pointer',
                          background: 'transparent', color: 'var(--text-primary)',
                        }}>
                  {s.value}
                </button>
              </li>
            ))}
          </ul>
        )}
      </label>

      {street && (
        <label style={{ display: 'grid', gap: 5, fontSize: 13, color: 'var(--text-secondary)' }}>
          Будинок
          <select defaultValue="" onChange={(e) => pickHouse(Number(e.target.value))} disabled={busy}>
            <option value="">{busy ? 'завантаження…' : `— оберіть із ${houses.length} —`}</option>
            {houses.map((h) => <option key={h.id} value={h.id}>{h.value}</option>)}
          </select>
        </label>
      )}

      {result && (
        result.error || !result.matches.length ? (
          <p className="hint">{result.error ?? 'Для цієї адреси черга не визначена.'}</p>
        ) : (
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <span className="badge ok"><i />Черга {result.group}</span>
            {result.matches.map((m) => (
              <button key={m} type="button" className="primary"
                      onClick={() => { onPick(m); reset() }}>
                Використати {m}
              </button>
            ))}
          </div>
        )
      )}
    </div>
  )
}
