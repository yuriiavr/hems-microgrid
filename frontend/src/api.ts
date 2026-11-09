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
  voltage_guard: 'off' | 'shadow' | 'active'
  voltage_trip_low_v: number
  voltage_release_low_v: number
  voltage_trip_high_v: number
  voltage_release_high_v: number
  voltage_trip_samples: number
  voltage_release_s: number
  voltage_min_soc_pct: number
  pv_installed: boolean
  pv_peak_kw: number
  pv_tilt_deg: number
  pv_azimuth_deg: number
  pv_system_losses: number
  pv_mppt_max_kw: number
  flex_mode: 'off' | 'shadow' | 'active'
  clock_autosync: boolean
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

export const getDevices = () => json<Devices>('/api/devices')
export const deviceSwitch = (entityId: string, on: boolean) =>
  json<{ entity_id: string; on: boolean }>(
    `/api/devices/switch?entity_id=${encodeURIComponent(entityId)}&on=${on}`, { method: 'POST' })

export type VoltageEvent = {
  at: string
  kind: 'trip' | 'release' | 'blocked' | 'forced_release' | 'hold'
  reason: string
  grid_v: number
  soc_pct: number | null
  registers: Record<string, number>
  applied?: boolean
}
export type VoltageLimits = {
  trip_low_v: number; release_low_v: number
  trip_high_v: number; release_high_v: number
  trip_samples: number; release_s: number; min_soc_pct: number
}
export type VoltageQuality = {
  days: number; samples: number
  min_v: number | null; max_v: number | null; avg_v: number | null
  share_out_of_range_pct: number | null
  share_below_200_pct: number | null
  share_below_180_pct: number | null
}
export type Voltage = {
  mode: 'off' | 'shadow' | 'active'
  writes_registers: boolean
  grid_v: number | null
  warnings: string[]
  guard: {
    state: 'normal' | 'protect'
    since: string | null
    held_s: number | null
    trips: number
    limits: VoltageLimits
    restore: Record<string, number>
  }
  quality: VoltageQuality
  quality_today: VoltageQuality
  recent: VoltageEvent[]
}

export const getVoltage = () => json<Voltage>('/api/voltage')

export type SolarDay = {
  day: string
  kwh: number
  peak_kw: number
  /** Скільки з цього дім не з'їсть сам — саме це і можна подіти в гнучкий прилад. */
  surplus_kwh: number
  /** Доба в горизонт потрапила не повністю, тож сума неповна. */
  partial: boolean
}
export type SolarPoint = {
  t: string
  /** Прогноз із поправкою під конкретний дах. */
  pv_kw: number
  /** Та сама крива без поправки — щоб різницю було видно. */
  modelled_kw: number
  surplus_kw: number
  ghi: number
}

export type SkyCell = {
  azimuth_deg: number
  elevation_deg: number
  factor: number
  samples: number
  trusted: boolean
}
export type PvFit = {
  ready: boolean
  days: number
  /** На чому побудовано коефіцієнт: ясне небо надійніше за «усі проби». */
  basis: string
  global_factor: number
  global_samples: number
  /** На скільки відсотків модель розійшлася з фактом. */
  energy_bias_pct: number | null
  measured_kwh: number
  modelled_kwh: number
  samples_total: number
  samples_clear: number
  /** Проби, де збір обмежила повна батарея, а не небо. */
  samples_curtailed: number
  cells: SkyCell[]
  shade: { azimuth_deg: number; elevation_deg: number; factor: number; samples: number }[]
  verdict: string
}
export type Solar = {
  installed: boolean
  peak_kw: number
  tilt_deg: number
  azimuth_deg: number
  source: string
  /** false — це оцінка за безхмарним небом, а не прогноз. */
  measured: boolean
  fetched_at: string | null
  /** Прогноз уже поправлено під цей дах. */
  corrected: boolean
  fit: PvFit
  by_day: SolarDay[]
  series: SolarPoint[]
}

export const getSolar = (days = 2) => json<Solar>(`/api/solar?days=${days}`)

export type PvFitReport = PvFit & {
  window_days: number
  telemetry_rows: number
  weather_rows: number
  installed: boolean
  cell_deg: { azimuth: number; elevation: number }
}

export const getPvFit = (refresh = false) =>
  json<PvFitReport>(`/api/solar/fit${refresh ? '?refresh=true' : ''}`)

export type FlexSource = 'sun_only' | 'anytime'
export type FlexibleLoad = {
  entity_id: string
  name: string
  power_kw: number
  need_kwh: number
  by_hour: number
  source: FlexSource
  enabled: boolean
}
export type FlexWindow = { from: string; to: string }
export type FlexPlan = {
  on_now: boolean
  missing_kwh: number
  hours: number
  kwh: number
  windows: FlexWindow[]
}
export type FlexState = {
  mode: 'off' | 'shadow' | 'active'
  sources: Record<FlexSource, string>
  last_apply: { applied: boolean; switched: string[]; errors: string[] } | null
  loads: (FlexibleLoad & { delivered_kwh: number; plan: FlexPlan | null })[]
}

