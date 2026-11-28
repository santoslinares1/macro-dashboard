"""Acceso a datos. SQL estándar (ON CONFLICT) que funciona en SQLite y Postgres."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from . import config
from .catalog import Catalog
from .normalize import Observation

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    short     TEXT NOT NULL DEFAULT '',
    url       TEXT NOT NULL,
    official  INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS series (
    id          TEXT PRIMARY KEY,
    source_id   TEXT NOT NULL REFERENCES sources(id),
    source_key  TEXT NOT NULL,
    indicator   TEXT NOT NULL,
    name        TEXT NOT NULL,
    country     TEXT NOT NULL,
    category    TEXT NOT NULL,
    unit        TEXT NOT NULL,
    frequency   TEXT NOT NULL,
    scale       REAL NOT NULL DEFAULT 1,
    source_url  TEXT NOT NULL DEFAULT '',
    notes       TEXT NOT NULL DEFAULT '',
    forecast    INTEGER NOT NULL DEFAULT 0,
    active      INTEGER NOT NULL DEFAULT 1,
    last_date   TEXT,
    updated_at  TEXT
);
CREATE INDEX IF NOT EXISTS ix_series_indicator ON series(indicator, country);

CREATE TABLE IF NOT EXISTS observations (
    series_id       TEXT NOT NULL REFERENCES series(id),
    date            TEXT NOT NULL,
    value           REAL NOT NULL,
    fetched_at      TEXT NOT NULL,
    revision_count  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (series_id, date)
);

CREATE TABLE IF NOT EXISTS forecasts (
    series_id   TEXT NOT NULL REFERENCES series(id),
    date        TEXT NOT NULL,
    model       TEXT NOT NULL,
    yhat        REAL NOT NULL,
    lo80        REAL,
    hi80        REAL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (series_id, date)
);

CREATE TABLE IF NOT EXISTS forecast_metrics (
    series_id   TEXT NOT NULL REFERENCES series(id),
    model       TEXT NOT NULL,
    horizon     INTEGER NOT NULL,
    n_origins   INTEGER NOT NULL,
    mae         REAL NOT NULL,
    mape        REAL,
    naive_mae   REAL NOT NULL,
    selected    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (series_id, model)
);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    mode         TEXT NOT NULL,
    inserted     INTEGER NOT NULL DEFAULT 0,
    revised      INTEGER NOT NULL DEFAULT 0,
    errors       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ingestion_errors (
    run_id     INTEGER NOT NULL REFERENCES ingestion_runs(id),
    series_id  TEXT,
    message    TEXT NOT NULL
);

-- Novedades: un dato nuevo o una revisión detectados por una corrida de ingesta.
CREATE TABLE IF NOT EXISTS releases (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       INTEGER REFERENCES ingestion_runs(id),
    series_id    TEXT NOT NULL REFERENCES series(id),
    kind         TEXT NOT NULL,      -- 'new' | 'revision'
    obs_date     TEXT NOT NULL,      -- fecha del dato (la última, si llegaron varios)
    value        REAL NOT NULL,
    prev_date    TEXT,               -- new: observación anterior; revision: la misma fecha
    prev_value   REAL,               -- new: valor anterior; revision: valor que había antes
    n_new        INTEGER NOT NULL DEFAULT 1,
    detected_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_releases_detected ON releases(detected_at);
CREATE INDEX IF NOT EXISTS ix_releases_series ON releases(series_id, obs_date);

-- Calendario de publicaciones de INDEC y BCRA (copia de lo que publican ellos).
CREATE TABLE IF NOT EXISTS calendar_events (
    id          TEXT PRIMARY KEY,
    source      TEXT NOT NULL,       -- 'indec' | 'bcra'
    event_date  TEXT NOT NULL,       -- YYYY-MM-DD
    event_time  TEXT,                -- HH:MM hora argentina; NULL si la fuente no la informa
    title       TEXT NOT NULL,
    period      TEXT,                -- período de referencia (YYYY-MM-01), si se puede determinar
    url         TEXT NOT NULL DEFAULT '',
    fetched_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_calendar_date ON calendar_events(event_date);

CREATE TABLE IF NOT EXISTS calendar_sources (
    source      TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    url         TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    n_events    INTEGER NOT NULL,
    first_date  TEXT,
    last_date   TEXT
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# Migraciones mínimas: columnas agregadas después de la primera versión del esquema.
MIGRATIONS = [("sources", "short", "TEXT NOT NULL DEFAULT ''")]


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    for table, column, ddl in MIGRATIONS:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    conn.commit()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def sync_catalog(conn: sqlite3.Connection, catalog: Catalog) -> None:
    """Refleja el catálogo YAML en las tablas sources y series. Las series que
    salieron del catálogo quedan inactivas (no se borran sus datos)."""
    with transaction(conn):
        for s in catalog.sources.values():
            conn.execute(
                """INSERT INTO sources(id, name, short, url, official) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name, short=excluded.short,
                   url=excluded.url, official=excluded.official""",
                (s.id, s.name, s.short, s.url, int(s.official)),
            )
        conn.execute("UPDATE series SET active = 0")
        for s in catalog.series:
            conn.execute(
                """INSERT INTO series(id, source_id, source_key, indicator, name, country, category,
                       unit, frequency, scale, source_url, notes, forecast, active)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                   ON CONFLICT(id) DO UPDATE SET source_id=excluded.source_id,
                       source_key=excluded.source_key, indicator=excluded.indicator,
                       name=excluded.name, country=excluded.country, category=excluded.category,
                       unit=excluded.unit, frequency=excluded.frequency, scale=excluded.scale,
                       source_url=excluded.source_url, notes=excluded.notes,
                       forecast=excluded.forecast, active=1""",
                (s.id, s.source, s.key, s.indicator, s.name, s.country, s.category, s.unit,
                 s.frequency, s.scale, s.source_url, s.notes, int(s.forecast)),
            )


def upsert_observations(
    conn: sqlite3.Connection,
    series_id: str,
    observations: Iterable[Observation],
    events: list | None = None,
) -> dict[str, int]:
    """Upsert idempotente. Devuelve cuántas filas se insertaron y cuántas se revisaron.

    Una fila existente solo se toca si el valor cambió; en ese caso suma una revisión.
    Si se pasa `events`, se le agregan tuplas (tipo, fecha, valor nuevo, valor anterior)
    con cada fila insertada ("new") o revisada ("revision"): es la base de las novedades.
    """
    now = utcnow()
    inserted = revised = 0
    with transaction(conn):
        existing = {
            r["date"]: r["value"]
            for r in conn.execute("SELECT date, value FROM observations WHERE series_id = ?", (series_id,))
        }
        for ob in observations:
            old = existing.get(ob.date)
            if old is None:
                inserted += 1
                if events is not None:
                    events.append(("new", ob.date, ob.value, None))
            elif abs(old - ob.value) <= 1e-9 * max(1.0, abs(old)):
                continue
            else:
                revised += 1
                if events is not None:
                    events.append(("revision", ob.date, ob.value, old))
            conn.execute(
                """INSERT INTO observations(series_id, date, value, fetched_at, revision_count)
                   VALUES (?, ?, ?, ?, 0)
                   ON CONFLICT(series_id, date) DO UPDATE SET value=excluded.value,
                       fetched_at=excluded.fetched_at,
                       revision_count=observations.revision_count + 1""",
                (series_id, ob.date, ob.value, now),
            )
        conn.execute(
            """UPDATE series SET updated_at = ?,
                   last_date = (SELECT MAX(date) FROM observations WHERE series_id = ?)
               WHERE id = ?""",
            (now, series_id, series_id),
        )
    return {"inserted": inserted, "revised": revised}


def last_date(conn: sqlite3.Connection, series_id: str) -> str | None:
    row = conn.execute("SELECT MAX(date) AS d FROM observations WHERE series_id = ?", (series_id,)).fetchone()
    return row["d"] if row else None


def start_run(conn: sqlite3.Connection, mode: str) -> int:
    with transaction(conn):
        cur = conn.execute("INSERT INTO ingestion_runs(started_at, mode) VALUES (?, ?)", (utcnow(), mode))
    return int(cur.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, inserted: int, revised: int, errors: int) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE ingestion_runs SET finished_at=?, inserted=?, revised=?, errors=? WHERE id=?",
            (utcnow(), inserted, revised, errors, run_id),
        )


def log_error(conn: sqlite3.Connection, run_id: int, series_id: str | None, message: str) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO ingestion_errors(run_id, series_id, message) VALUES (?, ?, ?)",
            (run_id, series_id, message[:500]),
        )


def data_version(conn: sqlite3.Connection) -> str:
    """Cambia cada vez que corre una ingesta o un pronóstico. Se usa como clave de caché."""
    r = conn.execute("SELECT COALESCE(MAX(id), 0) AS id FROM ingestion_runs").fetchone()
    f = conn.execute("SELECT COALESCE(MAX(created_at), '') AS c FROM forecast_metrics").fetchone()
    return f"{r['id']}-{f['c']}"
