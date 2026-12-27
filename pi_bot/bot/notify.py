"""Telegram-Benachrichtigung. Ohne TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID wird nur ins Log geschrieben."""
from __future__ import annotations

import json
import logging
import os
import urllib.request

log = logging.getLogger("bot")


def send(text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat = os.getenv("TELEGRAM_CHAT_ID")
    log.info("NOTIFY: %s", text.replace("\n", " | "))
    if not token or not chat:
        return False
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps({"chat_id": chat, "text": text[:3900]}).encode(),
            headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10).read()
        return True
    except Exception as e:  # Benachrichtigung darf den Bot nie stoppen
        log.warning("Telegram fehlgeschlagen: %s", e)
        return False


def ping() -> bool:
    """Totmann-Alarm: ruft HEARTBEAT_URL (z. B. healthchecks.io, kostenlos) bei jedem erfolgreichen Durchlauf auf.
    Bleibt der Ping aus (Strom weg, Router tot, Bot abgestuerzt), alarmiert der Dienst per Mail/Telegram."""
    url = os.getenv("HEARTBEAT_URL")
    if not url:
        return False
    try:
        urllib.request.urlopen(url, timeout=5).read()
        return True
    except Exception as e:
        log.warning("Heartbeat-Ping fehlgeschlagen: %s", e)
        return False
