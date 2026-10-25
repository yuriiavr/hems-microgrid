export type Sample = {
  ts: string
  status: number | null
  status_text: string | null
  soc: number | null
  battery_v: number | null
  battery_w: number | null
  load_w: number | null
  grid_w: number | null
  grid_v: number | null
  pv_w: number | null
  cell_min_v: number | null
  cell_max_v: number | null
  bms_ok: number
  cells: number[]
  warnings: string[]
  telemetry: Record<string, number>
  settings: Record<string, string | number>
}

export type HistoryPoint = {
  ts: string
  status: number | null
  soc: number | null
  battery_v: number | null
  battery_w: number | null
  load_w: number | null
  grid_w: number | null
  grid_v: number | null
  pv_w: number | null
  cell_min_v: number | null
  cell_max_v: number | null
  bms_ok: number | null
}

export type Autonomy = {
  hours: number | null
  until: string | null
  draw_w: number
  source: string
  hypothetical: boolean
  available_kwh: number
  cutoff_pct: number
}

export type State = {
  sample: Sample | null
  error: string | null
  port: string
  history: { from: string | null; to: string | null; samples: number }
  autonomy: Autonomy | null
}

export type Settings = {
  mode: 'reserve_only' | 'optimize'
  control_mode: 'off' | 'shadow' | 'active'
  tariff_kind: 'flat' | 'two_zone' | 'three_zone' | 'dynamic'
  base_price_uah: number
  reserve_soc_pct: number
  poll_interval_s: number
  outage_provider: string
  outage_group: string
  outage_refresh_minutes: number
}

const json = async <T>(url: string, init?: RequestInit): Promise<T> => {
  const r = await fetch(url, init)
  if (!r.ok) throw new Error(`${url}: ${r.status}`)
  return r.json()
}

export const getState = () => json<State>('/api/state')
export const getHistory = (hours: number) => json<HistoryPoint[]>(`/api/history?hours=${hours}`)
export const getSettings = () => json<Settings>('/api/settings')
export const putSettings = (s: Settings) =>
  json<Settings>('/api/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(s),
  })

/** Живий канал телеметрії; повертає функцію відписки. */
export function liveSamples(onSample: (s: Sample) => void): () => void {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const socket = new WebSocket(`${proto}://${location.host}/ws`)
  socket.onmessage = (e) => onSample(JSON.parse(e.data))
  return () => socket.close()
}

export type Provider = { id: string; name: string; region: string; source: string; url?: string; groups: string[] }
export type Catalog = { regions: { region: string; providers: Provider[] }[]; fallback_groups: string[] }
export type Groups = { groups: string[]; live: boolean; error: string | null }

export type Window = { start: string; end: string; kind: 'off' | 'maybe' }
export type DaySchedule = {
  date: string; provider: string; group: string; source: string
  updated_at: string; windows: Window[]
}
export type NextWindow = {
  start: string; end: string; hours: number; hours_left: number
  in_minutes: number; active: boolean
  avg_load_w: number; draw_w: number; draw_source: string
  required_soc_pct: number | null; soc_now: number | null
  soc_at_start_pct: number | null; soc_after_pct: number | null; cutoff_pct: number; depletes_at: string | null
}
export type Schedule = { days: DaySchedule[]; next: NextWindow | null; origin: string }

export type Outage = {
  start: string; end: string | null; minutes: number
  soc_start: number | null; soc_end: number | null; soc_used_pct: number | null
  energy_kwh: number; avg_load_w: number; ongoing: boolean
}
export type OutageStats = {
  count: number; total_minutes: number; avg_minutes: number; longest_minutes: number
  energy_kwh: number; worst_kwh: number; median_kwh: number
  by_hour: number[]; usable_kwh: number; cutoff_pct: number
}

export type OutageHistory = {
  outages: Outage[]
  stats: OutageStats
  recommendation: {
    outages: number; reserve_pct: number | null; covered: number | null
    longest_minutes: number | null; worst_kwh: number | null; median_kwh?: number
  }
  usable_kwh: number
  cutoff_pct: number
}

export const getProviders = () => json<Catalog>('/api/outages/providers')
export const getSchedule = () => json<Schedule>('/api/outages/schedule')
export const getGroups = (providerId: string) =>
  json<Groups>(`/api/outages/groups?provider_id=${encodeURIComponent(providerId)}`)
