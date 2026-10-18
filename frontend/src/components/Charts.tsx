import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Line, LineChart,
  ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import type { HistoryPoint, Sample } from '../api'
import { useTokens } from '../useTokens'

const hhmm = (ts: string) => new Date(ts).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })

type Row = { name: string; color: string; value: number | null; unit: string }

function Tip({ title, rows }: { title: string; rows: Row[] }) {
  return (
    <div className="tip">
      <b>{title}</b>
      {rows.map((r) => (
        <div key={r.name}>
          <span style={{ color: 'var(--text-secondary)' }}>
            <i style={{
              display: 'inline-block', width: 8, height: 8, borderRadius: 2,
              background: r.color, marginRight: 6,
            }} />{r.name}
          </span>
          <span>{r.value === null ? '—' : `${Math.round(r.value)} ${r.unit}`}</span>
        </div>
      ))}
    </div>
  )
}

/** Три потоки потужності. Одна вісь: усі величини у ватах — другої шкали тут бути не може. */
export function PowerChart({ data, live }: { data: HistoryPoint[]; live: Sample | null }) {
  const t = useTokens()
  const series = [
    { key: 'load_w' as const, name: 'Навантаження', color: t['series-1'], now: live?.load_w },
    { key: 'grid_w' as const, name: 'Мережа', color: t['series-2'], now: live?.grid_w },
    { key: 'battery_w' as const, name: 'Батарея', color: t['series-3'], now: live?.battery_w },
  ]
  return (
    <div className="card">
      <h2>Потоки потужності, Вт</h2>
      <div className="legend">
        {series.map((s) => (
          <span key={s.key}>
            <i style={{ background: s.color }} />
            {s.name}
            <b style={{ color: 'var(--text-primary)', fontVariantNumeric: 'tabular-nums' }}>
              {s.now === null || s.now === undefined ? '—' : Math.round(s.now)}
            </b>
          </span>
        ))}
      </div>
      <ResponsiveContainer width="100%" height={230}>
        <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -12 }}>
          <CartesianGrid stroke={t.grid} vertical={false} />
          <XAxis dataKey="ts" tickFormatter={hhmm} stroke={t.axis}
                 tick={{ fill: t['text-muted'], fontSize: 11 }} minTickGap={44} />
          <YAxis stroke={t.axis} tick={{ fill: t['text-muted'], fontSize: 11 }} width={52} />
          <ReferenceLine y={0} stroke={t.axis} />
          <Tooltip
            cursor={{ stroke: t['text-muted'], strokeWidth: 1 }}
            content={({ active, payload, label }) =>
              active && payload?.length ? (
                <Tip title={hhmm(String(label))} rows={series.map((s) => ({
                  name: s.name, color: s.color, unit: 'Вт',
                  value: (payload.find((p) => p.dataKey === s.key)?.value as number) ?? null,
                }))} />
              ) : null}
          />
          {series.map((s) => (
            <Line key={s.key} type="monotone" dataKey={s.key} stroke={s.color}
                  strokeWidth={2} dot={false} activeDot={{ r: 4, strokeWidth: 0 }}
                  isAnimationActive={false} connectNulls />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Одна серія — легенда не потрібна, заголовок її й називає. */
export function SocChart({ data, reserve }: { data: HistoryPoint[]; reserve: number }) {
  const t = useTokens()
  return (
    <div className="card">
      <h2>Заряд АКБ, %</h2>
      <ResponsiveContainer width="100%" height={230}>
        <AreaChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -12 }}>
          <defs>
            <linearGradient id="socFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={t['series-1']} stopOpacity={0.22} />
              <stop offset="100%" stopColor={t['series-1']} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke={t.grid} vertical={false} />
          <XAxis dataKey="ts" tickFormatter={hhmm} stroke={t.axis}
                 tick={{ fill: t['text-muted'], fontSize: 11 }} minTickGap={44} />
          <YAxis domain={[0, 100]} stroke={t.axis}
                 tick={{ fill: t['text-muted'], fontSize: 11 }} width={52} />
          <ReferenceLine y={reserve} stroke={t['text-muted']} strokeDasharray="4 4"
                         label={{ value: `резерв ${reserve} %`, position: 'insideTopRight',
                                  fill: t['text-muted'], fontSize: 11 }} />
          <Tooltip
            cursor={{ stroke: t['text-muted'], strokeWidth: 1 }}
            content={({ active, payload, label }) =>
              active && payload?.length ? (
                <Tip title={hhmm(String(label))} rows={[{
                  name: 'Заряд', color: t['series-1'], unit: '%',
                  value: (payload[0].value as number) ?? null,
                }]} />
              ) : null}
          />
          <Area type="monotone" dataKey="soc" stroke={t['series-1']} strokeWidth={2}
                fill="url(#socFill)" isAnimationActive={false} connectNulls
                activeDot={{ r: 4, strokeWidth: 0 }} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Розбаланс: відхилення кожної комірки від середнього по пакету — робота для
    розбіжної шкали (вище/нижче базової лінії), а не для стовпчиків від нуля. */
export function CellsChart({ cells }: { cells: number[] }) {
  const t = useTokens()
  if (!cells.length) {
    return (
      <div className="card">
        <h2>Комірки АКБ</h2>
        <p className="hint">Дані зʼявляться, коли інвертор матиме звʼязок із BMS.</p>
      </div>
    )
  }
  const mean = cells.reduce((a, b) => a + b, 0) / cells.length
  const data = cells.map((v, i) => ({ cell: `${i + 1}`, dev: Math.round((v - mean) * 1000), v }))
  const worst = Math.max(...data.map((d) => Math.abs(d.dev)), 5)

  return (
    <div className="card">
      <h2>Відхилення комірок від середнього ({mean.toFixed(3)} В), мВ</h2>
      <ResponsiveContainer width="100%" height={190}>
        <BarChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
          <CartesianGrid stroke={t.grid} vertical={false} />
          <XAxis dataKey="cell" stroke={t.axis} tick={{ fill: t['text-muted'], fontSize: 11 }} />
          <YAxis domain={[-worst, worst]} stroke={t.axis}
                 tick={{ fill: t['text-muted'], fontSize: 11 }} width={52} />
          <ReferenceLine y={0} stroke={t.axis} />
          <Tooltip
            cursor={{ fill: 'transparent' }}
            content={({ active, payload }) => {
              const p = payload?.[0]?.payload as { cell: string; dev: number; v: number } | undefined
              return active && p ? (
                <Tip title={`Комірка ${p.cell}`} rows={[
                  { name: 'Напруга', color: t['series-1'], unit: 'мВ', value: p.v * 1000 },
                  { name: 'Відхилення', color: p.dev >= 0 ? t['diverge-pos'] : t['diverge-neg'],
                    unit: 'мВ', value: p.dev },
                ]} />
              ) : null
            }}
          />
          <Bar dataKey="dev" radius={[3, 3, 3, 3]} isAnimationActive={false}>
            {data.map((d) => (
              <Cell key={d.cell} fill={d.dev >= 0 ? t['diverge-pos'] : t['diverge-neg']} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>

      <details>
        <summary className="hint" style={{ cursor: 'pointer', marginTop: 8 }}>Таблиця значень</summary>
        <table className="cells">
          <thead><tr><th>Комірка</th><th>Напруга, В</th><th>Відхилення, мВ</th></tr></thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.cell}>
                <td>{d.cell}</td><td>{d.v.toFixed(3)}</td><td>{d.dev > 0 ? `+${d.dev}` : d.dev}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  )
}
