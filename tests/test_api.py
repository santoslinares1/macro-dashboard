import pytest
from fastapi.testclient import TestClient

from macro import config, db
from macro.normalize import Observation


@pytest.fixture
def client(tmp_path, monkeypatch, catalog):
    path = tmp_path / "api.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    conn = db.connect(path)
    db.init_db(conn)
    db.sync_catalog(conn, catalog)
    db.upsert_observations(conn, "arg-reservas", [Observation("2026-11-24", 100.0), Observation("2026-11-25", 110.0)])
    db.upsert_observations(conn, "arg-inflacion-mensual", [Observation("2026-09-01", 1.9), Observation("2026-10-01", 2.2)])
    db.upsert_observations(conn, "bra-gdp-growth", [Observation("2025-01-01", 2.3)])
    db.upsert_observations(conn, "arg-brecha-blue", [Observation("2026-11-25", 6.0)])
    db.upsert_observations(conn, "arg-riesgo-pais", [Observation("2026-11-26", 1067.0)])
    conn.close()
    from macro.web.app import app

    return TestClient(app)


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["observations"] == 7


def test_series_detail_change_kinds(client):
    lvl = client.get("/api/series/arg-reservas").json()
    assert lvl["change"]["kind"] == "pct" and round(lvl["change"]["value"], 6) == 10.0
    rate = client.get("/api/series/arg-inflacion-mensual").json()
    assert rate["change"]["kind"] == "pp" and round(rate["change"]["value"], 6) == 0.3
    assert rate["source_url"].startswith("https://")


def test_search_and_cache_header(client):
    r = client.get("/api/series", params={"q": "reservas"})
    assert [s["id"] for s in r.json()] == ["arg-reservas"]
    assert "max-age" in r.headers["cache-control"]


def test_observations_and_csv(client):
    obs = client.get("/api/series/arg-reservas/observations", params={"start": "2026-11-25"}).json()
    assert obs == [{"date": "2026-11-25", "value": 110.0}]
    csv = client.get("/api/series/arg-reservas/observations.csv").text
    assert csv.splitlines()[0] == "date,value,unit,source"


def test_404s(client):
    assert client.get("/api/series/nope").status_code == 404
    assert client.get("/api/series/arg-reservas/forecast").status_code == 404


@pytest.mark.parametrize("path", ["/", "/indicadores?q=inflacion", "/serie/arg-reservas",
                                  "/comparar/gdp_growth", "/estado"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200 and "Macro Dashboard" in r.text


def test_derived_endpoint_and_home_section(client):
    rows = client.get("/api/derived").json()
    ids = [s["id"] for s in rows]
    assert "arg-brecha-blue" in ids and "arg-riesgo-pais" in ids
    assert client.get("/api/series/arg-brecha-blue").json()["formula"] == "gap"
    home = client.get("/").text
    assert "Indicadores derivados" in home
    assert "Calculado" in home


def test_search_ignores_accents(client):
    ids = [s["id"] for s in client.get("/api/series", params={"q": "inflacion"}).json()]
    assert "arg-inflacion-mensual" in ids
    ids = [s["id"] for s in client.get("/api/series", params={"q": "brasil pib"}).json()]
    assert ids == ["bra-gdp-growth"]
