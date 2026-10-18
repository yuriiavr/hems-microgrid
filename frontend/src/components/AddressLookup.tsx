import { useEffect, useRef, useState } from 'react'
import { findGroup, getHouses, getStreets, type House, type Street } from '../api'

type Lookup = { group: string | null; matches: string[]; error: string | null }

/** Черга за адресою: вулиця → будинок → черга.
    Користувач зазвичай не знає свого номера черги, зате знає, де живе. */
export function AddressLookup({ providerId, current, onPick }: {
  providerId: string
  current: string
  onPick: (group: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [streets, setStreets] = useState<Street[]>([])
  const [street, setStreet] = useState<Street | null>(null)
  const [query, setQuery] = useState('')
  const [houses, setHouses] = useState<House[]>([])
  const [houseQuery, setHouseQuery] = useState('')
  const [house, setHouse] = useState<House | null>(null)
  const [focus, setFocus] = useState<'street' | 'house' | null>(null)
  const [result, setResult] = useState<Lookup | null>(null)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => () => window.clearTimeout(timer.current), [])

  // Пошук із затримкою: без неї запит летить на кожну літеру.
  const search = (q: string) => {
    window.clearTimeout(timer.current)
    if (q.trim().length < 2) { setStreets([]); return }
    timer.current = window.setTimeout(() => {
      getStreets(providerId, q.trim()).then(setStreets).catch(() => setStreets([]))
    }, 300)
  }

  const pickHouse = async (h: House) => {
    if (!street) return
    setHouse(h); setHouseQuery(h.value); setFocus(null)
    try { setResult(await findGroup(providerId, street.id, h.id)) }
    catch { setResult({ group: null, matches: [], error: 'не вдалось звʼязатись із постачальником' }) }
  }

  const houseList = houses.filter((h) => h.value.toLowerCase().startsWith(houseQuery.trim().toLowerCase()))
  const fieldBorder = (active: boolean, done: boolean) =>
    active ? 'var(--bat)' : done ? 'rgba(25,158,112,0.35)' : 'rgba(255,255,255,0.08)'

  return (
    <div style={{
      borderRadius: 14, background: 'var(--row)', position: 'relative', zIndex: 5,
      border: `1px solid ${open ? 'rgba(25,158,112,0.35)' : 'transparent'}`,
    }}>
      <button type="button" onClick={() => setOpen((o) => !o)} style={{
        width: '100%', display: 'flex', alignItems: 'center', gap: 10, padding: '14px 16px',
        border: 0, background: 'transparent', color: 'var(--ink)', cursor: 'pointer', fontSize: 14, textAlign: 'left',
      }}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--bat-bright)" strokeWidth="2.2" strokeLinecap="round">
          <circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" />
        </svg>
        <span style={{ flex: 1 }}>Знайти чергу за адресою</span>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--ink-3)" strokeWidth="2.5" strokeLinecap="round"
             style={{ transform: open ? 'rotate(180deg)' : 'none', transition: 'transform .15s' }}>
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>

      {open && (
        <div style={{ padding: '0 16px 16px', display: 'flex', flexDirection: 'column', gap: 14 }}>
          <Field label="Вулиця" value={query} placeholder="почніть вводити назву"
                 picked={!!street} border={fieldBorder(focus === 'street', !!street)}
                 onFocus={() => setFocus('street')}
                 onChange={(v) => { setQuery(v); setStreet(null); setHouses([]); setHouse(null); setHouseQuery(''); setResult(null); search(v) }}
                 list={focus === 'street' && !street ? streets.map((s) => ({ key: s.id, label: s.value, pick: async () => {
                   setStreet(s); setQuery(s.value); setStreets([]); setFocus('house')
                   try { setHouses(await getHouses(providerId, s.id)) } catch { setHouses([]) }
                 } })) : []} />

          <Field label="Будинок" value={houseQuery} placeholder={street ? 'номер' : 'спершу оберіть вулицю'}
                 picked={!!house} disabled={!street} border={fieldBorder(focus === 'house', !!house)}
                 onFocus={() => setFocus('house')}
                 onChange={(v) => { setHouseQuery(v); setHouse(null); setResult(null) }}
                 list={focus === 'house' && street && !house ? houseList.slice(0, 40).map((h) => ({ key: h.id, label: h.value, pick: () => pickHouse(h) })) : []} />

          {result && (result.error || !result.matches.length ? (
            <p className="hint">{result.error ?? 'Для цієї адреси черга не визначена.'}</p>
          ) : (
            <div style={{
              display: 'flex', alignItems: 'center', gap: 14, padding: '12px 14px', borderRadius: 14,
              background: 'radial-gradient(120% 120% at 0% 0%,rgba(25,158,112,0.2),transparent 70%),#121211',
              border: '1px solid rgba(25,158,112,0.3)',
            }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 12, color: 'var(--ink-3)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {street?.value}, {house?.value}
                </div>
                <div style={{ fontSize: 15, marginTop: 2 }}>
                  Черга <b className="mono" style={{ fontSize: 22, color: 'var(--bat-bright)', marginLeft: 4 }}>{result.matches[0]}</b>
                </div>
              </div>
              <button className="btn-green" onClick={() => onPick(result.matches[0])}>
                {current === result.matches[0] ? 'Збережено' : 'Зберегти'}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function Field({ label, value, placeholder, picked, disabled, border, list, onChange, onFocus }: {
  label: string; value: string; placeholder: string; picked: boolean; disabled?: boolean
  border: string; list: { key: number; label: string; pick: () => void }[]
  onChange: (v: string) => void; onFocus: () => void
}) {
  return (
    <div style={{ position: 'relative' }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 10, height: 46, padding: '0 14px',
        borderRadius: 12, background: 'var(--well)', border: `1px solid ${border}`, opacity: disabled ? 0.45 : 1,
      }}>
        <span style={{ width: 62, flex: 'none', fontSize: 12, color: 'var(--ink-3)' }}>{label}</span>
        <input value={value} placeholder={placeholder} disabled={disabled}
               onChange={(e) => onChange(e.target.value)} onFocus={onFocus}
               style={{ flex: 1, minWidth: 0, background: 'transparent', border: 0, outline: 'none', color: 'var(--ink)', fontSize: 14 }} />
        {picked && (
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--bat-bright)" strokeWidth="2.6" strokeLinecap="round">
            <path d="M5 12.5 10 17 19 7" />
          </svg>
        )}
      </div>
      {list.length > 0 && (
        <div className="pop" style={{ left: 0, right: 0, top: 'calc(100% + 6px)' }}>
          {list.map((o) => (
            <button key={o.key} onMouseDown={(e) => { e.preventDefault(); o.pick() }}>{o.label}</button>
          ))}
        </div>
      )}
    </div>
  )
}
