"""Docker-Healthcheck: der Bot gilt als gesund, wenn sein Herzschlag nicht aelter als 10 Minuten ist."""
import sys
import time

from .db import DB
from .main import load_config

import os
cfg = load_config(os.getenv("BOT_CONFIG", "config.yaml"))
hb = DB(cfg["paths"]["db"]).kv_get("heartbeat")
sys.exit(0 if hb and time.time() * 1000 - hb < 10 * 60 * 1000 else 1)
