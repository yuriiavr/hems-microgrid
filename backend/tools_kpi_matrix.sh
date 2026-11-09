#!/usr/bin/env bash
# Матриця 90-добових прогонів для KPI 1–3 (завдання #15 плану).
#
# Зима й літо × чотири тарифи — це те, що вимагає план. Однозонний (flat) тут
# не для повноти: це фактичний облік пілоту, і саме він показує, що без зонного
# тарифу виграшу структурно немає, а агент на ньому не чіпає батарею взагалі.
# Ті самі сценарії з СЕС додані, щоб було видно, чи досяжна цільова економія
# 15 % без панелей: на пілоті їх немає, і єдиним важелем лишається тариф.
#
#   ./tools_kpi_matrix.sh [тека_результатів] [паралельних_процесів]

set -u
cd "$(dirname "$0")"

OUT="${1:-results/kpi90}"
JOBS="${2:-4}"
mkdir -p "$OUT"

run_one() {
  local season="$1" start="$2" tariff="$3" pv="$4"   # pv: "pv" або "nopv"
  local name="${season}-${tariff}"
  local args=(--days 90 --start "$start" --tariff "$tariff")
  if [ "$pv" = "pv" ]; then
    name="$name-pv"
    args+=(--pv)
  fi
  args+=(--json "$OUT/$name.json")
  echo "▶ $name"
  if uv run hems-experiment "${args[@]}" > "$OUT/$name.log" 2>&1; then
    echo "✓ $name"
  else
    echo "✗ $name — див. $OUT/$name.log"
  fi
}
export -f run_one
export OUT

for season_start in "zyma:2026-12-01" "lito:2026-06-01"; do
  for tariff in flat two_zone three_zone dynamic; do
    for pv in nopv pv; do
      echo "${season_start%%:*} ${season_start##*:} $tariff $pv"
    done
  done
done | xargs -P "$JOBS" -L1 bash -c 'run_one "$@"' _

echo "── готово ──"
ls -la "$OUT"/*.json 2>/dev/null | wc -l | xargs printf "файлів результатів: %s\n"
