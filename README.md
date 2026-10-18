# HEMS — керування гібридною мікромережею домогосподарства

Магістерська робота: «Розробка інтелектуальної системи динамічної оптимізації енергоспоживання та предиктивного моніторингу гібридних мікромереж домогосподарств».

Обладнання пілоту: інвертор Growatt SPF 6000 ES Plus, АКБ Dyness DL5.0C. План і дедлайни — [docs/PLAN.md](docs/PLAN.md).

## Структура

```
backend/            Python: цифровий двійник, оптимізатор, зв'язок з інвертором
  config/site.yaml  параметри об'єкта, обладнання, тарифу
  src/hems/
    devices/        карта регістрів Growatt SPF, Modbus-клієнт, утиліта probe
    twin/           модель СЕС, навантаження, відключень, інвертора й АКБ
    optimizer/      MILP-планувальник режимів інвертора
docs/               план, дошка завдань (CSV)
tools/              допоміжні скрипти (імпорт дошки в Trello)
```

## Запуск на новому комп'ютері

Потрібні [git](https://git-scm.com/) і [uv](https://docs.astral.sh/uv/getting-started/installation/) (Python 3.12 uv встановить сам).

```powershell
git clone https://github.com/yuriiavr/hems-microgrid.git
cd hems-microgrid\backend
uv sync
uv run pytest
```

## Підключення до інвертора (лише читання)

Ноутбук підключається до порту **RS485** інвертора через адаптер USB-RS485:
контакт 1 (біло-оранжевий, T568B) → **B(−)**, контакт 2 (оранжевий) → **A(+)**.

```powershell
cd backend
uv run python -m hems.devices.probe --list          # які COM-порти бачить ноутбук
uv run python -m hems.devices.probe --port COM5     # телеметрія і поточні налаштування
```

Утиліта нічого не записує в інвертор. Сирий дамп регістрів зберігається в `backend/data/probe/`.
