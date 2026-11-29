"""Acceso a datos. El mismo SQL (ON CONFLICT, RETURNING) corre sobre SQLite y PostgreSQL.

La base se elige con la variable DATABASE_URL (postgresql://...). Sin ella se usa el
archivo SQLite de config.DB_PATH. Todo el código usa marcadores `?` y filas accesibles por
nombre; este módulo adapta eso a cada driver."""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import config
from .catalog import Catalog
from .normalize import Observation

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    applied_at  TEXT NOT NULL
);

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


# ---------------------------------------------------------------- conexiones

POSTGRES_PREFIXES = ("postgresql://", "postgres://")


def is_postgres_url(target: object) -> bool:
    return isinstance(target, str) and target.startswith(POSTGRES_PREFIXES)


def _translate(sql: str, with_params: bool) -> str:
    """Pasa marcadores `?` a `%s` (psycopg), sin tocar lo que está entre comillas simples.
    Si hay parámetros, los `%` literales se escapan."""
    out: list[str] = []
    in_str = False
    for ch in sql:
        if ch == "'":
            in_str = not in_str
            out.append(ch)
        elif in_str:
            out.append("%%" if (ch == "%" and with_params) else ch)
        elif ch == "?":
            out.append("%s")
        elif ch == "%" and with_params:
            out.append("%%")
        else:
            out.append(ch)
    return "".join(out)


def schema_for_postgres(schema_sql: str) -> str:
    """El esquema está escrito en SQL de SQLite; esto lo adapta a Postgres."""
    sql = re.sub(r"INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY", schema_sql)
    return re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)


class Row(tuple):
    """Fila de Postgres con acceso por posición y por nombre, como sqlite3.Row."""

    def __new__(cls, values, index: dict[str, int]):
        obj = super().__new__(cls, values)
        obj._index = index
        return obj

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._index[key])
            except KeyError:
                raise IndexError(f"No item with that key: {key}") from None
        return tuple.__getitem__(self, key)

    def keys(self) -> list[str]:
        return sorted(self._index, key=self._index.__getitem__)


def _row_factory(cursor):
    index = {c.name: i for i, c in enumerate(cursor.description or [])}
    return lambda values: Row(values, index)


class PgConnection:
    """Envoltorio mínimo de psycopg 3 con la misma interfaz que usa el resto del código
    sobre sqlite3 (execute, executemany, executescript, commit, rollback, close)."""

    dialect = "postgres"

    def __init__(self, url: str):
        import psycopg  # import perezoso: SQLite no lo necesita

        parts = urlsplit(url)
        query = parse_qsl(parts.query, keep_blank_values=True)
        schema = next((v for k, v in query if k == "schema"), None)
        clean = urlunsplit(parts._replace(query=urlencode([(k, v) for k, v in query if k != "schema"])))
        self.schema = schema
        self.target = f"postgres://{parts.hostname or 'local'}:{parts.port or ''}{parts.path}" + (
            f"#{schema}" if schema else ""
        )
        self._conn = psycopg.connect(clean)
        if schema:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
                raise ValueError(f"Nombre de esquema inválido: {schema!r}")
            self._conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            self._conn.execute(f"SET search_path TO {schema}")
            self._conn.commit()

    def execute(self, sql: str, params=None):
        cur = self._conn.cursor(row_factory=_row_factory)
        cur.execute(_translate(sql, params is not None), None if params is None else tuple(params))
        return cur

    def executemany(self, sql: str, seq):
        cur = self._conn.cursor(row_factory=_row_factory)
        cur.executemany(_translate(sql, True), [tuple(p) for p in seq])
        return cur

    def executescript(self, script: str) -> None:
        # Sin comentarios (pueden tener ";") y una sentencia por vez.
        clean = "\n".join(re.sub(r"--.*$", "", line) for line in script.splitlines())
        for stmt in (x.strip() for x in clean.split(";")):
            if stmt:
                self._conn.execute(stmt)
        self._conn.commit()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class SqliteConnection(sqlite3.Connection):
    dialect = "sqlite"
    target = ""


Connection = SqliteConnection | PgConnection


def connect(target: Path | str | None = None) -> Connection:
    """Abre la base. `target` puede ser una URL postgresql:// o una ruta de archivo SQLite.
    Sin argumento: DATABASE_URL si está definida, si no config.DB_PATH."""
    if target is None:
        target = config.DATABASE_URL or config.DB_PATH
    if is_postgres_url(target):
        return PgConnection(str(target))
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, factory=SqliteConnection)
    conn.target = str(path.resolve())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# Migraciones: (versión, descripción, [(tabla, columna, DDL)]). Las tablas nuevas las crea
