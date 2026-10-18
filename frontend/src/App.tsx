import { useEffect, useState } from 'react'
import './theme.css'
import { getHistory, getState, getSettings, liveSamples,
         type Autonomy, type HistoryPoint, type Sample } from './api'
import { Kpis, LinkBadge } from './components/Tiles'
import { CellsChart, PowerChart, SocChart } from './components/Charts'
import { SettingsForm } from './components/SettingsForm'
import { MeasuredOutages, NextOutage } from './components/Outages'

const RANGES = [3, 12, 24, 72]

export default function App() {
  const [tab, setTab] = useState<'dash' | 'settings'>('dash')
  const [sample, setSample] = useState<Sample | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [history, setHistory] = useState<HistoryPoint[]>([])
  const [hours, setHours] = useState(12)
  const [reserve, setReserve] = useState(30)
  const [autonomy, setAutonomy] = useState<Autonomy | null>(null)

  useEffect(() => {
    const poll = () => getState().then((s) => {
      setSample(s.sample); setError(s.error); setAutonomy(s.autonomy)
    })
    poll()
    // Запас ходу рахує бекенд — оновлюємо його окремо від живого потоку телеметрії.
    const id = setInterval(poll, 30_000)
    getSettings().then((s) => setReserve(s.reserve_soc_pct))
    const stop = liveSamples((s) => { setSample(s); setError(null) })
    return () => { clearInterval(id); stop() }
  }, [])

  useEffect(() => {
    const load = () => getHistory(hours).then(setHistory)
    load()
    const id = setInterval(load, 60_000)
    return () => clearInterval(id)
  }, [hours])

  return (
    <div className="wrap">
      <header className="top">
        <h1>HEMS — мікромережа домогосподарства</h1>
        <LinkBadge sample={sample} error={error} />
        <nav>
          <button aria-current={tab === 'dash'} onClick={() => setTab('dash')}>Дашборд</button>
          <button aria-current={tab === 'settings'} onClick={() => setTab('settings')}>Налаштування</button>
        </nav>
      </header>

      {tab === 'settings' ? <SettingsForm /> : (
        <>
          {sample && <Kpis sample={sample} reserve={reserve} autonomy={autonomy} />}

          <div className="legend" style={{ marginTop: 16, marginBottom: 0 }}>
            {RANGES.map((h) => (
              <button key={h} onClick={() => setHours(h)} aria-current={hours === h}
                      style={{
                        font: 'inherit', fontSize: 12, padding: '4px 11px', borderRadius: 7,
                        cursor: 'pointer', background: hours === h ? 'var(--surface-1)' : 'transparent',
                        border: `1px solid ${hours === h ? 'var(--border)' : 'transparent'}`,
                        color: hours === h ? 'var(--text-primary)' : 'var(--text-secondary)',
                      }}>
                {h} год
              </button>
            ))}
          </div>

          <div className="grid2">
            <PowerChart data={history} live={sample} />
            <SocChart data={history} reserve={reserve} />
          </div>
          <div className="grid2">
            <NextOutage />
            <MeasuredOutages />
          </div>
          <div style={{ marginTop: 12 }}>
            <CellsChart cells={sample?.cells ?? []} />
          </div>
        </>
      )}
    </div>
  )
}
