const TICKS = 60

/** Кільце заряду з 60 рисок: заповнені — зелені, позначка резерву — біла,
    зона під відсічкою — приглушено червона. */
export function Ring({ soc, reserve, cutoff, r0 = 78, r1 = 92 }: {
  soc: number; reserve: number; cutoff: number; r0?: number; r1?: number
}) {
  const ticks = Array.from({ length: TICKS }, (_, i) => {
    const a = (i / TICKS) * Math.PI * 2 - Math.PI / 2
    const pct = ((i + 0.5) / TICKS) * 100
    const isReserve = Math.abs(pct - reserve) < 100 / TICKS / 2 + 0.01
    const color = isReserve ? '#ffffff'
      : pct <= soc ? 'var(--bat)'
      : pct <= cutoff ? 'rgba(208,59,59,0.45)' : 'rgba(255,255,255,0.10)'
    return {
      key: i,
      x1: 100 + Math.cos(a) * r0, y1: 100 + Math.sin(a) * r0,
      x2: 100 + Math.cos(a) * r1, y2: 100 + Math.sin(a) * r1,
      color, width: isReserve ? 3 : 2.2,
    }
  })

  return (
    <svg viewBox="0 0 200 200" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%' }}>
      {ticks.map((t) => (
        <line key={t.key} x1={t.x1} y1={t.y1} x2={t.x2} y2={t.y2}
              stroke={t.color} strokeWidth={t.width} strokeLinecap="round" />
      ))}
    </svg>
  )
}
