export const pad = (n: number) => String(n).padStart(2, '0')

/** ISO → «18:30». Час у макеті завжди локальний і без секунд. */
export const hhmm = (iso: string) =>
  new Date(iso).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })

export const dmy = (iso: string) =>
  new Date(iso).toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit' })

/** «10 год 7 хв» читається, «10.11 год» — ні. */
export const humanMinutes = (min: number) => {
  const total = Math.max(0, Math.round(min))
  const h = Math.floor(total / 60)
  return h ? `${h} год ${total % 60} хв` : `${total} хв`
}

export const humanHours = (h: number) => humanMinutes(h * 60)

export const num = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined ? '—' : v.toFixed(digits)