export const getOutageHistory = () => json<OutageHistory>('/api/outages/history')
export const putSchedule = (d: DaySchedule) =>
  json<DaySchedule>('/api/outages/schedule', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(d),
  })

export type Street = { id: number; value: string }
export type House = { id: number; value: string }
export type GroupLookup = { group: string | null; matches: string[]; error: string | null }

export const getStreets = (providerId: string, query: string) =>
  json<Street[]>(`/api/outages/streets?provider_id=${encodeURIComponent(providerId)}&query=${encodeURIComponent(query)}`)
export const getHouses = (providerId: string, streetId: number) =>
  json<House[]>(`/api/outages/houses?provider_id=${encodeURIComponent(providerId)}&street_id=${streetId}`)
export const findGroup = (providerId: string, streetId: number, houseId: number) =>
  json<GroupLookup>(`/api/outages/find-group?provider_id=${encodeURIComponent(providerId)}&street_id=${streetId}&house_id=${houseId}`)

export type OutageNow = {
  active: boolean
  kind?: 'planned' | 'emergency'
  start?: string
  minutes?: number
  end?: string | null
  end_is_guess?: boolean
  hours_left?: number | null
  soc_now?: number | null
  soc_at_end?: number | null
  enough?: boolean | null
  cutoff_pct?: number
}

export const getOutageNow = () => json<OutageNow>('/api/outages/now')

export type Decision = {
  at: string; charge: boolean; reason: string
  soc_pct: number | null; required_soc_pct: number | null
  cheap_hour: boolean; outage_now: boolean
  window_start: string | null; window_end: string | null
  applied?: boolean
}
export type Control = {
  mode: 'off' | 'shadow' | 'active'
  writes_registers: boolean
  current: Decision | null
  recent: Decision[]
}

export const getControl = () => json<Control>('/api/control')

export type HaEntity = {
  entity_id: string; name: string; state: string; domain: string
  detail?: { on: boolean; mode: string; target_c: number; room_c: number | null } | null
  error?: string
}
export type HaStatus = {
  configured: boolean; connected: boolean; error: string | null
  message?: string; entities: HaEntity[]
}
export type ApplianceRule = 'keep' | 'outage' | 'if_short'
export type Appliance = { entity_id: string; name: string; rule: ApplianceRule; power_w: number }
export type Shedding = {
  mode: string; applied: boolean; outage: boolean
  charge_is_enough: boolean | null; saved_w: number
  actions: { entity_id: string; name: string; turn_off: boolean; reason: string }[]
}

export const getHaStatus = () => json<HaStatus>('/api/ha/status')
export const getAppliances = () => json<Appliance[]>('/api/ha/appliances')
export const putAppliances = (items: Appliance[]) =>
  json<Appliance[]>('/api/ha/appliances', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(items),
  })
export const getShedding = () => json<Shedding>('/api/ha/shedding')

export type HaConfigResult = { saved: boolean; connected: boolean; error: string | null; entities: number }

export const putHaConfig = (url: string, token: string) =>
  json<HaConfigResult>('/api/ha/config', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url, token }),
  })
export const haSwitch = (entityId: string, on: boolean) =>
  json<{ entity_id: string; on: boolean }>(
    `/api/ha/switch?entity_id=${encodeURIComponent(entityId)}&on=${on}`, { method: 'POST' })

export type Devices = { ha_connected: boolean; entities: HaEntity[] }
export type GreeFound = { ip: string; mac: string; added: boolean }

export const getDevices = () => json<Devices>('/api/devices')
export const deviceSwitch = (entityId: string, on: boolean) =>
  json<{ entity_id: string; on: boolean }>(
    `/api/devices/switch?entity_id=${encodeURIComponent(entityId)}&on=${on}`, { method: 'POST' })
export const greeDiscover = () => json<GreeFound[]>('/api/gree/discover')
export const greeAdd = (ip: string, mac: string, name: string) =>
  json<{ entity_id: string; name: string }>(
    `/api/gree/add?ip=${ip}&mac=${mac}&name=${encodeURIComponent(name)}`, { method: 'POST' })
export const greeRemove = (mac: string) =>
  json<{ removed: string }>(`/api/gree/${mac}`, { method: 'DELETE' })