export const getFlex = () => json<FlexState>('/api/flex')
export const putFlex = (items: FlexibleLoad[]) =>
  json<FlexibleLoad[]>('/api/flex', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(items),
  })

/** Діагностика: що детектори бачать на цьому обладнанні просто зараз. */
export type Alarm = {
  detector: string
  at: string
  /** У MAD від базової лінії самого обʼєкта, а не від абсолютного порога. */
  severity: number
  value: number
  message: string
}
export type DiagRule = { name: string; title: string; watches: string }
export type Diagnostics = {
  /** Чи набралося історії більше за період калібрування. */
  ready: boolean
  days: number
  baseline_h: number
  samples: number
  /** Крок прорідженої телеметрії, с: у ньому міряються плато датчика. */
  step_s: number
  from: string | null
  to: string | null
  /** «Ще мало даних» і «несправності немає» — різні твердження. */
  detectors: Record<string, boolean>
  rules: DiagRule[]
  latest: Record<string, number>
  alarms: Alarm[]
}

export const getDiagnostics = (refresh = false) =>
  json<Diagnostics>(`/api/diagnostics${refresh ? '?refresh=true' : ''}`)

export type Kpi4Fault = {
  name: string
  description: string
  detected: boolean
  attributed: boolean
  detector: string | null
  first_alarm: string | null
  trip: string | null
  has_protection: boolean
  /** Запас часу між тривогою і спрацюванням захисту, год. */
  lead_h: number | null
  /** Від початку деградації до тривоги, год. */
  reaction_h: number | null
}
export type Kpi4 = {
  recall_pct: number
  attributed_pct: number
  false_alarms: number
  false_per_week: number
  clean_days: number
  baseline_h: number
  worst_lead_h: number | null
  /** Самі вимоги KPI 4 — приходять з бекенду, щоб не тримати тут другу копію. */
  required: { recall_pct: number; false_per_week: number; lead_h: number }
  faults: Kpi4Fault[]
  false_alarm_list: Alarm[]
  checks: Record<string, boolean>
}

export const getDiagnosticsKpi = () => json<Kpi4>('/api/diagnostics/kpi')

/** Годинник інвертора: за ним працюють його власні вікна живлення й заряду. */
export type ClockView = {
  inverter: string | null
  /** Момент читання регістрів, а не «зараз»: образ оновлюється раз на хвилину. */
  read_at: string | null
  drift_s: number | null
  tolerance_s: number
}
export type ClockSync = {
  write: boolean
  reason: string
  registers?: Record<string, number>
  before: ClockView
  after: ClockView
  errors?: string[]
}
export type Clock = ClockView & { autosync: boolean; last_sync: ClockSync | null }

export const getClock = (fresh = false) => json<Clock>(`/api/clock${fresh ? '?fresh=true' : ''}`)
export const syncClock = (force = false) =>
  json<ClockSync>(`/api/clock/sync${force ? '?force=true' : ''}`, { method: 'POST' })

/** План MILP на горизонт: що система збирається робити з інвертором. */
export type PlanStep = {
  t: string
  mode: 'SBU' | 'UTI' | 'SOL'
  soc_pct: number
  grid_charge_kw: number
  discharge_kw: number
  price: number
  grid_ok: boolean
  pv_kw: number
}
export type PlanCommand = {
  output_priority: string
  charger_priority: string
  ac_charge_current_a: number
  bat_to_uti_pct: number
  uti_to_bat_pct: number
}
export type LivePlan = {
  at: string
  reason: string
  status: string
  solve_time_s: number
  horizon_hours: number
  soc_now_pct: number
  outage_hours_ahead: number
  command: PlanCommand
  solar: { source: string; kwh_today: number; kwh_tomorrow: number; corrected: boolean }
  flex: { entity_id: string; name: string; on_now: boolean; missing_kwh: number }[]
  horizon: PlanStep[]
}
/** Спроба застосувати план. У тіньовому режимі `write` завжди false. */
export type PlanApply = {
  at: string
  write: boolean
  reason: string
  registers: Record<string, number>
  issues: string[]
}
export type PlanLogRow = {
  ts: string
  mode: string
  charge_a: number
  soc_pct: number
  reason: string
  status: string
  applied: number
}
/** Межі приходять з бекенду: інтерфейс не має права тримати другу копію. */
export type PlanLimits = {
  /** «Тільки резерв» означає резерв у всю ємність — звідси 100 % на графіку. */
  optimizer_mode: 'reserve_only' | 'optimize'
  reserve_soc_pct: number
  cutoff_soc_pct: number
  max_cycles_per_day: number
  capacity_kwh: number
  max_writes_per_hour: number
}
export type PlanState = {
  mode: 'off' | 'shadow' | 'active'
  writes_registers: boolean
  current: LivePlan | null
  apply: PlanApply | null
  last_write: { ts: string; registers: Record<string, number>; errors: string[] } | null
  writes_total: number
  recent: PlanLogRow[]
  limits: PlanLimits
}

export const getPlan = () => json<PlanState>('/api/plan')
