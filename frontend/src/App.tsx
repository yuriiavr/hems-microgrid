import { useCallback, useEffect, useState } from 'react'
import './theme.css'
import {
  getHistory, getOutageHistory, getSchedule, getSettings, getState, liveSamples,
  type Autonomy, type HistoryPoint, type OutageHistory, type Sample, type Schedule, type Settings as S,
} from './api'
import { NAV } from './icons'
import { Ring } from './components/Ring'
import { Overview, type Segment } from './pages/Overview'
import { Outages } from './pages/Outages'
import { Plan } from './pages/Plan'
import { Solar } from './pages/Solar'
import { Stats } from './pages/Stats'
import { Health } from './pages/Health'
import { Settings } from './pages/Settings'
import { useIsPhone } from './useIsPhone'
import { OutageBanner } from './components/OutageBanner'

type Page = keyof typeof NAV
const PAGES = Object.keys(NAV) as Page[]

/** Сторінка з адреси: `#health` відкриває здоров'я обладнання.
 *
 * Потрібно не для краси. Перезавантаження інакше щоразу кидає власника на
 * огляд, а на діагностику чи налаштування можна дати посилання.
 */
const pageFromHash = (): Page => {
  const key = location.hash.replace('#', '') as Page
  return PAGES.includes(key) ? key : 'overview'
}

