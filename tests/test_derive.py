from datetime import date

import pytest

from macro import db, derive, ingest
from macro.catalog import Catalog, SeriesSpec, SourceSpec, load_catalog
from macro.normalize import Observation


def test_as_of_join_uses_last_value_within_lag():
    left = [("2024-01-03", 10.0), ("2024-01-10", 11.0), ("2024-01-20", 12.0)]
    right = [("2024-01-02", 8.0), ("2024-01-08", 9.0)]
    got = derive.as_of_join(left, right, max_lag_days=7)
    # 3-ene usa 2-ene (1 día); 10-ene usa 8-ene (2 días); 20-ene queda afuera (12 días).
    assert got == [("2024-01-03", 10.0, 8.0), ("2024-01-10", 11.0, 9.0)]


def test_as_of_join_skips_zero_denominator():
    assert derive.as_of_join([("2024-01-02", 10.0)], [("2024-01-02", 0.0)], 7) == []


def test_gap_formula():
    # (1220 / 1000 - 1) * 100 = 22
    obs = derive.compute_gap([("2024-01-02", 1220.0)], [("2024-01-02", 1000.0)])
    assert len(obs) == 1 and obs[0].date == "2024-01-02"
    assert obs[0].value == pytest.approx(22.0)


def test_fisher_is_not_a_simple_subtraction():
    # 23% vs 21.8%: resta simple = 1.2; Fisher = (1.23/1.218 - 1)*100 ≈ 0.9852
    assert derive.fisher(23.0, 21.8) == pytest.approx((1.23 / 1.218 - 1) * 100)
    assert derive.fisher(23.0, 21.8) != pytest.approx(1.2)


def test_annualize_mom():
    obs = derive.compute_annualize_mom([("2026-10-01", 2.2)])
    assert obs[0].value == pytest.approx(((1.022 ** 12) - 1) * 100)


def test_annualize_3m_requires_consecutive_months():
    cpi = [("2026-01-01", 2.0), ("2026-02-01", 2.0), ("2026-04-01", 2.0)]  # falta marzo
    assert derive.compute_annualize_3m(cpi) == []
    cpi = [("2026-01-01", 2.0), ("2026-02-01", 3.0), ("2026-03-01", 4.0)]
    obs = derive.compute_annualize_3m(cpi)
    expected = ((1.02 * 1.03 * 1.04) ** 4 - 1) * 100
    assert len(obs) == 1 and obs[0].date == "2026-03-01"
    assert obs[0].value == pytest.approx(expected)


def test_yoy_from_twelve_consecutive_months():
    cpi = [(derive.month_shift("2024-01-01", i), 1.0) for i in range(12)]
    obs = derive.compute_yoy_from_mom(cpi)
    assert len(obs) == 1 and obs[0].date == "2024-12-01"
    assert obs[0].value == pytest.approx(((1.01 ** 12) - 1) * 100)
    # si falta un mes, no se calcula
    broken = cpi[:6] + cpi[7:]
    assert derive.compute_yoy_from_mom(broken) == []


def _catalog_with_gap():
    sources = {
        "bcra": SourceSpec("bcra", "BCRA", "https://x", True, "BCRA"),
        "argentinadatos": SourceSpec("argentinadatos", "AD", "https://x", False, "AD"),
        "derived": SourceSpec("derived", "Calculado", "https://x", False, "Calculado"),
    }
    series = [
        SeriesSpec("arg-tc-mayorista", "bcra", "5", "ARG", "fx", "Mercados", "A3500", "ARS", "D"),
        SeriesSpec("arg-dolar-blue", "argentinadatos", "dolares/blue", "ARG", "fxb", "Mercados", "Blue", "ARS", "D"),
        SeriesSpec(
            "arg-brecha-blue", "derived", "gap", "ARG", "fx_gap", "Indicadores derivados",
            "Brecha blue", "%", "D", formula="gap",
            inputs=(("numerator", "arg-dolar-blue"), ("denominator", "arg-tc-mayorista")),
        ),
    ]
    return Catalog(sources=sources, countries={"ARG": "Argentina"}, series=series)


def test_run_persists_and_is_idempotent(conn):
    cat = _catalog_with_gap()
    db.sync_catalog(conn, cat)
    db.upsert_observations(conn, "arg-tc-mayorista", [Observation("2024-01-02", 1000.0)])
    db.upsert_observations(conn, "arg-dolar-blue", [Observation("2024-01-02", 1220.0)])
    t1 = derive.run(conn, cat)
    assert t1["series_ok"] == 1 and t1["inserted"] == 1
    row = conn.execute("SELECT value FROM observations WHERE series_id='arg-brecha-blue'").fetchone()
    assert row["value"] == pytest.approx(22.0)
    t2 = derive.run(conn, cat)
    assert t2["inserted"] == 0 and t2["revised"] == 0 and t2["series_ok"] == 1


def test_run_skips_when_parent_is_missing(conn):
    cat = _catalog_with_gap()
    db.sync_catalog(conn, cat)
    db.upsert_observations(conn, "arg-dolar-blue", [Observation("2024-01-02", 1220.0)])
    t = derive.run(conn, cat)
    assert t["series_ok"] == 0 and t["skipped"] == 1
    assert conn.execute("SELECT COUNT(*) AS n FROM observations WHERE series_id='arg-brecha-blue'").fetchone()["n"] == 0


def test_catalog_loads_derived_formulas():
    cat = load_catalog()
    s = cat.get("arg-brecha-blue")
    assert s and s.source == "derived" and s.formula == "gap"
    assert dict(s.inputs)["denominator"] == "arg-tc-mayorista"
    assert cat.get("arg-tasa-real-badlar").formula == "fisher_exante"
    assert {d.id for d in cat.derived()} >= {
        "arg-brecha-blue", "arg-tasa-real-badlar", "arg-inflacion-anualizada", "arg-inflacion-ia-compuesta"
    }


def test_ingest_recomputes_derived_after_fetch(conn):
    from macro.connectors.base import Connector

    class Fake(Connector):
        source_id = "bcra"

        def fetch(self, spec, start):
            return [("2024-01-02", 1000.0)] if spec.id == "arg-tc-mayorista" else []

    cat = _catalog_with_gap()
    # Solo hay conector para bcra: el blue ya tiene que estar en la base.
    db.sync_catalog(conn, cat)
    db.upsert_observations(conn, "arg-dolar-blue", [Observation("2024-01-02", 1220.0)])
    t = ingest.run(catalog=cat, conn=conn, connectors={"bcra": Fake()}, sources=["bcra"])
    assert t["derived_ok"] == 1
    val = conn.execute("SELECT value FROM observations WHERE series_id='arg-brecha-blue'").fetchone()["value"]
    assert val == pytest.approx(22.0)