# SCHEMA (CREATE ... IF NOT EXISTS); acá van solo los cambios sobre tablas que ya existían.
MIGRATIONS: list[tuple[int, str, list[tuple[str, str, str]]]] = [
    (1, "esquema inicial: fuentes, series, observaciones, pronósticos, corridas", []),
    (2, "sources.short: nombre corto de la fuente", [("sources", "short", "TEXT NOT NULL DEFAULT ''")]),
    (3, "novedades (releases) y calendario de publicaciones", []),
]


def _columns(conn: Connection, table: str) -> set[str]:
    return set(_column_order(conn, table))


def _column_order(conn: Connection, table: str) -> list[str]:
    if conn.dialect == "sqlite":
        return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema()"
        " AND table_name = ? ORDER BY ordinal_position",
        (table,),
    )
    return [r["column_name"] for r in rows]


def init_db(conn: Connection) -> None:
    """Crea el esquema si falta y aplica las migraciones pendientes. Idempotente."""
    conn.executescript(SCHEMA if conn.dialect == "sqlite" else schema_for_postgres(SCHEMA))
    done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
    for version, name, ops in MIGRATIONS:
        if version in done:
            continue
        for table, column, ddl in ops:
            if column not in _columns(conn, table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        conn.execute(
            "INSERT INTO schema_migrations(version, name, applied_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            (version, name, utcnow()),
        )
    conn.commit()


def schema_version(conn: Connection) -> int:
    row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations").fetchone()
    return int(row["v"])


@contextmanager
def transaction(conn: Connection) -> Iterator[Connection]:
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def sync_catalog(conn: Connection, catalog: Catalog) -> None:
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
    conn: Connection,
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
        rows = []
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
            rows.append((series_id, ob.date, ob.value, now))
        if rows:
            conn.executemany(
                """INSERT INTO observations(series_id, date, value, fetched_at, revision_count)
                   VALUES (?, ?, ?, ?, 0)
                   ON CONFLICT(series_id, date) DO UPDATE SET value=excluded.value,
                       fetched_at=excluded.fetched_at,
                       revision_count=observations.revision_count + 1""",
                rows,
            )
        conn.execute(
            """UPDATE series SET updated_at = ?,
                   last_date = (SELECT MAX(date) FROM observations WHERE series_id = ?)
               WHERE id = ?""",
            (now, series_id, series_id),
        )
    return {"inserted": inserted, "revised": revised}


def last_date(conn: Connection, series_id: str) -> str | None:
    row = conn.execute("SELECT MAX(date) AS d FROM observations WHERE series_id = ?", (series_id,)).fetchone()
    return row["d"] if row else None


def start_run(conn: Connection, mode: str) -> int:
    with transaction(conn):
        row = conn.execute(
            "INSERT INTO ingestion_runs(started_at, mode) VALUES (?, ?) RETURNING id", (utcnow(), mode)
        ).fetchone()
    return int(row["id"])


def finish_run(conn: Connection, run_id: int, inserted: int, revised: int, errors: int) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE ingestion_runs SET finished_at=?, inserted=?, revised=?, errors=? WHERE id=?",
            (utcnow(), inserted, revised, errors, run_id),
        )


def log_error(conn: Connection, run_id: int, series_id: str | None, message: str) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO ingestion_errors(run_id, series_id, message) VALUES (?, ?, ?)",
            (run_id, series_id, message[:500]),
        )


def data_version(conn: Connection) -> str:
    """Cambia cada vez que corre una ingesta o un pronóstico. Se usa como clave de caché."""
    r = conn.execute("SELECT COALESCE(MAX(id), 0) AS id FROM ingestion_runs").fetchone()
    f = conn.execute("SELECT COALESCE(MAX(created_at), '') AS c FROM forecast_metrics").fetchone()
    return f"{r['id']}-{f['c']}"


def main(argv: list[str] | None = None) -> int:
    """python -m macro.db [init|status]: crea o migra el esquema de la base configurada."""
    import argparse

    ap = argparse.ArgumentParser(prog="python -m macro.db", description=main.__doc__)
    ap.add_argument("accion", nargs="?", choices=["init", "status"], default="init")
    args = ap.parse_args(argv)
    conn = connect()
    try:
        if args.accion == "init":
            init_db(conn)
        applied = (
            {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
            if _has_table(conn, "schema_migrations") else set()
        )
        pending = [v for v, _, _ in MIGRATIONS if v not in applied]
        print(f"base: {conn.dialect} ({conn.target})")
        state = f"pendientes: {pending}" if pending else "al día"
        print(f"versión del esquema: {max(applied, default=0)} ({state})")
    finally:
        conn.close()
    return 0


def _has_table(conn: Connection, table: str) -> bool:
    if conn.dialect == "sqlite":
        q = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
    else:
        q = "SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?"
    return conn.execute(q, (table,)).fetchone() is not None


if __name__ == "__main__":
    raise SystemExit(main())