export default function App() {
  const phone = useIsPhone()
  const [page, setPage] = useState<Page>(pageFromHash)
  const [segment, setSegment] = useState<Segment>('flow')
  const [sample, setSample] = useState<Sample | null>(null)
  const [autonomy, setAutonomy] = useState<Autonomy | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [history, setHistory] = useState<HistoryPoint[]>([])
  const [hours, setHours] = useState(12)
  const [schedule, setSchedule] = useState<Schedule | null>(null)
  const [outages, setOutages] = useState<OutageHistory | null>(null)
  const [settings, setSettings] = useState<S | null>(null)

  useEffect(() => {
    const onHash = () => setPage(pageFromHash())
    addEventListener('hashchange', onHash)
    return () => removeEventListener('hashchange', onHash)
  }, [])

  const go = useCallback((key: Page) => {
    location.hash = key
    setPage(key)
  }, [])

  // Телеметрія приходить живим каналом, решта — опитуванням: вона змінюється рідко.
  useEffect(() => {
    const poll = () => getState().then((s) => { setSample(s.sample); setAutonomy(s.autonomy); setError(s.error) })
    poll()
    getSettings().then(setSettings)
    const id = setInterval(poll, 30_000)
    const stop = liveSamples((s) => { setSample(s); setError(null) })
    return () => { clearInterval(id); stop() }
  }, [])

  useEffect(() => {
    const load = () => getHistory(hours).then(setHistory).catch(() => {})
    load()
    const id = setInterval(load, 60_000)
    return () => clearInterval(id)
  }, [hours])

  useEffect(() => {
    const load = () => {
      getSchedule().then(setSchedule).catch(() => {})
      getOutageHistory().then(setOutages).catch(() => {})
    }
    load()
    const id = setInterval(load, 120_000)
    return () => clearInterval(id)
  }, [])

  const applyReserve = useCallback(async (pct: number) => {
    if (!settings) return
    const next = { ...settings, reserve_soc_pct: pct }
    setSettings(next)
    const { putSettings } = await import('./api')
    setSettings(await putSettings(next))
  }, [settings])

  const reserve = settings?.reserve_soc_pct ?? 30
  const cutoff = outages?.cutoff_pct ?? 20
  const bat = sample?.battery_w ?? 0

  const pages = (
    <>
      <OutageBanner />
      {error && (
        <div className="card" style={{ borderColor: 'rgba(208,59,59,0.4)', color: 'var(--ink-2)' }}>
          Інвертор не відповідає: {error}
        </div>
      )}
      {page === 'overview' && sample && (
        <Overview sample={sample} autonomy={autonomy} history={history} hours={hours} onHours={setHours}
                  reserve={reserve} cutoff={cutoff} segment={phone ? segment : undefined} />
      )}
      {page === 'outages' && <Outages schedule={schedule} group={settings?.outage_group ?? ''} />}
      {page === 'plan' && <Plan />}
      {page === 'solar' && <Solar />}
      {page === 'stats' && <Stats data={outages} reserve={reserve} onApply={applyReserve} />}
      {page === 'health' && sample && <Health sample={sample} />}
      {page === 'settings' && (
        <Settings cutoff={cutoff} recommended={outages?.recommendation.reserve_pct ?? null} onSaved={setSettings} />
      )}
      {/* Чекати зчитування мусять лише ті сторінки, яким телеметрія потрібна:
          решта мають власні порожні стани й показують те, що в них уже є. */}
      {!sample && (page === 'overview' || page === 'health') && (
        <div className="card">Чекаю перше зчитування з інвертора…</div>
      )}
    </>
  )

  if (phone) {
    return (
      <div className="phone">
        <header className="phone-top">
          <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
            <div style={{
              width: 28, height: 28, borderRadius: 9, background: 'var(--bat)',
              display: 'grid', placeItems: 'center', boxShadow: '0 0 18px -4px rgba(25,158,112,0.8)',
            }}>
              <svg width="14" height="14" viewBox="0 0 24 24"><path d="M13 2 4 14h7l-1 8 9-12h-7z" fill="#000" /></svg>
            </div>
            <span style={{ fontSize: 17, fontWeight: 700, letterSpacing: '0.02em' }}>HEMS</span>
          </div>
          {sample && (
            <div className="soc-pill">
              <span style={{
                position: 'relative', width: 20, height: 20, borderRadius: '50%',
                background: `conic-gradient(var(--bat-bright) ${(sample.soc ?? 0) * 3.6}deg, rgba(255,255,255,0.12) 0)`,
              }}>
                <span style={{ position: 'absolute', inset: 3, borderRadius: '50%', background: '#0b1712' }} />
              </span>
              <span className="mono" style={{ fontSize: 15, fontWeight: 600 }}>{sample.soc ?? '—'}%</span>
              <span style={{ fontSize: 12, color: 'var(--bat-bright)', fontWeight: 600 }}>
                {bat > 0 ? '↓' : '↑'}{Math.round(Math.abs(bat))}
              </span>
            </div>
          )}
        </header>

        <div className="phone-body">
          {page === 'overview' && (
            <div className="phone-segs">
              {([['flow', 'Потоки'], ['charge', 'Заряд'], ['power', 'Потужність']] as const).map(([id, label]) => (
                <button key={id} onClick={() => setSegment(id)} aria-pressed={segment === id}>{label}</button>
              ))}
            </div>
          )}
          {pages}
        </div>

        <nav className="phone-tabs">
          {PAGES.map((key) => (
            <button key={key} onClick={() => go(key)} aria-pressed={page === key}>
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d={NAV[key].d} />
              </svg>
              <span>{key === 'settings' ? 'Опції' : NAV[key].label}</span>
            </button>
          ))}
        </nav>
      </div>
    )
  }

  return (
    <div className="shell">
      <aside className="rail">
        <div style={{ display: 'flex', alignItems: 'center', gap: 11, padding: '0 10px' }}>
          <div style={{
            width: 30, height: 30, borderRadius: 9, background: 'var(--bat)',
            display: 'grid', placeItems: 'center', boxShadow: '0 0 24px -4px rgba(25,158,112,0.7)',
          }}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
              <path d="M13 2 4 14h7l-1 8 9-12h-7z" fill="#0d0d0d" />
            </svg>
          </div>
          <div style={{ fontWeight: 700, fontSize: 17, letterSpacing: '0.02em' }}>HEMS</div>
        </div>

        <nav style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {PAGES.map((key) => (
            <button key={key} onClick={() => go(key)} style={{
              display: 'flex', alignItems: 'center', gap: 12, padding: '11px 12px', borderRadius: 12,
              border: 0, cursor: 'pointer', fontSize: 14, fontWeight: 500, textAlign: 'left',
              background: page === key ? 'rgba(255,255,255,0.07)' : 'transparent',
              color: page === key ? 'var(--ink)' : 'var(--ink-3)',
            }}>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <path d={NAV[key].d} />
              </svg>
              <span>{NAV[key].label}</span>
            </button>
          ))}
        </nav>

        {sample && (
          <div className="ring-widget" style={{
            marginTop: 'auto', padding: '18px 14px 14px', borderRadius: 20,
            background: 'radial-gradient(70% 55% at 50% 38%,rgba(25,158,112,0.22),transparent 72%),#121211',
            border: '1px solid rgba(25,158,112,0.2)',
            display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 14,
          }}>
            <div style={{ position: 'relative', width: 136, height: 136 }}>
              <div style={{
                position: 'absolute', inset: '17%', borderRadius: '50%',
                background: 'radial-gradient(circle at 50% 35%,#1f2421,#111211 70%)',
                boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.06),0 0 30px -6px rgba(25,158,112,0.5)',
              }} />
              <Ring soc={sample.soc ?? 0} reserve={reserve} cutoff={cutoff} />
              <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' }}>
                <div style={{ fontSize: 32, fontWeight: 600, letterSpacing: '-0.04em', lineHeight: 1 }}>
                  {sample.soc ?? '—'}<span style={{ fontSize: 14, color: 'var(--ink-3)', fontWeight: 500 }}>%</span>
                </div>
                <div style={{ fontSize: 10, color: 'var(--ink-3)', marginTop: 4, letterSpacing: '0.06em', textTransform: 'uppercase' }}>заряд</div>
              </div>
            </div>
            <div style={{ display: 'flex', gap: 6, width: '100%' }}>
              <Mini color="var(--bat)" label="АКБ" value={`${bat > 0 ? '−' : '+'}${Math.round(Math.abs(bat))}`}
                    valueColor="var(--bat-bright)" />
              <Mini color="var(--load)" label="Дім" value={String(Math.round(sample.load_w ?? 0))} />
            </div>
          </div>
        )}
      </aside>

      <main className="main">
        {pages}
      </main>
    </div>
  )
}

function Mini({ color, label, value, valueColor }: {
  color: string; label: string; value: string; valueColor?: string
}) {
  return (
    <div style={{
      flex: 1, minWidth: 0, padding: '9px 10px', borderRadius: 12,
      background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.06)',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 10, color: 'var(--ink-3)' }}>
        <span style={{ width: 6, height: 6, borderRadius: '50%', background: color, boxShadow: `0 0 6px ${color}` }} />{label}
      </div>
      <div className="mono" style={{ fontSize: 13, fontWeight: 600, marginTop: 3, whiteSpace: 'nowrap', color: valueColor }}>
        {value}<span style={{ fontSize: 10, color: 'var(--ink-3)', marginLeft: 2 }}>Вт</span>
      </div>
    </div>
  )
}
