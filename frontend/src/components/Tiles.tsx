import type { Autonomy, Sample } from '../api'

const fmt = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined ? '—' : v.toFixed(digits)

function Tile({ label, value, unit, sub, children }: {
  label: string; value: string; unit?: string; sub?: string; children?: React.ReactNode
}) {
  return (
    <div className="card tile">
      <div className="label">{label}</div>
      <div className="value">{value}{unit && <span className="unit">{unit}</span>}</div>
      {sub && <div className="sub">{sub}</div>}
      {children}
    </div>
  )
}

/** «10.11 год» читається погано — людині потрібні години й хвилини. */
const hoursText = (h: number) => {
  const total = Math.round(h * 60)
  const hh = Math.floor(total / 60)
  return hh ? `${hh} год ${total % 60} хв` : `${total} хв`
}

export function Kpis({ sample, reserve, autonomy }: {
  sample: Sample; reserve: number; autonomy: Autonomy | null
}) {
  const soc = sample.soc ?? 0
  // Знак потужності АКБ: додатна — розряд, відʼємна — заряд (регістр 77 інвертора).
  const bat = sample.battery_w ?? 0
  const batLabel = bat > 0 ? 'віддає' : bat < 0 ? 'заряджається' : 'спокій'
  const spread = sample.cell_max_v && sample.cell_min_v
    ? Math.round((sample.cell_max_v - sample.cell_min_v) * 1000) : null

  return (
    <div className="kpis">
      <Tile label="Заряд АКБ" value={fmt(soc)} unit="%"
            sub={`${fmt(sample.battery_v, 2)} В · резерв ${reserve} %`}>
        <div className="meter">
          <i style={{ width: `${Math.min(100, Math.max(0, soc))}%` }} />
          <u style={{ left: `${reserve}%` }} title={`резерв ${reserve} %`} />
        </div>
      </Tile>
      <Tile label="Навантаження" value={fmt(sample.load_w)} unit="Вт"
            sub={sample.status_text ?? ''} />
      <Tile label="Мережа" value={fmt(sample.grid_w)} unit="Вт"
            sub={`${fmt(sample.grid_v, 1)} В`} />
      <Tile label="Батарея" value={fmt(Math.abs(bat))} unit="Вт" sub={batLabel} />
      {autonomy?.hours != null && (
        <Tile
          label={autonomy.hypothetical ? 'Вистачить, якщо зникне світло' : 'Заряду вистачить на'}
          value={hoursText(autonomy.hours)}
          sub={`до ${new Date(autonomy.until!).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })}` +
               ` · ${autonomy.draw_w} Вт · ${autonomy.available_kwh} кВт·год до ${autonomy.cutoff_pct} %`}
        />
      )}
      <Tile label="Розбаланс комірок" value={spread === null ? '—' : String(spread)} unit="мВ"
            sub={`${sample.cells.length} комірок від BMS`} />
    </div>
  )
}

export function LinkBadge({ sample, error }: { sample: Sample | null; error: string | null }) {
  if (error) return <span className="badge bad"><i />Інвертор не відповідає</span>
  if (!sample) return <span className="badge warn"><i />Очікую перше зчитування</span>
  if (!sample.bms_ok) return <span className="badge warn"><i />Немає звʼязку з BMS</span>
  const t = new Date(sample.ts).toLocaleTimeString('uk-UA')
  return <span className="badge ok"><i />Звʼязок із BMS · {t}</span>
}
