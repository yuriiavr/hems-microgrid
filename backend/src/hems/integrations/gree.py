"""Кондиціонери Gree / Cooper&Hunter: локальне керування по UDP, без хмари.

Протокол відтворено за робочим драйвером із проєкту `my-home`: UDP 7000, JSON,
шифрування AES — старі прошивки ECB, нові (2022+) GCM.

Важливо: знайдені скануванням пристрої НЕ додаються самі. У щільній забудові
в ефірі відповідають і сусідські кондиціонери — на пілоті їх виявилось троє, —
а помилково вимкнути чужий під час відключення неприпустимо. Керуємо лише тим,
що власник додав явно, за MAC.
"""

from __future__ import annotations

import base64
import json
import socket
from dataclasses import dataclass

from pydantic import BaseModel

from Crypto.Cipher import AES

PORT = 7000
ECB_KEY = b"a3K8Bx%2r8Y7#xDh"
GCM_KEY = b"{yxAHAY_Lm6pbC/<"
GCM_IV = bytes.fromhex("5440784449675a516c5e6313")
GCM_AAD = b"qualcomm-test"
TIMEOUT_S = 4.0

MODES = {0: "auto", 1: "cool", 2: "dry", 3: "fan", 4: "heat"}


class GreeError(RuntimeError):
    pass


# ── шифрування ───────────────────────────────────────────────────────
def enc_ecb(data: dict, key: bytes) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    pad = 16 - len(raw) % 16
    return base64.b64encode(AES.new(key, AES.MODE_ECB).encrypt(raw + bytes([pad]) * pad)).decode()


def dec_ecb(blob: str, key: bytes) -> dict:
    raw = AES.new(key, AES.MODE_ECB).decrypt(base64.b64decode(blob))
    return json.loads(raw[: -raw[-1]])


def enc_gcm(data: dict, key: bytes) -> tuple[str, str]:
    c = AES.new(key, AES.MODE_GCM, nonce=GCM_IV)
    c.update(GCM_AAD)
    enc, tag = c.encrypt_and_digest(json.dumps(data, separators=(",", ":")).encode())
    return base64.b64encode(enc).decode(), base64.b64encode(tag).decode()


def dec_gcm(blob: str, tag: str, key: bytes) -> dict:
    c = AES.new(key, AES.MODE_GCM, nonce=GCM_IV)
    c.update(GCM_AAD)
    return json.loads(c.decrypt_and_verify(base64.b64decode(blob), base64.b64decode(tag)))


def _udp(ip: str, payload: dict, timeout: float = TIMEOUT_S) -> dict:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(json.dumps(payload, separators=(",", ":")).encode(), (ip, PORT))
        data, addr = sock.recvfrom(65536)
        return json.loads(data.decode())
    except socket.timeout as e:
        raise GreeError(f"{ip} не відповів") from e
    finally:
        sock.close()


@dataclass(frozen=True)
class Found:
    ip: str
    mac: str


def scan(broadcast: str, timeout: float = 3.0) -> list[Found]:
    """Усі кондиціонери Gree в мережі. Лише перелік — нічого не додає."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(timeout)
    out: dict[str, Found] = {}
    try:
        sock.sendto(b'{"t":"scan"}', (broadcast, PORT))
        while True:
            try:
                data, addr = sock.recvfrom(65536)
            except socket.timeout:
                break
            if addr[0] in out:
                continue
            try:
                pack = dec_ecb(json.loads(data.decode())["pack"], ECB_KEY)
            except Exception:
                continue
            mac = (pack.get("cid") or pack.get("mac") or "").replace(":", "").lower()
            if mac:
                out[addr[0]] = Found(ip=addr[0], mac=mac)
    finally:
        sock.close()
    return sorted(out.values(), key=lambda f: f.ip)


def bind(ip: str, mac: str) -> tuple[str, str]:
    """Персональний ключ пристрою. Повертає (ключ, режим шифрування)."""
    inner = {"mac": mac, "t": "bind", "uid": 0}
    try:
        resp = _udp(ip, {"cid": "app", "i": 1, "pack": enc_ecb(inner, ECB_KEY),
                         "t": "pack", "tcid": mac, "uid": 0}, timeout=3.0)
        return dec_ecb(resp["pack"], ECB_KEY)["key"], "ecb"
    except (GreeError, KeyError, ValueError):
        pass
    pack, tag = enc_gcm(inner, GCM_KEY)
    resp = _udp(ip, {"cid": "app", "i": 1, "pack": pack, "tag": tag,
                     "t": "pack", "tcid": mac, "uid": 0}, timeout=5.0)
    return dec_gcm(resp["pack"], resp["tag"], GCM_KEY)["key"], "gcm"


class GreeAC:
    """Один кондиціонер. Для скидання навантаження потрібне тільки вмикання
    й вимикання, але стан читаємо повністю — він корисний на дашборді."""

    STATUS_COLS = ["Pow", "Mod", "SetTem", "WdSpd", "TemSen"]

    def __init__(self, ip: str, mac: str, key: str, enc_mode: str = "ecb"):
        self.ip, self.mac, self.enc_mode = ip, mac, enc_mode
        self.key = key.encode()

    def _packet(self, inner: dict) -> dict:
        if self.enc_mode == "gcm":
            pack, tag = enc_gcm(inner, self.key)
            msg = {"cid": "app", "i": 0, "pack": pack, "tag": tag,
                   "t": "pack", "tcid": self.mac, "uid": 0}
        else:
            msg = {"cid": "app", "i": 0, "pack": enc_ecb(inner, self.key),
                   "t": "pack", "tcid": self.mac, "uid": 0}
        resp = _udp(self.ip, msg)
        if self.enc_mode == "gcm":
            return dec_gcm(resp["pack"], resp["tag"], self.key)
        return dec_ecb(resp["pack"], self.key)

    def status(self) -> dict:
        resp = self._packet({"cols": self.STATUS_COLS, "mac": self.mac, "t": "status"})
        raw = dict(zip(resp["cols"], resp["dat"]))
        # TemSen приходить зі зсувом 40 °C — так у протоколі Gree
        room = raw.get("TemSen")
        return {
            "on": bool(raw.get("Pow")),
            "mode": MODES.get(raw.get("Mod"), "?"),
            "target_c": raw.get("SetTem"),
            "fan": raw.get("WdSpd"),
            "room_c": None if room is None else room - 40,
        }

    def set_power(self, on: bool) -> None:
        self._packet({"opt": ["Pow"], "p": [1 if on else 0], "t": "cmd"})

    def rediscover(self, broadcast: str) -> bool:
        """DHCP міг видати іншу адресу — шукаємо той самий MAC у мережі."""
        for found in scan(broadcast):
            if found.mac == self.mac:
                changed = found.ip != self.ip
                self.ip = found.ip
                return changed
        return False


class GreeDevice(BaseModel):
    """Доданий власником кондиціонер. Ключ отримується один раз при додаванні."""

    mac: str
    name: str
    ip: str
    key: str
    enc_mode: str = "ecb"

    @property
    def entity_id(self) -> str:
        """Єдиний простір імен із приладами Home Assistant."""
        return f"gree:{self.mac}"

    def client(self) -> GreeAC:
        return GreeAC(self.ip, self.mac, self.key, self.enc_mode)
