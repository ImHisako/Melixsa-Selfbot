"""Configurazione MTProxy condivisa da terminale, login e sessione desktop."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from io import BytesIO
from ipaddress import ip_address
import os
from pathlib import Path
import re
import secrets
import time

from pyrogram import raw
from pyrogram.connection import Connection, MTProxy
from pyrogram.connection.proxy import normalize_proxy
from pyrogram.crypto import rsa
from pyrogram.raw.core import Bytes, Int, Int128, Long, Vector
from pyrogram.session import Auth
from pyrogram.storage.sqlite_storage import PROD

from . import config_tools

PROBE_TIMEOUT = 8
PROBE_DC = 2


def managed_by_environment() -> bool:
    return any(key in os.environ for key in config_tools.MTPROXY_KEYS)


def _hostname(value: str) -> str:
    host = value.strip()
    if host.startswith("[") and host.endswith("]") and ":" in host:
        host = host[1:-1]
    if "%" not in host:
        try:
            return str(ip_address(host))
        except ValueError:
            pass
    labels = host.rstrip(".").split(".")
    if (len(host) > 253 or host.endswith("..") or re.fullmatch(r"[0-9.]+", host)
            or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                       for label in labels)):
        raise ValueError("Inserisci un indirizzo IP o un nome server MTProxy valido.")
    return host


@dataclass(frozen=True)
class ProxyConfig:
    enabled: bool
    host: str
    port: int
    secret: str = field(repr=False)

    def proxy(self) -> MTProxy | None:
        if not self.enabled:
            return None
        host = _hostname(self.host)
        if not 1 <= self.port <= 65535:
            raise ValueError("La porta MTProxy deve essere compresa tra 1 e 65535.")
        try:
            if not re.fullmatch(r"[a-zA-Z0-9_+/=-]{1,400}", self.secret):
                raise ValueError
            return normalize_proxy({"scheme": "mtproxy", "hostname": host,
                                    "port": self.port, "secret": self.secret})
        except ValueError:
            # Kurigram può includere il valore ricevuto nel messaggio di errore.
            raise ValueError("Chiave segreta MTProxy non valida.") from None


def load(path: Path) -> ProxyConfig:
    saved = config_tools.read_values(path.read_text(encoding="utf-8-sig")) if path.exists() else {}

    def value(key: str) -> str:
        return os.environ.get(key, saved.get(key, "")).strip()

    enabled = value("MTPROXY_ENABLED").lower()
    host = value("MTPROXY_HOST")
    port = value("MTPROXY_PORT") or "443"
    secret = value("MTPROXY_SECRET")
    if enabled not in {"", "0", "1", "true", "false", "on", "off"}:
        raise ValueError("Imposta MTPROXY_ENABLED a 0 oppure 1.")
    active = enabled in {"1", "true", "on"} if enabled else bool(host or secret)
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        if active:
            raise ValueError("La porta MTProxy deve essere compresa tra 1 e 65535.")
        port = "443"
    return ProxyConfig(active, host, int(port), secret)


def snapshot(path: Path) -> dict:
    managed = managed_by_environment()
    try:
        config = load(path)
        proxy = config.proxy()
    except (ValueError, OSError):
        return {"enabled": True, "host": "", "port": 443, "has_secret": False,
                "managed": managed, "invalid": True}
    # Never echo an unvalidated URL pasted into the host field, even when disabled.
    try:
        host = proxy.hostname if proxy else _hostname(config.host)
    except ValueError:
        host = ""
    return {"enabled": config.enabled, "host": host, "port": config.port,
            "has_secret": bool(config.secret), "managed": managed, "invalid": False}


def _form_config(original: str, values: dict) -> ProxyConfig | None:
    if managed_by_environment():
        raise ValueError("MTProxy è gestito dalle variabili di ambiente del sistema.")
    if (not isinstance(values, dict) or type(values.get("enabled")) is not bool
            or set(values) - {"enabled", "host", "port", "secret"}):
        raise ValueError("Configurazione MTProxy non valida.")
    if not values["enabled"]:
        return None
    host, port, secret = values.get("host"), values.get("port"), values.get("secret", "")
    if not isinstance(host, str) or type(port) is not int or not isinstance(secret, str):
        raise ValueError("Configurazione MTProxy non valida.")
    secret = secret.strip() or config_tools.read_values(original).get("MTPROXY_SECRET", "")
    return ProxyConfig(True, host, port, secret)


def save(path: Path, values: dict) -> None:
    original = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    config = _form_config(original, values)
    if config is None:
        config_tools.save_credentials(path, original, {"MTPROXY_ENABLED": "0"})
        return
    proxy = config.proxy()
    config_tools.save_credentials(path, original, {
        "MTPROXY_ENABLED": "1", "MTPROXY_HOST": proxy.hostname,
        "MTPROXY_PORT": str(proxy.port), "MTPROXY_SECRET": config.secret,
    })


async def _round_trip(connection: Connection) -> int:
    await connection.connect()
    # Primo scambio MTProto senza creare una chiave di autorizzazione o una sessione.
    nonce = int.from_bytes(secrets.token_bytes(16), "little", signed=True)
    request = Auth.pack(raw.functions.ReqPqMulti(nonce=nonce), server_time=time.time())
    start = time.perf_counter()
    await connection.send(request)
    packet = await connection.recv()
    elapsed = time.perf_counter() - start
    if not packet or packet[:8] != bytes(8) or len(packet) > 4096:
        raise ValueError
    # Il trasporto padded può aggiungere byte dopo il corpo MTProto.
    size = int.from_bytes(packet[16:20], "little")
    if not 0 < size <= len(packet) - 20:
        raise ValueError
    body = BytesIO(packet[20:20 + size])
    if Int.read(body, signed=False) != raw.types.ResPQ.ID or Int128.read(body) != nonce:
        raise ValueError
    Int128.read(body)  # server_nonce
    if not Bytes.read(body) or Int.read(body) != Vector.ID:
        raise ValueError
    # Verifica la lunghezza prima di iterare sul conteggio dichiarato dal server.
    count = Int.read(body)
    if count <= 0 or count * Long.SIZE != size - body.tell():
        raise ValueError
    if not any(Long.read(body) in rsa.server_public_keys for _ in range(count)):
        raise ValueError
    return max(1, round(elapsed * 1000))


async def test_proxy(path: Path, values: dict) -> int:
    if values:
        original = path.read_text(encoding="utf-8-sig") if path.exists() else ""
        config = _form_config(original, values)
    else:
        config = load(path)
    proxy = config.proxy() if config else None
    if proxy is None:
        raise ValueError("Attiva MTProxy prima di eseguire il test.")

    connection = Connection(dc_id=PROBE_DC, server_address=PROD[PROBE_DC], port=443,
                            test_mode=False, proxy=proxy)
    try:
        return await asyncio.wait_for(_round_trip(connection), PROBE_TIMEOUT)
    except asyncio.TimeoutError:
        raise ValueError("Test scaduto. Il proxy non ha risposto in tempo.") from None
    except OSError:
        raise ValueError("Proxy non raggiungibile. Controlla il server e la porta.") from None
    except Exception:
        # Le eccezioni del trasporto e del parser possono includere dati del proxy.
        raise ValueError("Risposta MTProxy non valida. Controlla il server e la chiave.") from None
    finally:
        await connection.close()
