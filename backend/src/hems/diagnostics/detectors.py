"""Детектори аномалій: відхилення від звичного поводження об'єкта (#22 плану).

KPI 4 вимагає трьох речей одночасно: повнота виявлення ≥ 90 %, не більше однієї
хибної тривоги на тиждень і попередження щонайменше за 24 години до спрацювання
захисту. Остання вимога й визначає підхід.

Порогові сигналізації для неї не годяться за побудовою: поріг спрацьовує тоді,
коли стан уже поганий — тобто із запасом у хвилини, не в добу. Тому кожен
детектор дивиться не на значення, а на **відхилення від базової лінії самого
об'єкта**: де в цього пакета звично стоїть розбіг комірок, який у нього опір,
як він звично гріється під навантаженням. Відхилення в кілька MAD від власної
норми з'являється задовго до порогу захисту.

Базова лінія знімається з перших діб запису — на новому об'єкті це період
пусконалагодження, і припущення «спочатку обладнання здорове» тут явне, а не
приховане.

Проти хибних тривог працюють дві речі: згладжування (одиничний викид ще не
подія) і витримка — тривога підіймається лише коли відхилення тримається
`persist` проб підряд. Та сама логіка, що в захисті по напрузі: гістерезис
дешевший за хибне спрацювання.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

MAD_TO_SIGMA = 1.4826  # для нормального розподілу MAD × це ≈ σ


@dataclass(frozen=True)
class Alarm:
    detector: str
    at: pd.Timestamp
    severity: float
    message: str
    value: float

    def as_dict(self) -> dict:
        return {
            "detector": self.detector,
            "at": self.at.isoformat(timespec="minutes"),
            "severity": round(self.severity, 2),
            "value": round(self.value, 4),
            "message": self.message,
        }


@dataclass(frozen=True)
class Rule:
    """Правило для однієї ознаки."""

    name: str
    column: str
    # +1 — тривога на зростанні ознаки, −1 — на спаданні.
    direction: int
    message: str
    # Коротка назва ознаки для інтерфейсу: «розбаланс комірок» мусить читатися
    # й тоді, коли тривоги немає і показувати нічого, крім самого детектора.
    title: str = ""
    # Поріг у MAD від базової лінії. Високий — бо хибна тривога коштує довіри:
    # власник, який раз побачив тривогу «ні про що», наступну проігнорує.
    threshold: float = 6.0
    # Скільком згладженим пробам підряд треба перевищити поріг.
    persist: int = 20
    # Вікно згладжування. Для щільних ознак — часове; для розріджених задається
    # кількістю проб, бо часове вікно там не набирає статистики: при півтора
    # вікна на добу в «24h» не вміщається навіть трьох значень, і згладжена
    # крива лишається порожньою.
    smooth: str = "60min"
    smooth_samples: int = 3
    # Для ознак, де базова лінія не має сенсу (застиглий датчик — це подія,
    # а не відхилення): тривога, коли значення просто перевищило межу.
    absolute: float | None = None
    # Мінімальний розкид базової лінії: не дає нулевому MAD зробити
    # нескінченну чутливість на ознаці, що в нормі стоїть як укопана.
    floor: float = 0.0
    # Те саме, але часткою від самої базової лінії: для розрідженої й шумної
    # ознаки (опір, ємність) шум множинний, і стала межа або глушить детектор,
    # або не тримає його зовсім.
    rel_floor: float = 0.0
    # Розріджені ознаки — опір і ємність. Вони рахуються по вікнах у кілька
    # годин, а потім розтягуються на сітку телеметрії; якщо вважати ці копії
    # окремими пробами, MAD базової лінії почне описувати тривалість кожного
    # значення, а не розкид оцінки, і будь-яка зміна стане «відхиленням на
    # десятки сигм». Тому такі ознаки зводяться до самих вікон.
    sparse: bool = False
    # Скільком пробам базової лінії треба набратися. Для розріджених ознак
    # вікон за перші доби буває кілька, і вимагати десяток означає не мати
    # детектора взагалі.
    min_samples: int = 10
    # Ознаки, що законно залежать від заряду: напруга комірок у коліні кривої
    # LiFePO4 просідає й на здоровому пакеті. Порівнювати їх можна лише в
    # однаковому стані, тому базова лінія знімається окремо на кожну смугу SOC —
    # так само, як поправка СЕС знімається окремо на кожну комірку неба.
    by_soc: bool = False


RULES: tuple[Rule, ...] = (
    Rule("cell_spread", "cell_spread", +1,
         "розбіг напруг комірок росте — одна з них втрачає ємність",
         title="Розбаланс комірок",
         threshold=6.0, persist=20, floor=0.002, by_soc=True),
    # Окремого правила на найнижчу напругу комірки тут свідомо немає. Воно
    # дублює розбіг (будь-який розбаланс видно обома) і водночас реагує на
    # пускові струми: при вмиканні чайника просідає весь пакет, і найслабша
    # комірка разом із ним. На синтетичному ряді з побутовими пусками це давало
    # хибну тривогу, не додаючи жодного виявлення.
    Rule("resistance", "resistance_ohm", +1,
         "внутрішній опір пакета росте — старіння або поганий контакт",
         title="Внутрішній опір пакета",
         threshold=6.0, persist=2, smooth="12h", floor=0.004, rel_floor=0.15,
         sparse=True, min_samples=4),
    Rule("capacity", "soc_per_kwh", +1,
         "та сама кВт·год знімає більше заряду — ємність тане",
         title="Ємність батареї",
         threshold=6.0, persist=2, smooth="24h", floor=0.5, rel_floor=0.03,
         sparse=True, min_samples=4),
    Rule("thermal", "thermal_residual", +1,
         "інвертор гріється дужче, ніж звично під таким навантаженням",
         title="Нагрів інвертора",
         threshold=7.0, persist=15, floor=1.0),
    Rule("string", "string_asymmetry", +1,
         "стрінги PV розійшлися за потужністю — ймовірно загинув один",
         title="Стрінги панелей",
         threshold=5.0, persist=10, floor=0.03),
    Rule("stuck", "stuck_soc", +1,
         "датчик заряду застиг — керування спирається на старе число",
         title="Датчик заряду",
         absolute=60.0, persist=1),
)

# Смуга заряду для SOC-залежних ознак, %.
SOC_BAND = 10.0
MIN_BAND_SAMPLES = 20


@dataclass(frozen=True)
class Baseline:
    median: float
    scale: float
    samples: int


def changes_only(series: pd.Series) -> pd.Series:
    """Лише ті проби, де значення змінилося — для розріджених ознак."""
    data = series.dropna()
    if data.empty:
        return data
    return data.loc[data.diff().fillna(1.0) != 0]


def baseline_of(series: pd.Series, until: pd.Timestamp, floor: float = 0.0,
                min_samples: int = 10) -> Baseline | None:
    """Норма ознаки за перші доби запису."""
    head = series.loc[:until].dropna()
    if len(head) < min_samples:
        return None
    median = float(head.median())
    mad = float(np.median(np.abs(head.to_numpy() - median)))
    return Baseline(median, max(mad * MAD_TO_SIGMA, floor), len(head))


def _first_run(flags: pd.Series, persist: int) -> pd.Timestamp | None:
    """Початок першої серії з `persist` підряд піднятих прапорців.

    Проби без значення просто не враховуються. Трактувати пропуск як «тривоги
    немає» не можна: ознака буває розрідженою (опір), а модель нагріву не має
    коефіцієнтів для режиму, якого не було в чистому періоді. Такі діри рвали
    витримку, і детектор перегріву спрацьовував аж через 11 діб — коли захист
    давно вже відпрацював.
    """
    valid = flags.dropna()
    if valid.empty:
        return None
    values = valid.to_numpy(dtype=bool)
    run = 0
    for i, flag in enumerate(values):
        run = run + 1 if flag else 0
        if run >= persist:
            return valid.index[i - persist + 1]
    return None


def _scale(base_median: float, mad_scale: float, rule: Rule) -> float:
    return max(mad_scale, rule.floor, abs(base_median) * rule.rel_floor)


def _smoothed(series: pd.Series, rule: Rule) -> pd.Series:
    if rule.sparse:
        return series.rolling(rule.smooth_samples, min_periods=1).median()
    return series.rolling(rule.smooth, min_periods=3).median()


def _severity_flat(series: pd.Series, until: pd.Timestamp, rule: Rule) -> pd.Series | None:
    base = baseline_of(series, until, rule.floor, rule.min_samples)
    if base is None:
        return None
    scale = _scale(base.median, base.scale, rule)
    if scale <= 0:
        return None
    return (_smoothed(series, rule) - base.median) / scale * rule.direction


def _severity_by_soc(series: pd.Series, soc: pd.Series, until: pd.Timestamp,
                     rule: Rule) -> pd.Series | None:
    """Відхилення в межах власної смуги заряду.

    Без цього детектор ловить глибокий розряд замість несправності: у коліні
    кривої LiFePO4 і розбіг комірок, і найнижча напруга законно гірші, а на
    пілоті перші доби запису глибоких розрядів могли й не містити.
    """
    bands = (soc // SOC_BAND).rename("band")
    smooth = _smoothed(series, rule)
    head = pd.DataFrame({"v": series, "band": bands}).loc[:until].dropna()
    if head.empty:
        return None

    stats: dict[float, tuple[float, float]] = {}
    for band, chunk in head.groupby("band"):
        if len(chunk) < MIN_BAND_SAMPLES:
            continue
        median = float(chunk["v"].median())
        mad = float(np.median(np.abs(chunk["v"].to_numpy() - median)))
        stats[float(band)] = (median, _scale(median, mad * MAD_TO_SIGMA, rule))
    if not stats:
        return None

    # Смуги, яких у період спостереження не було, зводимо до найближчої відомої:
    # інакше перший глибокий розряд лишився б без норми й дав хибну тривогу.
    known = np.array(sorted(stats))
    band_values = bands.to_numpy(dtype="float64")
    nearest = known[np.argmin(np.abs(band_values[:, None] - known[None, :]), axis=1)]
    medians = np.array([stats[b][0] for b in nearest])
    scales = np.array([stats[b][1] for b in nearest])
    return pd.Series((smooth.to_numpy() - medians) / scales * rule.direction,
                     index=series.index)


def _baseline_until(series: pd.Series, rule: Rule, default: pd.Timestamp) -> pd.Timestamp | None:
    """До якого моменту збирати норму.

    Для щільних ознак це фіксований строк. Для розріджених — доки не набереться
    `min_samples` вікон: опір на цьому пілоті дає приблизно півтора вікна на
    добу, тож за дві доби їх два, і будувати на них норму означає отримати
    випадковий масштаб. Детектор, який чесно каже «історії ще мало», корисніший
    за той, що спрацьовує на шумі.
    """
    if not rule.sparse:
        return default
    if len(series) < rule.min_samples:
        return None
    return max(default, series.index[rule.min_samples - 1])


def readiness(signals: pd.DataFrame, baseline_h: float = 48.0,
              rules: tuple[Rule, ...] = RULES) -> dict[str, bool]:
    """Чи набрав кожен детектор історії, щоб узагалі працювати.

    Відрізняє «несправність пропущено» від «детектор ще не відкалібрований» —
    для оцінки KPI 4 це різні речі, і змішувати їх означало б завищити
    результат або занизити його без причини.
    """
    if signals.empty:
        return {rule.name: False for rule in rules}
    default = signals.index[0] + pd.Timedelta(hours=baseline_h)
    out: dict[str, bool] = {}
    for rule in rules:
        if rule.column not in signals:
            out[rule.name] = False
            continue
        if rule.absolute is not None:
            out[rule.name] = True
            continue
        series = signals[rule.column].astype("float64")
        if rule.sparse:
            series = changes_only(series)
        until = _baseline_until(series, rule, default)
        out[rule.name] = until is not None and until < signals.index[-1] and (
            baseline_of(series, until, rule.floor, rule.min_samples) is not None)
    return out


def detect(signals: pd.DataFrame, baseline_h: float = 48.0,
           rules: tuple[Rule, ...] = RULES) -> list[Alarm]:
    """Тривоги за всіма правилами. Повертає першу тривогу кожного детектора.

    Одна тривога на детектор, а не потік: власнику потрібен факт «з батареєю
    щось не так, ось що саме», а не сотня однакових рядків. Повторна тривога
    того самого детектора нової інформації не несе.
    """
    if signals.empty:
        return []
    until = signals.index[0] + pd.Timedelta(hours=baseline_h)
    soc = signals["soc"].astype("float64") if "soc" in signals else None
    alarms: list[Alarm] = []

    for rule in rules:
        if rule.column not in signals:
            continue
        series = signals[rule.column].astype("float64")

        if rule.absolute is not None:
            flags = (series >= rule.absolute).where(series.notna())
            at = _first_run(flags, rule.persist)
            if at is not None:
                alarms.append(Alarm(rule.name, at, float(series.loc[at] / rule.absolute),
                                    rule.message, float(series.loc[at])))
            continue

        if rule.sparse:
            series = changes_only(series)
        cutoff = _baseline_until(series, rule, until)
        if cutoff is None:
            continue  # історії ще мало — детектор чесно молчить
        if rule.by_soc and soc is not None:
            severity = _severity_by_soc(series, soc.reindex(series.index), cutoff, rule)
        else:
            severity = _severity_flat(series, cutoff, rule)
        if severity is None:
            continue

        # Базову лінію з порівняння виключаємо: вона за визначенням на нулі,
        # і тривога на ній означала б, що детектор спіймав власну норму.
        severity = severity.loc[severity.index > cutoff]
        flags = (severity >= rule.threshold).where(severity.notna())
        at = _first_run(flags, rule.persist)
        if at is not None:
            value = series.loc[at]
            alarms.append(Alarm(rule.name, at, float(severity.loc[at]), rule.message,
                                float(value) if np.isfinite(value) else float("nan")))

    return sorted(alarms, key=lambda a: a.at)
