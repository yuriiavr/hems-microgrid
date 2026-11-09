import { useEffect, useMemo, useState } from 'react'
import {
  deviceSwitch, getDevices, getFlex, getPvFit, getSolar, putFlex,
  type Devices, type FlexibleLoad, type FlexSource, type FlexState,
  type PvFitReport, type Solar as SolarData,
} from '../api'
import { Dropdown } from '../components/Dropdown'
import { SkyMap } from '../components/SkyMap'

const SOURCES: { id: FlexSource; title: string; note: string }[] = [
  { id: 'sun_only', title: 'Тільки з сонця', note: 'Прилад працює лише тоді, коли сонця вистачає і на дім, і на нього. Не буде сонця — не буде й заряду.' },
  { id: 'anytime', title: 'Коли дешевше', note: 'Планувальник обирає сам: спершу надлишок сонця, далі нічна зона. З батареї не живить ніколи.' },
]
const HOURS = [7, 12, 18, 21, 23]

/** Крива прогнозу. Окремо від TimeChart: той малює історію телеметрії, а тут майбутнє. */
function Curve({ data }: { data: SolarData['series'] }) {
  const W = 1000, H = 200
  const peak = Math.max(1, ...data.map((p) => Math.max(p.pv_kw, p.modelled_kw)))
  const y = (v: number) => H - (v / peak) * (H - 24)
  const x = (i: number) => (i / Math.max(1, data.length - 1)) * W
  const line = (key: 'pv_kw' | 'surplus_kw' | 'modelled_kw') =>
    data.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(p[key]).toFixed(1)}`).join(' ')
  // Поправку показуємо лише коли вона щось змінює — інакше дві лінії збігаються.
  const corrected = data.some((p) => Math.abs(p.pv_kw - p.modelled_kw) > 0.02)

  // Межі доби — щоб було видно, де закінчується сьогодні.
  const midnights = data.map((p, i) => ({ i, t: new Date(p.t) }))
    .filter(({ t }) => t.getHours() === 0 && t.getMinutes() === 0)

  return (
    <div style={{ position: 'relative' }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 200, display: 'block' }} preserveAspectRatio="none">
        <path d={`${line('pv_kw')} L${W} ${H} L0 ${H} Z`} fill="rgba(240,180,41,0.16)" />
        {corrected && (
          <path d={line('modelled_kw')} fill="none" stroke="rgba(255,255,255,0.35)" strokeWidth={1.5}
                strokeDasharray="2 5" vectorEffect="non-scaling-stroke" />
        )}
        <path d={line('pv_kw')} fill="none" stroke="var(--sun, #f0b429)" strokeWidth={2} vectorEffect="non-scaling-stroke" />
        <path d={line('surplus_kw')} fill="none" stroke="var(--bat, #3fb950)" strokeWidth={2}
              strokeDasharray="5 4" vectorEffect="non-scaling-stroke" />
        {midnights.map(({ i }) => (
          <line key={i} x1={x(i)} x2={x(i)} y1={0} y2={H} stroke="rgba(255,255,255,0.14)" vectorEffect="non-scaling-stroke" />
        ))}
      </svg>
      <div className="hint" style={{ display: 'flex', gap: 16, marginTop: 6, flexWrap: 'wrap' }}>
        <span><b style={{ color: 'var(--sun, #f0b429)' }}>—</b> генерація, кВт</span>
        <span><b style={{ color: 'var(--bat, #3fb950)' }}>- -</b> надлишок понад потреби дому</span>
        {corrected && <span style={{ color: 'var(--ink-3)' }}>· · модель без поправки на дах</span>}
        <span style={{ color: 'var(--ink-3)' }}>пік {peak.toFixed(2)} кВт</span>
      </div>
    </div>
  )
}

function LoadCard({ load, plan, delivered, entities, onChange, onRemove, onSwitch }: {
  load: FlexibleLoad
  plan: FlexState['loads'][number]['plan']
  delivered: number
  entities: Devices['entities']
  onChange: (next: FlexibleLoad) => void
  onRemove: () => void
  onSwitch: (on: boolean) => void
}) {
  const set = <K extends keyof FlexibleLoad>(k: K, v: FlexibleLoad[K]) => onChange({ ...load, [k]: v })
  const left = Math.max(0, load.need_kwh - delivered)
  const entity = entities.find((e) => e.entity_id === load.entity_id)

  return (
    <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'start', gap: 12 }}>
        <div>
          <h2 style={{ marginBottom: 2 }}>{load.name || 'Без назви'}</h2>
          <span className="hint mono">{load.entity_id || '— прилад не обрано —'}</span>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button onClick={() => set('enabled', !load.enabled)} aria-pressed={load.enabled}
                  className="seg" style={{ padding: '7px 12px', fontSize: 13 }}>
            {load.enabled ? 'Увімкнено в план' : 'Поза планом'}
          </button>
          <button onClick={onRemove} className="seg" style={{ padding: '7px 12px', fontSize: 13, color: 'var(--ink-3)' }}>
            Прибрати
          </button>
        </div>
      </div>

      <Dropdown label="Прилад" value={entity?.name ?? load.entity_id ?? '— обрати —'} width={220}
                options={entities.map((e) => ({ id: e.entity_id, label: e.name }))}
                onPick={(id) => {
                  const picked = entities.find((e) => e.entity_id === id)
                  onChange({ ...load, entity_id: id, name: load.name || picked?.name || id })
                }} />

      <div className="seg" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr' }}>
        {SOURCES.map((s) => (
          <button key={s.id} aria-pressed={load.source === s.id} onClick={() => set('source', s.id)}
                  style={{ padding: '9px 6px', fontSize: 13 }}>{s.title}</button>
        ))}
      </div>
      <p className="hint">{SOURCES.find((s) => s.id === load.source)?.note}</p>

      <div className="setting-row">
        Потужність, кВт
        <Num value={load.power_kw} unit="кВт" onChange={(v) => set('power_kw', v)} />
      </div>
      <div className="setting-row">
        Треба за добу
        <Num value={load.need_kwh} unit="кВт·год" onChange={(v) => set('need_kwh', v)} />
      </div>
      <div className="setting-row">
        Готово до
        <div className="seg" style={{ background: 'var(--well)' }}>
          {HOURS.map((h) => (
            <button key={h} aria-pressed={load.by_hour === h} onClick={() => set('by_hour', h)}
                    className="mono" style={{ minWidth: 42, padding: '7px 8px', fontSize: 13 }}>{h}:00</button>
          ))}
        </div>
      </div>

      {plan && (
        <div style={{ borderTop: '1px solid rgba(255,255,255,0.08)', paddingTop: 10 }}>
          <div className="setting-row" style={{ marginBottom: 6 }}>
            <span>За планом</span>
            <span className="mono">{plan.kwh} кВт·год за {plan.hours} год</span>
          </div>
          {plan.windows.length > 0 ? (
            <div className="hint">
              Вікна: {plan.windows.map((w) => `${w.from.slice(11)}–${w.to.slice(11)}`).join(', ')}
            </div>
          ) : (
            <div className="hint">Вікон немає — дешевої енергії на горизонті не передбачається.</div>
          )}
          {plan.missing_kwh > 0.01 && (
            <div className="hint" style={{ color: 'var(--ink-2)', marginTop: 4 }}>
              Недодано {plan.missing_kwh} кВт·год: {load.source === 'sun_only'
                ? 'сонця до цього терміну не вистачить.'
                : 'потрібної енергії не вміщається в термін.'}
            </div>
          )}
          <div className="setting-row" style={{ marginTop: 8 }}>
            <span className="hint">Подано за добу: {delivered.toFixed(1)} з {load.need_kwh} кВт·год
              {left > 0.05 && `, лишилось ${left.toFixed(1)}`}</span>
            <button onClick={() => onSwitch(!plan.on_now)} className="seg"
                    style={{ padding: '7px 12px', fontSize: 13 }}>
              {plan.on_now ? 'Вимкнути зараз' : 'Увімкнути зараз'}
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

function Num({ value, unit, onChange }: { value: number; unit: string; onChange: (v: number) => void }) {
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 8, padding: '0 12px', height: 36,
      borderRadius: 10, background: 'var(--well)', border: '1px solid rgba(255,255,255,0.08)',
    }}>
      <input inputMode="decimal" value={value} className="mono"
             onChange={(e) => onChange(Number(e.target.value) || 0)}
             style={{ width: 46, background: 'transparent', border: 0, color: 'var(--ink)', textAlign: 'right', fontSize: 14, outline: 'none' }} />
      <span style={{ color: 'var(--ink-3)', fontSize: 13 }}>{unit}</span>
    </div>
  )
}

export function Solar() {
  const [solar, setSolar] = useState<SolarData | null>(null)
  const [flex, setFlex] = useState<FlexState | null>(null)
  const [devices, setDevices] = useState<Devices>({ ha_connected: false, entities: [] })
  const [draft, setDraft] = useState<FlexibleLoad[] | null>(null)
  const [saved, setSaved] = useState(false)
  const [fit, setFit] = useState<PvFitReport | null>(null)
  const [fitBusy, setFitBusy] = useState(false)

  const reload = () => {
    getSolar(2).then(setSolar).catch(() => {})
    getPvFit().then(setFit).catch(() => {})
    getFlex().then((f) => { setFlex(f); setDraft(f.loads.map(({ delivered_kwh, plan, ...l }) => l)) }).catch(() => {})
  }
  useEffect(() => {
    reload()
    getDevices().then(setDevices).catch(() => {})
    const id = setInterval(reload, 120_000)
    return () => clearInterval(id)
  }, [])

  const today = solar?.by_day[0]
  const tomorrow = solar?.by_day.find((d) => !d.partial && d !== solar.by_day[0]) ?? solar?.by_day[1]
  const planned = useMemo(
    () => new Map((flex?.loads ?? []).map((l) => [l.entity_id, l])),
    [flex],
  )

  if (!solar) return <div className="card">Завантаження прогнозу…</div>

  const save = async () => {
    if (!draft) return
    await putFlex(draft.filter((l) => l.entity_id))
    setSaved(true)
    reload()
  }

  return (
    <>
      <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
          <h2>Прогноз генерації</h2>
          <span className="hint">
            {solar.source}
            {solar.fetched_at && ` · ${solar.fetched_at.slice(11)}`}
          </span>
        </div>

        {!solar.installed && (
          <p className="hint" style={{ color: 'var(--ink-2)' }}>
            Панелі ще не підключені, тож планувальник рахує генерацію нульовою. Нижче — скільки
            давала б станція на {solar.peak_kw} кВт за цієї погоди: саме цим і можна вирішити,
            чи варто її ставити. Потужність і кути задаються в налаштуваннях.
          </p>
        )}
        {!solar.measured && (
          <p className="hint" style={{ color: 'var(--ink-2)' }}>
            Прогнозу погоди немає — показана песимістична оцінка за безхмарним небом. Планувати
            заряд із мережі на сподівання про сонце система не має права: завищений прогноз
            генерації означає недозаряджену батарею на момент відключення.
          </p>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(150px,1fr))', gap: 12 }}>
          {([['Сьогодні', today], ['Завтра', tomorrow]] as const).map(([label, d]) => (
            <div key={label} style={{ background: 'var(--well)', borderRadius: 12, padding: '12px 14px' }}>
              <div className="hint" style={{ marginBottom: 4 }}>{label}</div>
              <div className="mono" style={{ fontSize: 22 }}>{d ? d.kwh.toFixed(1) : '—'} <span style={{ fontSize: 13, color: 'var(--ink-3)' }}>кВт·год</span></div>
              <div className="hint" style={{ marginTop: 4 }}>
                {d ? `пік ${d.peak_kw.toFixed(2)} кВт · надлишок ${d.surplus_kwh.toFixed(1)} кВт·год` : ''}
                {d?.partial ? ' · доба неповна' : ''}
              </div>
            </div>
          ))}
        </div>

        <Curve data={solar.series} />
        <p className="hint">
          Надлишок — це те, що лишається від генерації після потреб дому. Growatt SPF не віддає
          в мережу, тож при заповненій батареї цей надлишок просто зникає: інвертор зменшує
          генерацію. Єдине, що з ним можна зробити — увімкнути прилад, якому байдуже, в яку
          годину працювати.
        </p>
      </section>

      <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
          <h2>Поправка під ваш дах</h2>
          <button onClick={() => { setFitBusy(true); getPvFit(true).then(setFit).finally(() => setFitBusy(false)) }}
                  className="seg" style={{ padding: '7px 12px', fontSize: 13 }}>
            {fitBusy ? 'Рахую…' : 'Перерахувати'}
          </button>
        </div>
        <p className="hint">
          Прогноз погоди однаковий на весь район, а дах у кожного свій: тінь від сусіднього
          будинку, бруд, інший кут, поворотна система. Система зіставляє прогноз із фактичною
          генерацією й виводить поправку — не за годинами доби, а за тим, де стоїть Сонце.
        </p>
        {fit && (
          <>
            <p style={{ color: fit.ready ? 'var(--ink)' : 'var(--ink-2)' }}>{fit.verdict}</p>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(130px,1fr))', gap: 10 }}>
              {[
                ['Розбіжність', fit.energy_bias_pct === null ? '—' : `${fit.energy_bias_pct > 0 ? '+' : ''}${fit.energy_bias_pct} %`],
                ['Коефіцієнт', fit.ready ? fit.global_factor.toFixed(2) : '—'],
                ['Днів даних', fit.days.toFixed(0)],
                ['Проб придатних', String(fit.samples_total)],
                ['З ясного неба', String(fit.samples_clear)],
                ['Відкинуто за повної АКБ', String(fit.samples_curtailed)],
              ].map(([label, value]) => (
                <div key={label} style={{ background: 'var(--well)', borderRadius: 10, padding: '9px 12px' }}>
                  <div className="hint" style={{ marginBottom: 2 }}>{label}</div>
                  <div className="mono" style={{ fontSize: 16 }}>{value}</div>
                </div>
              ))}
            </div>
            {fit.cells.length > 0 ? (
              <SkyMap cells={fit.cells} azStep={fit.cell_deg.azimuth} elStep={fit.cell_deg.elevation} />
            ) : (
              <p className="hint" style={{ color: 'var(--ink-3)' }}>
                Карта неба з'явиться, коли накопичаться проби при ясному небі: лише тоді
                прогнозу опромінення можна вірити, а різниця справді описує дах, а не хмару.
              </p>
            )}
            <p className="hint" style={{ color: 'var(--ink-3)' }}>
              Коефіцієнт рахується на основі «{fit.basis}». Проби за майже повної батареї
              відкидаються: тоді збір обмежує сам інвертор, а не небо. Поправка, що знижує
              прогноз, застосовується швидше за ту, що його підвищує — переоцінити сонце
              означає зустріти відключення з пустішою батареєю.
            </p>
          </>
        )}
      </section>

      <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12 }}>
          <h2>Куди дівати надлишок</h2>
          <span className="hint">
            {flex?.mode === 'active' ? 'прилади перемикаються' : flex?.mode === 'shadow' ? 'лише план, без перемикань' : 'вимкнено'}
          </span>
        </div>
        {!devices.ha_connected && (
          <p className="hint" style={{ color: 'var(--ink-2)' }}>
            Прилади приходять із Home Assistant — підключіть його в налаштуваннях, і вони
            з'являться у списку. Власних драйверів система не має й не матиме.
          </p>
        )}
        {flex?.last_apply?.errors?.length ? (
          <p className="hint" style={{ color: 'var(--ink-2)' }}>
            Не вдалося перемкнути: {flex.last_apply.errors.join('; ')}
          </p>
        ) : null}
        <button onClick={() => { setDraft([...(draft ?? []), {
                  entity_id: '', name: '', power_kw: 3, need_kwh: 9, by_hour: 21,
                  source: 'sun_only', enabled: true } ]); setSaved(false) }}
                className="seg" style={{ padding: '10px 14px', fontSize: 14, alignSelf: 'start' }}>
          Додати прилад
        </button>
      </section>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(380px,1fr))', gap: 16, alignItems: 'start' }}>
        {(draft ?? []).map((load, i) => (
          <LoadCard key={i} load={load}
                    plan={planned.get(load.entity_id)?.plan ?? null}
                    delivered={planned.get(load.entity_id)?.delivered_kwh ?? 0}
                    entities={devices.entities}
                    onChange={(next) => { const copy = [...draft!]; copy[i] = next; setDraft(copy); setSaved(false) }}
                    onRemove={() => { setDraft(draft!.filter((_, k) => k !== i)); setSaved(false) }}
                    onSwitch={(on) => deviceSwitch(load.entity_id, on).then(reload).catch(() => {})} />
        ))}
      </div>

      {draft?.length ? (
        <div style={{ display: 'flex', gap: 12 }}>
          <button onClick={save} className="btn-green" style={{
            padding: '13px 26px', borderRadius: 14, fontSize: 15,
            background: saved ? 'var(--bat-bright)' : 'var(--bat)',
          }}>{saved ? 'Збережено' : 'Зберегти прилади'}</button>
        </div>
      ) : null}
    </>
  )
}
