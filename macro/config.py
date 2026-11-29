"""Configuración por variables de entorno."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DB_PATH = Path(os.environ.get("MACRO_DB_PATH", ROOT / "data" / "macro.db"))
# Si está definida, la base principal es PostgreSQL (postgresql://usuario:clave@host:5432/base).
# Se puede agregar ?schema=nombre para usar un esquema propio en vez de "public".
# Sin DATABASE_URL se usa el archivo SQLite de DB_PATH.
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip() or None
CATALOG_PATH = Path(os.environ.get("MACRO_CATALOG_PATH", ROOT / "config" / "series.yaml"))
FRED_API_KEY = os.environ.get("FRED_API_KEY", "").strip() or None

# Primer fecha que se pide en una carga completa.
FULL_LOAD_START = os.environ.get("MACRO_FULL_LOAD_START", "2010-01-01")
