import { INVERTER_PATHS, NODE_ICONS } from '../icons'
import type { Sample } from '../api'

type Flow = { d: string; color: string; power: number; active: boolean; reverse?: boolean }

/** Дві розкладки схеми: широка для десктопа і вертикальна для телефона.
    Координати взяті з макетів як є — підганяти їх «на око» немає сенсу. */
const LAYOUTS = {
  desktop: {
    viewBox: '0 0 1000 640', ratio: '1000/640',
    paths: ['M215 262 H435', 'M565 262 H785', 'M500 345 V420'],
    grid: { left: '15%', top: '40.94%', size: 9, label: '50%' },
    inverter: { left: '50%', top: '40.94%', size: 10 },
    home: { left: '85%', top: '40.94%', size: 9, label: '50%' },
    battery: { left: '50%', top: '73%', size: 8, label: '81.5%' },
    unit: 'cqw' as const,
  },
  phone: {
    viewBox: '0 0 360 470', ratio: '360/470',
    paths: ['M180 132 V196', 'M152 226 C 110 226, 90 250, 90 308', 'M208 226 C 250 226, 270 250, 270 310'],
    grid: { left: '50%', top: '10.6%', size: 52, label: '17.5%' },
    inverter: { left: '50%', top: '48%', size: 50 },
    home: { left: '25%', top: '72%', size: 50, label: '79%' },
    battery: { left: '75%', top: '72%', size: 46, label: '79%' },
    unit: 'px' as const,
  },
} as const

const GRADIENTS: [string, string, string][] = [
  ['gInv', '#ffffff', '#b9b8b0'],
  ['gFac', '#ffb08a', '#d95926'],
  ['gHome', '#a9cdf7', '#3987e5'],
  ['gBat', '#8ff0c9', '#199e70'],
]

/** Рух «кульок» по лінії: що більша потужність — то швидше. */
function Dots({ flow }: { flow: Flow }) {
  const dur = Math.max(0.9, 2.6 - flow.power / 900)
  return (
    <>
      {[0, 1, 2].map((j) => (
        <circle key={j} r={4.5} fill={flow.color}
                style={{ filter: `drop-shadow(0 0 6px ${flow.color})` }}>
          <animateMotion dur={`${dur.toFixed(2)}s`} repeatCount="indefinite"
                         begin={`${(-j / 3 * dur).toFixed(2)}s`} path={flow.d}
                         keyPoints={flow.reverse ? '1;0' : '0;1'} keyTimes="0;1" calcMode="linear" />
        </circle>
      ))}
    </>
  )
}

function Node({ left, top, icon, gradient, glow, size, unit }: {
  left: string; top: string; icon: string; gradient: string; glow: string
  size: number; unit: 'cqw' | 'px'
}) {
  return (
    <div style={{
      position: 'absolute', left, top, transform: 'translate(-50%,-50%)',
      width: `${size}${unit}`, height: `${size}${unit}`, pointerEvents: 'none',
    }}>
      <div style={{
        position: 'absolute', inset: '-30%', borderRadius: '50%',
        background: `radial-gradient(circle,${glow} 0%,transparent 65%)`, opacity: 0.5, filter: 'blur(10px)',
      }} />
      <svg viewBox="0 0 256 256" fill={`url(#${gradient})`} style={{
        position: 'relative', width: '100%', height: '100%',
        filter: `drop-shadow(0 8px 16px rgba(0,0,0,0.5)) drop-shadow(0 0 14px ${glow}66)`,
      }}>
        <path d={icon} />
      </svg>
    </div>
  )
}

function Label({ left, top, title, value, unit, note, color, noteColor, phone }: {
  left: string; top: string; title: string; value: string; unit: string
  note?: string; color: string; noteColor?: string; phone?: boolean
}) {
  const sz = phone
    ? { pad: '6px 14px 7px', radius: 14, min: 104, title: 11, value: 20, unit: 12, note: 11, gap: 3 }
    : { pad: '0.7cqw 1.6cqw 0.8cqw', radius: '1.4cqw', min: '12cqw', title: 'max(9px,1.25cqw)',
        value: 'max(16px,2.5cqw)', unit: 'max(10.5px,1.69cqw)', note: 'max(9px,1.2cqw)', gap: '0.52cqw' }
  return (
    <div style={{
      position: 'absolute', left, top, transform: 'translateX(-50%)',
      padding: sz.pad, borderRadius: sz.radius,
      background: 'rgba(28,28,30,0.94)', border: `${phone ? 0.5 : 1}px solid ${color}55`,
      boxShadow: `0 8px 24px -10px ${color}`, textAlign: 'center', minWidth: sz.min,
    }}>
      <div style={{ fontSize: sz.title, color: 'var(--ink-2)' }}>{title}</div>
      <div className="mono" style={{ fontSize: sz.value, fontWeight: phone ? 700 : 600, lineHeight: 1.25 }}>
        {value}<span style={{ fontSize: sz.unit, color: 'var(--ink-3)', marginLeft: sz.gap }}>{unit}</span>
      </div>
      {note && (
        <div className="mono" style={{ fontSize: sz.note, color: noteColor ?? 'var(--ink-3)', fontWeight: noteColor ? 600 : 400 }}>
          {note}
        </div>
      )}
    </div>
  )
}

