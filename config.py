"""Application configuration (environment variables with sensible defaults)."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Telegram API credentials. Defaults match Telegram Desktop (used by opentele).
# Override with your own from https://my.telegram.org if you prefer.
API_ID = int(os.getenv("TELEGRAM_API_ID", "2040"))
API_HASH = os.getenv("TELEGRAM_API_HASH", "b18441a1ff607e10a989891a5462e627")

# REST API bind settings
API_HOST = os.getenv("API_HOST", "127.0.0.1")
API_PORT = int(os.getenv("API_PORT", "8790"))

# Optional path to a portable Telegram Desktop executable (for deep-link launching)
TELEGRAM_DESKTOP_EXE = os.getenv("TELEGRAM_DESKTOP_EXE", "")

ACCOUNTS_DIR = BASE_DIR / "accounts"
SESSIONS_DIR = ACCOUNTS_DIR / "sessions"
IMPORTS_DIR = ACCOUNTS_DIR / "imports"
MANIFEST_FILE = ACCOUNTS_DIR / "manifest.json"
ACTIVE_FILE = ACCOUNTS_DIR / "active.json"
BOTS_FILE = ACCOUNTS_DIR / "bots.json"