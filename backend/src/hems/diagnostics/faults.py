"""Внесення несправностей у телеметрію (завдання #20 плану).

KPI 4 вимагає попередження щонайменше за 24 години до спрацювання захисту, і
саме це визначає, якими мусять бути несправності тут. Разова підміна значення
нічого не перевіряє: вона або помітна одразу, або не помітна ніколи. Тому кожна
несправність **прогресивна** — росте в часі з відомою швидкістю, аж поки не
доведе до спрацювання захисту. Момент спрацювання повертається разом із даними,
і запас часу рахується як різниця між ним і першою тривогою.

Основа — справжня телеметрія пілоту, а не синтетика: так перевіряється й те,
що детектор не плутає несправність зі звичайним шумом конкретного об'єкта.

Частина несправностей захисту не має взагалі (мертвий стрінг, застиглий
датчик). Для них вимога «за 24 години» безпредметна, і в оцінці вони
враховуються лише повнотою виявлення — інакше KPI вийшов би вигаданим.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from hems.diagnostics.signals import PACK_CELLS, VISIBLE_CELLS

# Межі захисту. Комірковий поріг BMS LiFePO4 — 2.5 В; нижній поріг інвертора по
# шині взято 42 В (штатне значення для 48-вольтових систем SPF). Поріг
# дерейтингу за температурою — 90 °C: саме при ньому інвертор підіймає
# попередження «Output power derating», яке на пілоті вже спостерігалось.
CELL_UNDER_V = 2.50
PACK_UNDER_V = 42.0
DERATING_C = 90.0


@dataclass(frozen=True)
class Injection:
    """Телеметрія з внесеною несправністю та момент спрацювання захисту."""

    kind: str
    description: str
    frame: pd.DataFrame
    onset: pd.Timestamp
    # None — у цієї несправності захисту немає, запас часу не визначений.
    trip: pd.Timestamp | None
    has_protection: bool

    @property
    def window_h(self) -> float:
        """Скільки годин від початку деградації до спрацювання захисту."""
        if self.trip is None:
            return float("nan")
        return (self.trip - self.onset).total_seconds() / 3600


def _ramp(index: pd.DatetimeIndex, onset: pd.Timestamp, per_day: float) -> np.ndarray:
    """Лінійне наростання від нуля з моменту `onset`, одиниць на добу."""
    days = (index - onset).total_seconds() / 86400
    return np.clip(days, 0.0, None) * per_day


def _onset_at(index: pd.DatetimeIndex, fraction: float,
              onset: pd.Timestamp | None = None) -> pd.Timestamp:
    """Момент початку деградації: явний або часткою від записаного проміжку."""
    if onset is not None:
        return max(onset, index[0])
    return index[int(len(index) * fraction)]


def _after(index: pd.DatetimeIndex, flags, onset: pd.Timestamp) -> pd.Timestamp | None:
    """Перший момент спрацювання захисту — не раніше початку деградації.

    Шукати по всьому ряду не можна: об'єкт і без несправності міг торкатися
    порога (на синтетичному ряді температура перетинала межу дерейтингу ще до
    внесення), і тоді «запас часу» виходив відʼємним без жодної причини.
    """
    hit = index[np.asarray(flags, dtype=bool) & (index >= onset)]
    return hit[0] if len(hit) else None


def _knee(soc: np.ndarray, strength: float = 4.0) -> np.ndarray:
    """Підсилення розходження слабкої комірки на низькому заряді.

    Слабка комірка не просідає рівно: у середині діапазону LiFePO4 крива пласка,
    і різниця з рештою пакета складає міліволти, а в коліні — під кінець розряду
    — вона обвалюється. Рівномірне зміщення цього не описує й дає несправність,
    яка не доводить до захисту ніколи, хоча в житті доводить саме на глибокому
    розряді: «батарея вмерла раніше, ніж обіцяв відсоток».
    """
    depth = np.clip((60.0 - np.asarray(soc, dtype=float)) / 60.0, 0.0, 1.0)
    return 1.0 + strength * depth


def cell_imbalance(frame: pd.DataFrame, cell: int = 3, mv_per_day: float = 40.0,
                   onset_fraction: float = 0.25, onset: pd.Timestamp | None = None) -> Injection:
    """Одна комірка втрачає ємність і просідає дужче за решту.

    Падає й напруга пакета — інакше відновлення невидимої комірки різницею
    з'їло б усю несправність і показало б хибний дефект не там, де він є.
    """
    out = frame.copy()
    onset = _onset_at(out.index, onset_fraction, onset)
    drop = _ramp(out.index, onset, mv_per_day / 1000) * _knee(out["soc"].to_numpy())

    cells, trip = [], None
    for stamp, row_cells, shift in zip(out.index, out["cells"], drop):
        values = list(row_cells)
        if len(values) > cell:
            values[cell] = values[cell] - shift
            if trip is None and stamp >= onset and values[cell] <= CELL_UNDER_V:
                trip = stamp
        cells.append(values)
    out["cells"] = cells
    for column in ("bms_voltage", "battery_v"):
        out[column] = out[column] - drop
    return Injection("cell_imbalance",
                     f"комірка №{cell + 1} просідає на {mv_per_day:.0f} мВ/добу",
                     out, onset, trip, True)


def hidden_cell_imbalance(frame: pd.DataFrame, mv_per_day: float = 40.0,
                          onset_fraction: float = 0.25, onset: pd.Timestamp | None = None) -> Injection:
    """Просідає саме невидима, шістнадцята комірка.

    Інвертор віддає лише 15 слотів, тож пряме спостереження недоступне: напруга
    пакета падає, а всі видимі комірки лишаються здоровими. Якщо детектор не
    відновлює шістнадцяту різницею, ця несправність для нього не існує.
    """
    out = frame.copy()
    onset = _onset_at(out.index, onset_fraction, onset)
    drop = _ramp(out.index, onset, mv_per_day / 1000) * _knee(out["soc"].to_numpy())
    for column in ("bms_voltage", "battery_v"):
        out[column] = out[column] - drop

    visible = out["cells"].apply(lambda c: float(np.sum(c)) if len(c) == VISIBLE_CELLS else np.nan)
    hidden = out["bms_voltage"] - visible
    trip = _after(out.index, (hidden <= CELL_UNDER_V).fillna(False), onset)
    return Injection("hidden_cell_imbalance",
                     f"невидима 16-та комірка просідає на {mv_per_day:.0f} мВ/добу",
                     out, onset, trip, True)


def resistance_rise(frame: pd.DataFrame, mohm_per_day: float = 12.0,
                    onset_fraction: float = 0.2, onset: pd.Timestamp | None = None) -> Injection:
    """Внутрішній опір росте: під навантаженням напруга просідає дужче.

    Спрацювання — коли просадка доводить шину до нижнього порогу інвертора,
    хоча заряду за SOC ще вдосталь: дім гасне «при повній батареї».
    """
    out = frame.copy()
    onset = _onset_at(out.index, onset_fraction, onset)
    extra = _ramp(out.index, onset, mohm_per_day / 1000)
    current = (out["battery_w"] / out["battery_v"].replace(0, np.nan)).fillna(0.0)
    # Просадка з'являється лише під розрядом: при заряді зростання опору
    # навпаки підіймає напругу на клемах, і до відсічки воно не веде.
    sag = np.where(current > 0, current * extra, 0.0)
    out["battery_v"] = out["battery_v"] - sag
    out["bms_voltage"] = out["bms_voltage"] - sag
    # Опір розподілений по пакету, тож просідають усі комірки приблизно
    # однаково. Якщо відняти просадку лише від напруги пакета, усю її вбере
    # відновлена шістнадцята комірка — і детектор розбалансу спіймає
    # несправність, якої немає, замість тієї, яка є.
    per_cell = sag / PACK_CELLS
    out["cells"] = [
        [v - shift for v in cells]
        for cells, shift in zip(out["cells"], per_cell)
    ]

    healthy_soc = out["soc"] > 25
    trip = _after(out.index, (out["battery_v"] <= PACK_UNDER_V) & healthy_soc, onset)
    return Injection("resistance_rise",
                     f"внутрішній опір росте на {mohm_per_day:.0f} мОм/добу",
                     out, onset, trip, True)


def overheating(frame: pd.DataFrame, c_per_day: float = 12.0,
                onset_fraction: float = 0.2, onset: pd.Timestamp | None = None) -> Injection:
    """Погіршується охолодження: інвертор гріється дужче за звичне.

    Спрацювання — поріг дерейтингу, коли інвертор починає обрізати потужність.
    """
    out = frame.copy()
    onset = _onset_at(out.index, onset_fraction, onset)
    rise = _ramp(out.index, onset, c_per_day)
    out["inverter_temp"] = out["inverter_temp"] + rise
    trip = _after(out.index, out["inverter_temp"] >= DERATING_C, onset)
    return Injection("overheating", f"перегрів: +{c_per_day:.0f} °C/добу",
                     out, onset, trip, True)


def capacity_fade(frame: pd.DataFrame, pct_per_day: float = 1.5,
                  onset_fraction: float = 0.2, onset: pd.Timestamp | None = None) -> Injection:
    """Ємність тане: той самий відбір знімає більше відсотків заряду.

    Спрацювання — коли SOC доходить до відсічки там, де на здоровій батареї
    лишався б запас: саме це власник побачить як «вимкнулось раніше».
    """
    out = frame.copy()
    onset = _onset_at(out.index, onset_fraction, onset)
    factor = 1.0 + _ramp(out.index, onset, pct_per_day / 100)
    soc = out["soc"].to_numpy(dtype=float)
    # Прискорюємо саме спадання: заряд лишається як був, інакше вийшла б
    # не втрата ємності, а зміщення всієї шкали.
    delta = np.diff(soc, prepend=soc[0])
    scaled = np.where(delta < 0, delta * factor, delta)
    # На повному заряді BMS перекалібровує відсоток, тож дрейф там обнуляється:
    # сіла батарея чи ні, заряджена до повної вона показує 100 %. Без цього
    # скидання SOC повільно з'їжджає вниз і робить штучні плато, на які
    # спрацьовує детектор застиглого датчика — не та несправність.
    full = soc >= 99.0
    faded = np.empty_like(soc)
    level = soc[0]
    for i in range(len(soc)):
        level = 100.0 if full[i] else level + scaled[i]
        faded[i] = level
    out["soc"] = np.clip(faded, 0, 100)
    trip = _after(out.index, (out["soc"] <= 10) & (frame["soc"].to_numpy() > 25), onset)
    return Injection("capacity_fade", f"ємність тане на {pct_per_day:.1f} %/добу",
                     out, onset, trip, True)


def string_loss(frame: pd.DataFrame, string: int = 1, decay_days: float = 2.0,
                onset_fraction: float = 0.3, onset: pd.Timestamp | None = None) -> Injection:
    """Один стрінг PV помирає: діод, розʼєм або затінення частини масиву.

    Захисту тут немає — інвертор працюватиме далі, просто з половини масиву.
    Тому метрика для цієї несправності одна: чи помітили.
    """
    out = frame.copy()
    onset = _onset_at(out.index, onset_fraction, onset)
    column = f"pv{string}_power"
    fade = np.clip(1.0 - _ramp(out.index, onset, 1.0 / max(decay_days, 1e-6)), 0.0, 1.0)
    out[column] = out[column] * fade
    out["pv_w"] = out["pv1_power"].fillna(0) + out["pv2_power"].fillna(0)
    return Injection("string_loss", f"стрінг {string} гасне за {decay_days:.0f} добу(и)",
                     out, onset, None, False)


def stuck_sensor(frame: pd.DataFrame, field: str = "soc",
                 onset_fraction: float = 0.4, onset: pd.Timestamp | None = None) -> Injection:
    """Датчик застигає: значення перестає змінюватись, виглядаючи здоровим.

    Найнебезпечніша з усіх для керування: план рахується на числі, якого вже
    немає. Захисту не існує — інвертор не знає, що датчик збрехав.
    """
    out = frame.copy()
    onset = _onset_at(out.index, onset_fraction, onset)
    frozen = out.loc[out.index >= onset, field]
    if len(frozen):
        out.loc[out.index >= onset, field] = float(frozen.iloc[0])
    return Injection("stuck_sensor", f"датчик «{field}» застиг", out, onset, None, False)


def with_synthetic_pv(frame: pd.DataFrame, site, pv, mppt_efficiency: float,
                      clear_sky_index: float = 0.7) -> pd.DataFrame:
    """Домальовує до телеметрії генерацію двох стрінгів.

    На пілоті панелей немає, тож `pv1_power` і `pv2_power` чесно нульові — і
    детектор асиметрії стрінгів перевіряти нема на чому. Щоб перевірка була
    змістовною, генерація рахується тією самою моделлю, що й прогноз, і ділиться
    навпіл між двома входами. Решти балансу це не стосується: детектор дивиться
    лише на співвідношення двох входів, і саме його ми й перевіряємо.
    """
    from hems.twin.solar import clear_sky_ghi, pv_dc_from_ghi

    out = frame.copy()
    index = pd.DatetimeIndex(out.index)
    ghi = clear_sky_ghi(index, site).to_numpy() * clear_sky_index
    temp = out["bms_temp"].fillna(20.0).to_numpy(dtype=float)
    total_kw = pv_dc_from_ghi(index, ghi, temp, site, pv, mppt_efficiency).to_numpy()
    half_w = total_kw * 1000 / 2
    out["pv1_power"] = half_w
    out["pv2_power"] = half_w
    # Напруга стрінга під навантаженням приблизно стала; важливо лише те, що
    # вона однакова на обох входах — інакше детектор правильно вважає, що MPPT
    # працює в різних точках, і порівнювати потужності не має права.
    live = half_w > 1
    out["pv1_voltage"] = np.where(live, 320.0, 0.0)
    out["pv2_voltage"] = np.where(live, 320.0, 0.0)
    out["pv_w"] = half_w * 2
    return out


# Повний набір для оцінки KPI 4. Швидкості навмисно різні: від помітної за
# кілька годин до повільної, що визріває тиждень.
CATALOGUE: dict[str, Callable[..., Injection]] = {
    "cell_imbalance_fast": lambda f, o=None: cell_imbalance(f, cell=3, mv_per_day=60.0, onset=o),
    "cell_imbalance_slow": lambda f, o=None: cell_imbalance(f, cell=9, mv_per_day=18.0, onset=o),
    "hidden_cell": lambda f, o=None: hidden_cell_imbalance(f, mv_per_day=35.0, onset=o),
    "resistance_rise": lambda f, o=None: resistance_rise(f, mohm_per_day=15.0, onset=o),
    "resistance_rise_slow": lambda f, o=None: resistance_rise(f, mohm_per_day=6.0, onset=o),
    "overheating": lambda f, o=None: overheating(f, c_per_day=14.0, onset=o),
    "capacity_fade": lambda f, o=None: capacity_fade(f, pct_per_day=2.0, onset=o),
    "string_loss": lambda f, o=None: string_loss(f, string=1, decay_days=2.0, onset=o),
    "stuck_soc": lambda f, o=None: stuck_sensor(f, field="soc", onset=o),
}