/** Схема потоків: мережа → інвертор → дім, і окрема гілка на акумулятор.
    Напрям гілки АКБ залежить від знаку потужності: відʼємна — заряд, додатна — розряд. */
export function PowerFlow({ sample, animate = true, phone = false }: {
  sample: Sample; animate?: boolean; phone?: boolean
}) {
  const L = phone ? LAYOUTS.phone : LAYOUTS.desktop
  const bat = sample.battery_w ?? 0
  const charging = bat < 0
  const flows: Flow[] = [
    { d: L.paths[0], color: 'var(--grid-c)', power: sample.grid_w ?? 0, active: (sample.grid_w ?? 0) > 5 },
    { d: L.paths[1], color: 'var(--load)', power: sample.load_w ?? 0, active: (sample.load_w ?? 0) > 5 },
    { d: L.paths[2], color: 'var(--bat)', power: Math.abs(bat), active: Math.abs(bat) > 5, reverse: !charging },
  ]

  return (
    <div style={{
      position: 'relative', aspectRatio: L.ratio,
      containerType: phone ? undefined : 'inline-size', marginTop: phone ? 0 : '-7%',
    }}>
      <svg viewBox={L.viewBox} preserveAspectRatio="xMidYMid meet"
           style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', overflow: 'visible' }}>
        <defs>
          {GRADIENTS.map(([id, from, to]) => (
            <linearGradient key={id} id={id} x1="0" y1="0" x2="0.4" y2="1">
              <stop offset="0" stopColor={from} /><stop offset="1" stopColor={to} />
            </linearGradient>
          ))}
        </defs>
        {flows.map((f, i) => (
          <path key={i} d={f.d} fill="none"
                stroke={f.active ? f.color : 'rgba(255,255,255,0.14)'}
                strokeOpacity={f.active ? 0.28 : 1}
                strokeWidth={f.active ? 3 : 1.5}
                strokeDasharray={f.active ? undefined : '4 6'} strokeLinecap="round" />
        ))}
        {animate && flows.filter((f) => f.active).map((f, i) => <Dots key={i} flow={f} />)}
      </svg>

      <Node {...L.grid} icon={NODE_ICONS.grid} gradient="gFac" glow="#d95926" unit={L.unit} />
      <Label left={L.grid.left} top={L.grid.label} title="Мережа" color="#d95926" phone={phone}
             value={String(Math.round(sample.grid_w ?? 0))} unit="Вт"
             note={phone ? undefined : `${(sample.grid_v ?? 0).toFixed(1)} В`} />

      <div style={{
        position: 'absolute', left: L.inverter.left, top: L.inverter.top,
        transform: phone ? 'translate(-50%,-50%)' : 'translate(-50%,-1.5cqw)',
        marginTop: phone ? 0 : '-3.5cqw',
        display: 'flex', flexDirection: 'column', alignItems: 'center', gap: phone ? 4 : '0.8cqw',
      }}>
        <div style={{
          position: 'relative', display: 'grid', placeItems: 'center',
          width: `${L.inverter.size}${L.unit}`, height: `${L.inverter.size}${L.unit}`,
        }}>
          <div style={{
            position: 'absolute', inset: '-20%', borderRadius: '50%',
            background: 'radial-gradient(circle,#ffffff 0%,transparent 65%)', opacity: 0.18, filter: 'blur(10px)',
          }} />
          <svg viewBox="0 0 48 48" style={{
            position: 'relative', width: '100%', height: '100%',
            filter: 'drop-shadow(0 8px 16px rgba(0,0,0,0.5)) drop-shadow(0 0 12px rgba(255,255,255,0.35))',
          }}>
            {INVERTER_PATHS.map((d, i) => <path key={i} fill="url(#gInv)" d={d} />)}
          </svg>
        </div>
        <div style={{ fontSize: phone ? 11 : 'max(9px,1.25cqw)', fontWeight: 600, color: 'var(--ink-2)' }}>Інвертор</div>
      </div>

      <Node {...L.home} icon={NODE_ICONS.home} gradient="gHome" glow="#3987e5" unit={L.unit} />
      <Label left={L.home.left} top={L.home.label} title="Дім" color="#3987e5" phone={phone}
             value={String(Math.round(sample.load_w ?? 0))} unit="Вт"
             note={phone ? undefined : 'споживання'} />

      <Node {...L.battery} icon={NODE_ICONS.battery} gradient="gBat" glow="#199e70" unit={L.unit} />
      <Label left={L.battery.left} top={L.battery.label} color="#199e70" phone={phone}
             title={phone ? `АКБ · ${sample.soc ?? '—'}%` : (charging ? 'Акумулятор · заряд' : 'Акумулятор · розряд')}
             value={String(Math.round(Math.abs(bat)))} unit="Вт"
             note={phone ? undefined : `${sample.soc ?? '—'}%`} noteColor="var(--bat-bright)" />
    </div>
  )
}
