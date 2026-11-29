"""Copia una base del dashboard a otra (típicamente SQLite -> PostgreSQL) y verifica el resultado.

    python -m macro.migrate --origen data/macro.db --destino postgresql://macro:macro@localhost:5432/macro

Sin --destino usa DATABASE_URL. El destino tiene que estar vacío; con --reemplazar se vacía antes.
Se conservan los ids de ingestion_runs y releases (y se ajustan las secuencias de Postgres),
así que las referencias entre tablas siguen valiendo. Todo ocurre en una sola transacción:
si algo falla, el destino queda como estaba.
"""

from __future__ import annotations

import argparse
import sys
from typing import Callable

from . import config, db

# Orden que respeta las claves foráneas.
TABLES = [
    "sources", "series", "observations", "forecasts", "forecast_metrics",
    "ingestion_runs", "ingestion_errors", "releases", "calendar_events", "calendar_sources",
]
SERIAL_TABLES = ["ingestion_runs", "releases"]
BATCH = 5000


class MigrationError(RuntimeError):
    pass


def _count(conn: db.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"])


def migrate(src: db.Connection, dst: db.Connection, replace: bool = False,
            log: Callable[[str], None] = print) -> dict[str, tuple[int, int]]:
    """Devuelve {tabla: (filas en origen, filas en destino)}. Lanza MigrationError si no coinciden."""
    db.init_db(dst)
    existing = {t: _count(dst, t) for t in TABLES}
    if any(existing.values()) and not replace:
        full = ", ".join(f"{t}={n}" for t, n in existing.items() if n)
        raise MigrationError(f"El destino ya tiene datos ({full}). Usá --reemplazar para vaciarlo antes.")

    result: dict[str, tuple[int, int]] = {}
    try:
        if replace:
            for t in reversed(TABLES):
                dst.execute(f"DELETE FROM {t}")
        for t in TABLES:
            if not db._has_table(src, t):
                log(f"  {t}: no existe en el origen, se omite")
                result[t] = (0, 0)
                continue
            cols = [c for c in db._column_order(dst, t) if c in db._columns(src, t)]
            collist = ", ".join(cols)
            marks = ", ".join("?" for _ in cols)
            insert = f"INSERT INTO {t}({collist}) VALUES ({marks})"
            cur = src.execute(f"SELECT {collist} FROM {t}")
            n = 0
            while True:
                rows = cur.fetchmany(BATCH)
                if not rows:
                    break
                dst.executemany(insert, [tuple(r) for r in rows])
                n += len(rows)
            result[t] = (_count(src, t), 0)
            log(f"  {t}: {n} filas copiadas")
        if dst.dialect == "postgres":
            for t in SERIAL_TABLES:
                dst.execute(
                    f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {t}"
                )
        for t in TABLES:
            result[t] = (result[t][0], _count(dst, t))
        bad = {t: v for t, v in result.items() if v[0] != v[1]}
        if bad:
            raise MigrationError("Los conteos no coinciden: " + ", ".join(f"{t} {a}->{b}" for t, (a, b) in bad.items()))
        dst.commit()
    except Exception:
        dst.rollback()
        raise
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m macro.migrate", description=__doc__.splitlines()[0])
    ap.add_argument("--origen", default=str(config.DB_PATH), help="archivo SQLite de origen (por defecto MACRO_DB_PATH)")
    ap.add_argument("--destino", default=config.DATABASE_URL, help="URL de Postgres de destino (por defecto DATABASE_URL)")
    ap.add_argument("--reemplazar", action="store_true", help="vaciar el destino antes de copiar")
    args = ap.parse_args(argv)
    if not args.destino:
        ap.error("falta el destino: pasá --destino postgresql://... o definí DATABASE_URL")
    src = db.connect(args.origen)
    dst = db.connect(args.destino)
    print(f"origen:  {src.dialect} ({src.target})\ndestino: {dst.dialect} ({dst.target})")
    try:
        result = migrate(src, dst, replace=args.reemplazar)
    except MigrationError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    finally:
        src.close()
        dst.close()
    print("\nVerificación (origen -> destino):")
    for t, (a, b) in result.items():
        print(f"  {t:<18} {a:>9} -> {b:<9} ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
