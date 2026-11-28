from datetime import date

from macro import db, ingest
from macro.catalog import Catalog, SeriesSpec, SourceSpec
from macro.connectors.base import Connector, ConnectorError
from macro.normalize import Observation


class FakeConnector(Connector):
    source_id = "fake"

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.starts = []

    def fetch(self, spec, start):
        self.starts.append(start)
        result = self.data[spec.id]
        if isinstance(result, Exception):
            raise result
        return result


def make_catalog():
    src = {"fake": SourceSpec("fake", "Fake", "https://x", True)}
    series = [
        SeriesSpec("ok-m", "fake", "a", "ARG", "ind", "Cat", "Serie OK", "%", "M"),
        SeriesSpec("broken", "fake", "b", "ARG", "ind2", "Cat", "Rota", "%", "M"),
    ]
    return Catalog(sources=src, countries={"ARG": "Argentina"}, series=series)


def test_upsert_is_idempotent_and_counts_revisions(conn, catalog):
    db.sync_catalog(conn, catalog)
    sid = "arg-reservas"
    obs = [Observation("2026-11-24", 48819.0), Observation("2026-11-25", 48748.0)]
    assert db.upsert_observations(conn, sid, obs) == {"inserted": 2, "revised": 0}
    assert db.upsert_observations(conn, sid, obs) == {"inserted": 0, "revised": 0}
    revised = [Observation("2026-11-25", 48750.0)]
    assert db.upsert_observations(conn, sid, revised) == {"inserted": 0, "revised": 1}
    row = conn.execute("SELECT value, revision_count FROM observations WHERE series_id=? AND date=?",
                       (sid, "2026-11-25")).fetchone()
    assert row["value"] == 48750.0 and row["revision_count"] == 1
    assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 2
    assert db.last_date(conn, sid) == "2026-11-25"


def test_incremental_start_uses_revision_window():
    assert ingest.incremental_start(None, "M") is None
    assert ingest.incremental_start("2026-08-01", "A") is None
    assert ingest.incremental_start("2026-11-25", "D") == date(2026, 10, 26)
    assert ingest.incremental_start("2026-08-01", "M") < date(2025, 8, 2)


def test_run_isolates_failures_and_is_idempotent(conn):
    cat = make_catalog()
    fake = FakeConnector({"ok-m": [("2026-01-01", 1.0), ("2026-02-01", None), ("2026-03-01", 3.0)],
                          "broken": ConnectorError("HTTP 500")})
    t1 = ingest.run(catalog=cat, conn=conn, connectors={"fake": fake})
    assert t1["inserted"] == 2 and t1["errors"] == 1 and t1["series_ok"] == 1
    err = conn.execute("SELECT series_id, message FROM ingestion_errors").fetchone()
    assert err["series_id"] == "broken" and "500" in err["message"]

    t2 = ingest.run(catalog=cat, conn=conn, connectors={"fake": fake})
    assert t2["inserted"] == 0 and t2["revised"] == 0
    # la segunda corrida es incremental: pide desde el último dato menos la ventana de revisión
    assert fake.starts[0] is None and fake.starts[-2] is not None


def test_sync_catalog_deactivates_removed_series(conn):
    cat = make_catalog()
    db.sync_catalog(conn, cat)
    cat.series = cat.series[:1]
    db.sync_catalog(conn, cat)
    active = {r["id"]: r["active"] for r in conn.execute("SELECT id, active FROM series")}
    assert active == {"ok-m": 1, "broken": 0}


def test_catalog_expands_multi_country(catalog):
    ids = {s.id for s in catalog.series}
    for c in ["arg", "bra", "chl", "mex", "usa"]:
        assert f"{c}-gdp-growth" in ids
    assert all(s.source_url.startswith("https://") for s in catalog.series if s.source != "derived")
    assert catalog.get("arg-dolar-blue").source_url.startswith("https://api.argentinadatos.com/")
    assert catalog.get("arg-riesgo-pais").source_url.endswith("riesgo-pais")
