"""Capa de base de datos y migración SQLite -> Postgres.

Estos tests corren contra el backend que elija la suite: SQLite por defecto, o Postgres si
TEST_DATABASE_URL está definida (ver tests/conftest.py). Los marcados con `solo_postgres`
se saltean sin Postgres."""

import pytest

from macro import db, migrate
from macro.normalize import Observation

from .conftest import TEST_DATABASE_URL

solo_postgres = pytest.mark.skipif(not TEST_DATABASE_URL, reason="requiere TEST_DATABASE_URL (Postgres)")


def test_translate_placeholders_and_literals():
    assert db._translate("SELECT * FROM t WHERE a = ? AND b IN (?, ?)", True) == "SELECT * FROM t WHERE a = %s AND b IN (%s, %s)"
    # un "?" o un "%" dentro de un literal no se tocan; el "%" suelto se escapa si hay parámetros
    assert db._translate("SELECT '¿qué?' LIKE '%x' AND a = ?", True) == "SELECT '¿qué?' LIKE '%%x' AND a = %s"
    assert db._translate("SELECT 1 WHERE n LIKE '%x'", False) == "SELECT 1 WHERE n LIKE '%x'"


def test_schema_for_postgres_translation():
    sql = db.schema_for_postgres(db.SCHEMA)
    assert "AUTOINCREMENT" not in sql and "SERIAL PRIMARY KEY" in sql
    assert " REAL" not in sql and "DOUBLE PRECISION" in sql


def test_row_access_by_name_and_position():
    r = db.Row((1, "a"), {"id": 0, "name": 1})
    assert r["id"] == 1 and r[1] == "a" and r["name"] == "a"
    assert r.keys() == ["id", "name"] and dict(r) == {"id": 1, "name": "a"}
    a, b = r
    assert (a, b) == (1, "a")
    with pytest.raises(IndexError):
        r["nope"]


def test_backend_is_the_one_requested(conn):
    assert conn.dialect == ("postgres" if TEST_DATABASE_URL else "sqlite")
    assert conn.target


def test_init_db_is_idempotent_and_records_versions(conn):
    db.init_db(conn)
    db.init_db(conn)
    assert db.schema_version(conn) == max(v for v, _, _ in db.MIGRATIONS)
    assert conn.execute("SELECT COUNT(*) AS n FROM schema_migrations").fetchone()["n"] == len(db.MIGRATIONS)
    assert db._has_table(conn, "observations") and not db._has_table(conn, "no_existe")
    assert {"series_id", "date", "value"} <= db._columns(conn, "observations")


def test_migration_adds_missing_column_to_an_old_schema(conn):
    conn.execute("DROP TABLE schema_migrations")
    conn.execute("ALTER TABLE sources DROP COLUMN short")
    conn.commit()
    assert "short" not in db._columns(conn, "sources")
    db.init_db(conn)
    assert "short" in db._columns(conn, "sources")
    assert db.schema_version(conn) == 3


def test_run_ids_are_sequential_and_rows_support_names(conn):
    a = db.start_run(conn, "full")
    b = db.start_run(conn, "incremental")
    assert b == a + 1
    db.log_error(conn, b, None, "x" * 600)
    row = conn.execute("SELECT * FROM ingestion_errors WHERE run_id = ?", (b,)).fetchone()
    assert row["series_id"] is None and len(row["message"]) == 500


def test_upsert_counts_revisions_in_one_batch(conn, catalog):
    db.sync_catalog(conn, catalog)
    r = db.upsert_observations(conn, "arg-reservas", [Observation("2026-11-01", 1.0), Observation("2026-11-02", 2.0)])
    assert r == {"inserted": 2, "revised": 0}
    r = db.upsert_observations(conn, "arg-reservas", [Observation("2026-11-02", 2.5), Observation("2026-11-03", 3.0)])
    assert r == {"inserted": 1, "revised": 1}
    row = conn.execute("SELECT value, revision_count FROM observations WHERE series_id = ? AND date = ?",
                       ("arg-reservas", "2026-11-02")).fetchone()
    assert row["value"] == 2.5 and row["revision_count"] == 1
    assert db.last_date(conn, "arg-reservas") == "2026-11-03"


