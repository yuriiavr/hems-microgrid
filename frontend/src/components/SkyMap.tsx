import type { SkyCell } from '../api'

const R = 140, PAD = 26
const SIZE = (R + PAD) * 2

/** Полярна сітка неба: центр — зеніт, край — горизонт.
 *
 * Саме так тінь і виглядає насправді: не «після четвертої», а «коли Сонце
 * заходить у цей сектор». Та сама ділянка повторюється в різні дати, тому
 * карта читається однаково і в листопаді, і в лютому. */
const point = (azimuthDeg: number, elevationDeg: number) => {
  const r = ((90 - Math.max(0, Math.min(90, elevationDeg))) / 90) * R
  const a = (azimuthDeg * Math.PI) / 180
  return [R + PAD + r * Math.sin(a), R + PAD - r * Math.cos(a)]
}

/** Колір комірки: від глухої тіні до виграшу понад модель. */
function shade(factor: number): string {
  if (factor >= 1.05) return `rgba(63,185,80,${Math.min(0.55, (factor - 1) * 1.2 + 0.18)})`
  if (factor >= 0.95) return 'rgba(255,255,255,0.10)'
  return `rgba(208,59,59,${Math.min(0.62, (1 - factor) * 0.75 + 0.12)})`
}

function sector(az: number, el: number, dAz: number, dEl: number): string {
  const a0 = az - dAz / 2, a1 = az + dAz / 2
  const e0 = Math.max(0, el - dEl / 2), e1 = Math.min(90, el + dEl / 2)
  const [x0, y0] = point(a0, e0)
  const [x1, y1] = point(a1, e0)
  const [x2, y2] = point(a1, e1)
  const [x3, y3] = point(a0, e1)
  const rOut = ((90 - e0) / 90) * R, rIn = ((90 - e1) / 90) * R
  return `M${x0} ${y0} A${rOut} ${rOut} 0 0 1 ${x1} ${y1} L${x2} ${y2} A${rIn} ${rIn} 0 0 0 ${x3} ${y3} Z`
}

export function SkyMap({ cells, azStep, elStep }: {
  cells: SkyCell[]; azStep: number; elStep: number
}) {
  const rings = [0, 30, 60]
  const marks: [number, string][] = [[0, 'Пн'], [90, 'Сх'], [180, 'Пд'], [270, 'Зх']]

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 18, alignItems: 'center' }}>
      <svg viewBox={`0 0 ${SIZE} ${SIZE}`} style={{ width: '100%', maxWidth: 330, height: 'auto' }}>
        <circle cx={R + PAD} cy={R + PAD} r={R} fill="var(--well)" stroke="rgba(255,255,255,0.12)" />
        {cells.map((c) => (
          <path key={`${c.azimuth_deg}-${c.elevation_deg}`}
                d={sector(c.azimuth_deg, c.elevation_deg, azStep, elStep)}
                fill={shade(c.factor)}
                opacity={c.trusted ? 1 : 0.35}
                stroke="rgba(0,0,0,0.18)" strokeWidth={0.5} />
        ))}
        {rings.map((el) => (
          <circle key={el} cx={R + PAD} cy={R + PAD} r={((90 - el) / 90) * R}
                  fill="none" stroke="rgba(255,255,255,0.10)" strokeDasharray="3 4" />
        ))}
        {marks.map(([az, label]) => {
          const [x, y] = point(az, -7)
          return (
            <text key={label} x={x} y={y} fill="var(--ink-3)" fontSize={13}
                  textAnchor="middle" dominantBaseline="middle">{label}</text>
          )
        })}
        {rings.filter((e) => e > 0).map((el) => {
          const [x, y] = point(0, el)
          return <text key={el} x={x + 11} y={y} fill="var(--ink-3)" fontSize={10}
                       textAnchor="start" dominantBaseline="middle">{el}°</text>
        })}
      </svg>
      <div className="hint" style={{ display: 'grid', gap: 6, minWidth: 180, flex: 1 }}>
        <div><span style={{ display: 'inline-block', width: 12, height: 12, background: shade(0.3), borderRadius: 3, marginRight: 8 }} />генерації бракує — ймовірна тінь</div>
        <div><span style={{ display: 'inline-block', width: 12, height: 12, background: shade(1), borderRadius: 3, marginRight: 8 }} />як у моделі</div>
        <div><span style={{ display: 'inline-block', width: 12, height: 12, background: shade(1.3), borderRadius: 3, marginRight: 8 }} />більше за модель</div>
        <div style={{ color: 'var(--ink-3)', marginTop: 4 }}>
          Бліді комірки — проб там ще мало, і поправку з них не беруть. Центр кола — Сонце
          прямо над головою, край — горизонт.
        </div>
      </div>
    </div>
  )
}
