"""Перебір кодів протоколу BMS (програма 36 = holding 106) з перевіркою зв'язку.

    uv run python tools_find_bms_protocol.py          # L01..L25
    uv run python tools_find_bms_protocol.py 26 50    # інший діапазон

Пише тільки регістр 106. Зупиняється на першому коді, з яким зникає помилка BMS.
"""
import sys, time

# Рукостискання з BMS на пілоті тривало ~25 с. З коротшою паузою перебір бреше:
# зв'язок, піднятий попереднім кодом, зараховується наступному.
DWELL_S = 30
from hems.devices.spf_modbus import SPFModbusClient, READ_INPUT

lo = int(sys.argv[1]) if len(sys.argv) > 2 else 1
hi = int(sys.argv[2]) if len(sys.argv) > 2 else 25

found = None
with SPFModbusClient("/dev/growatt", 1) as c:
    for code in range(lo, hi + 1):
        c._throttle()
        try:
            c._inst.write_register(106, code, functioncode=6)
        except Exception as e:
            print(f"L{code:02d}: запис відхилено ({type(e).__name__})", flush=True)
            c._last_command = time.monotonic()
            continue
        c._last_command = time.monotonic()
        time.sleep(DWELL_S)
        inp, _ = c.read(0, 45, READ_INPUT)
        soc, err = inp.get(18), bool(inp.get(41, 0) & 0x4000)
        print(f"L{code:02d}: SOC={soc} %  U={inp.get(17,0)/100:.2f} В  "
              f"BMS-помилка={'Є' if err else 'НЕМАЄ'}", flush=True)
        if not err and soc:
            found = code
            break

print(f"\n>>> {'ПІДІЙШОВ КОД L%02d' % found if found else 'у цьому діапазоні збігу немає'}")