# ---------------------------------------------------------------- migración

@pytest.fixture
def origin(tmp_path, catalog):
    """SQLite con un poco de todo, como origen de la migración."""
    s = db.connect(tmp_path / "origen.db")
    db.init_db(s)
    db.sync_catalog(s, catalog)
    db.upsert_observations(s, "arg-reservas", [Observation("2026-11-24", 100.0), Observation("2026-11-25", 110.0)])
    db.upsert_observations(s, "arg-inflacion-mensual", [Observation("2026-10-01", 2.2)])
    run = db.start_run(s, "incremental")
    db.finish_run(s, run, 3, 0, 1)
    db.log_error(s, run, "arg-reservas", "falló algo")
    s.execute(
        "INSERT INTO releases(run_id, series_id, kind, obs_date, value, n_new, detected_at)"
        " VALUES (?, 'arg-reservas', 'new', '2026-11-25', 110.0, 1, '2026-11-25T10:00:00+00:00')", (run,))
    s.execute(
        "INSERT INTO calendar_events(id, source, event_date, title, fetched_at) VALUES ('e1', 'indec', '2026-12-10', 'IPC', 'x')")
    s.commit()
    yield s
    s.close()


def test_migrate_copies_everything_and_verifies(origin, conn, caplog):
    out = migrate.migrate(origin, conn, log=lambda m: None)
    assert all(a == b for a, b in out.values())
    assert out["observations"] == (2 + 1, 3) and out["releases"] == (1, 1)
    row = conn.execute("SELECT value, revision_count FROM observations WHERE series_id = ? AND date = ?",
                       ("arg-reservas", "2026-11-25")).fetchone()
    assert row["value"] == 110.0
    assert conn.execute("SELECT message FROM ingestion_errors").fetchone()["message"] == "falló algo"
    # los ids se conservan y la secuencia sigue desde el último
    assert db.start_run(conn, "incremental") == 2


def test_migrate_refuses_non_empty_target_unless_replace(origin, conn):
    migrate.migrate(origin, conn, log=lambda m: None)
    with pytest.raises(migrate.MigrationError, match="ya tiene datos"):
        migrate.migrate(origin, conn, log=lambda m: None)
    origin.execute("DELETE FROM calendar_events")
    origin.commit()
    out = migrate.migrate(origin, conn, replace=True, log=lambda m: None)
    assert out["calendar_events"] == (0, 0)
    assert conn.execute("SELECT COUNT(*) AS n FROM calendar_events").fetchone()["n"] == 0


def test_migrate_rolls_back_when_something_fails(origin, conn):
    # FK rota a propósito en el origen (SQLite las tiene activas, así que se desactivan un momento)
    origin.commit()
    origin.execute("PRAGMA foreign_keys = OFF")
    origin.execute("INSERT INTO observations(series_id, date, value, fetched_at) VALUES ('fantasma', '2026-11-26', 1, 'x')")
    origin.commit()
    with pytest.raises(Exception):
        migrate.migrate(origin, conn, log=lambda m: None)
    assert conn.execute("SELECT COUNT(*) AS n FROM series").fetchone()["n"] == 0


@solo_postgres
def test_schema_parameter_isolates_tables(conn, db_target):
    other = db.connect(db_target.rsplit("schema=", 1)[0] + "schema=otro_" + db_target.rsplit("_", 1)[1])
    try:
        db.init_db(other)
        db.start_run(other, "full")
        assert conn.execute("SELECT COUNT(*) AS n FROM ingestion_runs").fetchone()["n"] == 0
    finally:
        other.execute("DROP SCHEMA IF EXISTS " + other.schema + " CASCADE")
        other.commit()
        other.close()


@solo_postgres
def test_invalid_schema_name_is_rejected():
    with pytest.raises(ValueError):
        db.connect(TEST_DATABASE_URL + ("&" if "?" in TEST_DATABASE_URL else "?") + "schema=x;drop")
