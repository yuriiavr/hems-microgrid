import { Ring } from '../components/Ring'
import { PowerFlow } from '../components/PowerFlow'
import { TimeChart } from '../components/Chart'
import type { Autonomy, HistoryPoint, Sample } from '../api'
import { num } from '../format'

const RANGES = [3, 12, 24, 72]

export type Segment = 'flow' | 'charge' | 'power'

export function Overview({ sample, autonomy, history, hours, onHours, reserve, cutoff, segment }: {
  sample: Sample; autonomy: Autonomy | null; history: HistoryPoint[]
  hours: number; onHours: (h: number) => void; reserve: number; cutoff: number
  /** Телефон показує одну секцію за раз; на десктопі — усі. */
  segment?: Segment
}) {
  const bat = sample.battery_w ?? 0
  const charging = bat < 0
  const show = (s: Segment) => !segment || segment === s

  return (
    <>
      <div className="cols">
        {show('flow') && (
        <section className="card" style={{
          flex: '2 1 600px', minWidth: 0,
          backgroundImage: 'radial-gradient(rgba(255,255,255,0.05) 1px,transparent 1px)',
          backgroundSize: '22px 22px',
        }}>
          {!segment && <h2>Потоки потужності</h2>}
          <PowerFlow sample={sample} phone={!!segment} />
        </section>
        )}

        {show('charge') && (
        <section className="card accent" style={{ flex: '1 1 340px', minWidth: 0, display: 'flex', flexDirection: 'column' }}>
          <div className="row-split">
            <h2>Заряд</h2>
            <span className="pill mono">
              {charging ? '↑' : '↓'} {Math.round(Math.abs(bat))} Вт
            </span>
          </div>
          <div style={{ flex: 1, display: 'grid', placeItems: 'center', minHeight: 300, margin: '12px 0 16px', containerType: 'size' }}>
            <div style={{ position: 'relative', width: 'min(100cqw,100cqh,460px)', aspectRatio: 1 }}>
              <div style={{
                position: 'absolute', inset: '16%', borderRadius: '50%',
                background: 'radial-gradient(circle at 50% 35%,#1f2421,#121312 70%)',
                boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.06),0 0 60px -10px rgba(25,158,112,0.45)',
              }} />
              <Ring soc={sample.soc ?? 0} reserve={reserve} cutoff={cutoff} />
              <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' }}>
                <div style={{ fontSize: 'min(84px,max(56px,18cqh))', fontWeight: 600, letterSpacing: '-0.04em', lineHeight: 1 }}>
                  {sample.soc ?? '—'}<span style={{ fontSize: '0.38em', color: 'var(--ink-3)', fontWeight: 500 }}>%</span>
                </div>
                <div className="mono" style={{ marginTop: 8, fontSize: 13, color: 'var(--ink-3)' }}>
                  {autonomy ? `${autonomy.available_kwh} кВт·год` : ''}
                </div>
              </div>
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: 10 }}>
            <div className="tile">
              <div className="k">{autonomy?.hypothetical ? 'Вистачить, якщо зникне' : 'Вистачить на'}</div>
              <div className="v">{autonomy?.hours != null ? autonomyText(autonomy.hours) : '—'}</div>
            </div>
            <div className="tile">
              <div className="k">Вистачить до</div>
              <div className="v mono">{autonomy?.until ? new Date(autonomy.until).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' }) : '—'}</div>
            </div>
            <div className="tile">
              <div className="k">Напруга</div>
              <div className="v mono">{num(sample.battery_v, 2)} <span style={{ fontSize: 13, color: 'var(--ink-3)' }}>В</span></div>
            </div>
          </div>
        </section>
        )}
      </div>

      <div className="cols">
        {show('power') && (<>
        <section className="card" style={{ flex: '1 1 520px', minWidth: 0 }}>
          <div className="row-split">
            <h2>Потужність, Вт</h2>
            <div className="seg">
              {RANGES.map((h) => (
                <button key={h} aria-pressed={hours === h} onClick={() => onHours(h)}>{h} год</button>
              ))}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 18, margin: '14px 0 10px', fontSize: 12, color: 'var(--ink-2)', flexWrap: 'wrap' }}>
            <Legend color="var(--load)" label="Дім" value={sample.load_w} />
            <Legend color="var(--grid-c)" label="Мережа" value={sample.grid_w} />
            <Legend color="var(--bat)" label="АКБ" value={sample.battery_w} />
          </div>
          <TimeChart data={history} min={-500} max={1500} unit="Вт" shadeOutages
                     series={[
                       { key: 'load_w', label: 'Дім', color: 'var(--load)' },
                       { key: 'grid_w', label: 'Мережа', color: 'var(--grid-c)' },
                       { key: 'battery_w', label: 'АКБ', color: 'var(--bat)' },
                     ]} />
          <div style={{ height: 24 }} />
        </section>

        <section className="card" style={{ flex: '1 1 520px', minWidth: 0 }}>
          <div className="row-split">
            <h2>Заряд АКБ, %</h2>
            <span style={{ fontSize: 12, color: 'var(--ink-3)' }}>резерв {reserve} %</span>
          </div>
          <div style={{ height: 34 }} />
          <TimeChart data={history} min={0} max={100} unit="%" fixed
                     reference={{ value: reserve, label: `резерв ${reserve} %` }}
                     series={[{ key: 'soc', label: 'Заряд', color: 'var(--bat)' }]} />
          <div style={{ height: 24 }} />
        </section>
        </>)}
      </div>
    </>
  )
}

const autonomyText = (h: number) => {
  const total = Math.round(h * 60)
  const hh = Math.floor(total / 60)
  return hh ? `${hh} год ${total % 60} хв` : `${total} хв`
}

function Legend({ color, label, value }: { color: string; label: string; value: number | null }) {
  return (
    <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      <i style={{ width: 10, height: 3, borderRadius: 2, background: color }} />
      {label} <b className="mono" style={{ color: 'var(--ink)' }}>{value === null ? '—' : Math.round(value)}</b>
    </span>
  )
}
