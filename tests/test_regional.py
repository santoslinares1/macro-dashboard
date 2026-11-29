"""Conector del BIS, serie derivada de tipo de cambio, catálogo regional y panel /paises. Sin red."""

from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from macro import db, derive, ingest, regional
from macro.catalog import SeriesSpec, load_catalog
from macro.connectors.base import ConnectorError
from macro.connectors.bis import BisConnector
from macro.normalize import Observation, normalize

from .conftest import FIXTURES, mock_http

TODAY = date(2026, 11, 29)


def spec(**kw) -> SeriesSpec:
    base = dict(id="x", source="bis", key="WS_CBPOL/M.{area}", country="BRA", indicator="policy_rate",
                category="Tasas", name="n", unit="% anual", frequency="M")
    base.update(kw)
    return SeriesSpec(**base)


def csv_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- conector BIS

def test_bis_batches_countries_in_one_request_and_filters_by_area():
    calls = []

    def handler(request: httpx.Request):
        calls.append(request)
        return httpx.Response(200, text=csv_fixture("bis_cbpol.csv"))

    c = BisConnector(mock_http(handler))
    out = c.fetch_many([spec(id="br", country="BRA"), spec(id="pe", country="PER"), spec(id="ar", country="ARG")],
                       date(2026, 4, 1))
    assert len(calls) == 1
    url = calls[0].url
    assert url.path.endswith("/data/dataflow/BIS/WS_CBPOL/1.0/M.AR+BR+PE")
    assert url.params["startPeriod"] == "2026-04" and url.params["format"] == "csv"
    assert calls[0].headers["accept"] == "text/csv"
    assert out["br"][0] == ("2026-04", "14.5") and out["br"][-1] == ("2026-10", "13.75")
    assert out["pe"][-1] == ("2026-10", "4.25")
    # el fixture no trae Argentina: la serie queda vacía y no se inventa nada
    assert out["ar"] == []


def test_bis_key_template_keeps_suffix_dimensions():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, text=csv_fixture("bis_xru.csv"))

    BisConnector(mock_http(handler)).fetch_many(
        [spec(id="a", key="WS_XRU/M.{area}..A", country="ARG"), spec(id="b", key="WS_XRU/M.{area}..A", country="BOL")],
        None)
    assert seen == ["/api/v2/data/dataflow/BIS/WS_XRU/1.0/M.AR+BO..A"]


def test_bis_full_load_starts_at_configured_year():
    params = {}

    def handler(request):
        params.update(request.url.params)
        return httpx.Response(200, text=csv_fixture("bis_cpi.csv"))

    BisConnector(mock_http(handler)).fetch(spec(key="WS_LONG_CPI/M.{area}.771"), None)
    assert params["startPeriod"] == "2010-01"


def test_bis_values_normalize_to_monthly_observations():
    c = BisConnector(mock_http(lambda r: httpx.Response(200, text=csv_fixture("bis_xru.csv"))))
    raw = c.fetch(spec(key="WS_XRU/M.{area}..A", country="ARG"), None)
    obs = normalize(raw, "M")
    assert obs[0] == Observation("2026-03-01", pytest.approx(1396.338715))
    assert obs[-1].date == "2026-10-01" and obs[-1].value == pytest.approx(1525.0191428571)


def test_bis_rejects_unexpected_payload_and_bad_keys():
    html = BisConnector(mock_http(lambda r: httpx.Response(200, text="<html>mantenimiento</html>")))
    out = html.fetch_many([spec(id="a")], None)
    assert isinstance(out["a"], ConnectorError)
    with pytest.raises(ConnectorError):
        BisConnector(mock_http(lambda r: httpx.Response(200, text=""))).fetch(spec(key="sin-area"), None)


def test_bis_http_error_is_reported_per_series():
    c = BisConnector(mock_http(lambda r: httpx.Response(404, text="nope")))
    out = c.fetch_many([spec(id="a"), spec(id="b", country="CHL")], None)
    assert all(isinstance(v, ConnectorError) for v in out.values())


# ---------------------------------------------------------------- derivada: variación interanual

def test_yoy_pct_only_where_the_same_month_of_last_year_exists():
    pts = [("2025-01-01", 100.0), ("2025-02-01", 110.0), ("2025-04-01", 120.0),
           ("2026-01-01", 150.0), ("2026-02-01", 99.0), ("2026-03-01", 130.0), ("2026-04-01", 108.0)]
    out = {o.date: o.value for o in derive.compute_yoy_pct(pts)}
    assert out == {"2026-01-01": pytest.approx(50.0), "2026-02-01": pytest.approx(-10.0),
                   "2026-04-01": pytest.approx(-10.0)}  # marzo de 2025 no existe: no se calcula


# ---------------------------------------------------------------- catálogo

def test_catalog_has_the_regional_countries_and_only_published_series(catalog):
    ids = {s.id for s in catalog.series}
    for c in ("ury", "pry", "bol", "per", "col"):
        for ind in ("gdp-growth", "inflation-avg", "unemployment", "gov-debt", "current-account", "fx-usd", "fx-var-12m"):
            assert f"{c}-{ind}" in ids
    # el BIS no publica estas tasas ni la inflación mensual: no se piden series que van a fallar
    for c in ("ury", "pry", "bol"):
        assert f"{c}-policy-rate" not in ids and f"{c}-cpi-yoy" not in ids
    for c in ("arg", "bra", "chl", "col", "mex", "per"):
        assert f"{c}-policy-rate" in ids and f"{c}-cpi-yoy" in ids
    assert "usa-fx-usd" not in ids


def test_catalog_derived_inputs_are_expanded_per_country(catalog):
    s = catalog.get("bol-fx-var-12m")
    assert s.source == "derived" and s.formula == "yoy_pct" and dict(s.inputs) == {"level": "bol-fx-usd"}
    assert catalog.get("bol-fx-usd").key == "WS_XRU/M.{area}..A"
    assert catalog.get("arg-policy-rate").source_url == "https://data.bis.org/topics/CBPOL"


def test_regional_block_is_consistent_with_the_catalog(catalog):
    reg = catalog.regional
    assert reg["default_country"] in reg["countries"] and "ARG" in reg["countries"]
    assert {"BRA", "CHL", "URY", "PRY", "BOL", "PER", "COL", "MEX"} <= set(reg["countries"])
    assert all(c in catalog.countries for c in reg["countries"])


def test_regional_block_rejects_unknown_series(tmp_path):
    import yaml

    raw = yaml.safe_load((FIXTURES.parent.parent / "config" / "series.yaml").read_text(encoding="utf-8"))
    raw["regional"]["indicators"][0]["series"] = {"ARG": "no-existe"}
    p = tmp_path / "s.yaml"
    p.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError, match="no-existe"):
        load_catalog(p)


# ---------------------------------------------------------------- ingesta + derivadas, de punta a punta

def test_ingest_bis_then_derive_fx_variation(conn, catalog):
    # 14 meses sintéticos (solo para este test) para tener un mismo mes de un año atrás
    rows = ["FREQ,REF_AREA,CURRENCY,COLLECTION,UNIT_MULT,DECIMALS,AVAILABILITY,TITLE,TIME_PERIOD,OBS_VALUE,OBS_STATUS,OBS_PRE_BREAK,OBS_CONF"]
    months = [f"2025-{m:02d}" for m in range(9, 13)] + [f"2026-{m:02d}" for m in range(1, 11)]
    for i, p in enumerate(months):
        rows.append(f"M,BR,BRL,A,0,6,A, t,{p},{5.0 + 0.1 * i},A,,F")
    text = "\n".join(rows)
    c = BisConnector(mock_http(lambda r: httpx.Response(200, text=text)))
    res = ingest.run(catalog, conn, connectors={"bis": c}, series_ids=["bra-fx-usd"])
    assert res["errors"] == 0
    assert db.last_date(conn, "bra-fx-usd") == "2026-10-01"
    d = derive.run(conn, catalog, series_ids=["bra-fx-usd"])
    assert d["series_ok"] == 1
    v = conn.execute("SELECT date, value FROM observations WHERE series_id = ? ORDER BY date", ("bra-fx-var-12m",)).fetchall()
    assert [r["date"] for r in v] == [f"2026-{m:02d}-01" for m in range(9, 11)]
    first = conn.execute("SELECT value FROM observations WHERE series_id = ? AND date = ?", ("bra-fx-usd", "2025-09-01")).fetchone()
    last = conn.execute("SELECT value FROM observations WHERE series_id = ? AND date = ?", ("bra-fx-usd", "2026-09-01")).fetchone()
    assert v[0]["value"] == pytest.approx((last["value"] / first["value"] - 1) * 100)


# ---------------------------------------------------------------- panel

def put(conn, sid, *pts):
    db.upsert_observations(conn, sid, [Observation(d, v) for d, v in pts])


@pytest.fixture
def loaded(conn, catalog):
    db.sync_catalog(conn, catalog)
    put(conn, "arg-cpi-yoy", ("2026-08-01", 33.6), ("2026-09-01", 33.5))
    put(conn, "bra-cpi-yoy", ("2026-09-01", 4.5), ("2026-10-01", 4.6))
    put(conn, "chl-cpi-yoy", ("2026-10-01", 4.5))
    put(conn, "mex-cpi-yoy", ("2026-10-01", 3.7))
    put(conn, "arg-policy-rate", ("2025-05-01", 29.5), ("2025-06-01", 29.0))   # dato vencido
    put(conn, "bra-policy-rate", ("2026-10-01", 13.75))
    put(conn, "chl-policy-rate", ("2026-10-01", 4.5))
    put(conn, "arg-gdp-growth", ("2025-01-01", 4.4), ("2026-01-01", 2.1))
    put(conn, "bra-gdp-growth", ("2026-01-01", 2.2))
    put(conn, "ury-gdp-growth", ("2025-01-01", 1.9))
    put(conn, "arg-riesgo-pais", ("2026-11-27", 960.0))
    put(conn, "bra-fx-usd", ("2025-09-01", 4.0), ("2025-10-01", 4.0), ("2026-09-01", 5.0), ("2026-10-01", 5.1))
    derive.run(conn, catalog)
    return conn


def indicator(data, name):
    return next(i for i in data["indicators"] if i["indicator"] == name)


def test_panel_ranks_current_data_and_marks_missing_countries(loaded, catalog):
    data = regional.panel(loaded, catalog, today=TODAY)
    cpi = indicator(data, "cpi_yoy")
    assert [r["country"] for r in cpi["ranking"]] == ["ARG", "BRA", "CHL", "MEX"]
    assert [r["rank"] for r in cpi["ranking"]] == [1, 2, 3, 4]
    assert cpi["arg_rank"] == 1 and cpi["n"] == 4 and cpi["mixed_dates"]
    # sin serie en el catálogo (el BIS no publica estos países): vacío, sin valor inventado
    for c in ("URY", "PRY", "BOL"):
        cell = cpi["cells"][c]
        assert cell["value"] is None and cell["has_series"] is False
    # con serie pero sin datos cargados todavía
    assert cpi["cells"]["PER"]["value"] is None and cpi["cells"]["PER"]["has_series"] is True
    assert set(cpi["missing"]) == {"URY", "PRY", "BOL", "PER", "COL"}
    assert cpi["frequency"] == "M" and cpi["unit"] == "% interanual"
    assert cpi["cells"]["ARG"]["source"] == "BIS" and cpi["cells"]["ARG"]["date"] == "2026-09-01"


def test_stale_value_is_shown_but_left_out_of_the_ranking(loaded, catalog):
    pol = indicator(regional.panel(loaded, catalog, today=TODAY), "policy_rate")
    assert [r["country"] for r in pol["ranking"]] == ["BRA", "CHL"]
    assert [c["country"] for c in pol["lagging"]] == ["ARG"]
    assert pol["cells"]["ARG"]["value"] == 29.0 and pol["cells"]["ARG"]["lagging"] is True
    assert pol["arg_rank"] is None
    assert "ARG" in pol["country_notes"]


def test_imf_current_year_is_flagged_as_estimate(loaded, catalog):
    gdp = indicator(regional.panel(loaded, catalog, today=TODAY), "gdp_growth")
    assert gdp["cells"]["ARG"]["estimate"] is True and gdp["cells"]["ARG"]["date"] == "2026-01-01"
    assert gdp["cells"]["URY"]["estimate"] is False and gdp["cells"]["URY"]["date"] == "2025-01-01"
    assert gdp["frequency"] == "A"
    # URY quedó un año atrás: es anual, así que no se lo considera rezagado
    assert gdp["cells"]["URY"]["lagging"] is False and gdp["mixed_dates"] is True


def test_series_override_and_derived_label(loaded, catalog):
    data = regional.panel(loaded, catalog, today=TODAY)
    embi = indicator(data, "embi")
    assert embi["cells"]["ARG"]["value"] == 960.0 and embi["n"] == 1 and embi["frequency"] == "D"
    assert all(embi["cells"][c]["value"] is None for c in ("BRA", "CHL", "MEX"))
    fx = indicator(data, "fx_var_12m")
    assert fx["cells"]["BRA"]["source"] == "Calculado sobre BIS"
    assert fx["cells"]["BRA"]["value"] == pytest.approx(27.5) and fx["cells"]["BRA"]["date"] == "2026-10-01"
    assert fx["cells"]["CHL"]["value"] is None  # sin datos del tipo de cambio: no hay variación


def test_versus_does_not_subtract_stale_or_missing_data(loaded, catalog):
    data = regional.panel(loaded, catalog, today=TODAY)
    rows = {r["indicator"]: r for r in regional.versus(data, "BRA")}
    assert rows["cpi_yoy"]["diff"] == pytest.approx(33.5 - 4.6) and rows["cpi_yoy"]["same_date"] is False
    assert rows["cpi_yoy"]["diff_unit"] == "pp"
    assert rows["policy_rate"]["diff"] is None and rows["policy_rate"]["diff_note"] == "dato vencido"
    assert rows["embi"]["diff"] is None and rows["embi"]["other"]["value"] is None
    assert rows["gdp_growth"]["diff"] == pytest.approx(2.1 - 2.2) and rows["gdp_growth"]["same_date"] is True
    assert rows["embi"]["diff_unit"] == "pb"
    assert "ARG" in rows["policy_rate"]["country_notes"]


def test_history_filters_countries_and_start(loaded, catalog):
    h = regional.history(loaded, catalog, "cpi_yoy", ["ARG", "URY", "XXX"], "2026-09-01", today=TODAY)
    assert set(h["series"]) == {"ARG", "URY"}
    assert [p["date"] for p in h["series"]["ARG"]["points"]] == ["2026-09-01"]
    assert h["series"]["URY"] == {"series_id": None, "points": []}
    assert h["frequency"] == "M" and h["start"] == "2026-09-01"
    assert regional.history(loaded, catalog, "nada", None) is None
    default = regional.history(loaded, catalog, "gdp_growth", ["ARG"], today=TODAY)
    assert default["start"] == "2005-01-01"
    assert regional.history(loaded, catalog, "cpi_yoy", ["ARG"], today=TODAY)["start"] == "2016-11-29"


# ---------------------------------------------------------------- API y página

@pytest.fixture
def client(loaded, db_target):
    loaded.commit()
    from macro.web.app import app

    return TestClient(app)


def test_regional_api_matrix(client):
    r = client.get("/api/regional")
    assert r.status_code == 200
    d = r.json()
    assert [c["code"] for c in d["countries"]][0] == "ARG" and d["default_country"] == "BRA"
    assert len(d["indicators"]) == 9
    cpi = next(i for i in d["indicators"] if i["indicator"] == "cpi_yoy")
    assert cpi["cells"]["URY"]["value"] is None
    assert cpi["ranking"][0]["country"] == "ARG" and cpi["ranking"][0]["rank"] == 1
    assert cpi["cells"]["BRA"]["date"] == "2026-10-01" and cpi["cells"]["BRA"]["frequency"] == "M"


def test_regional_api_vs_and_indicator(client):
    vs = client.get("/api/regional/vs/bra").json()
    assert vs["country"] == "BRA" and vs["name"] == "Brasil" and len(vs["rows"]) == 9
    assert client.get("/api/regional/vs/usa").status_code == 404
    h = client.get("/api/regional/cpi_yoy", params={"countries": "arg,bra", "start": "2026-01-01"}).json()
    assert set(h["series"]) == {"ARG", "BRA"} and h["series"]["BRA"]["points"][-1] == {"date": "2026-10-01", "value": 4.6}
    assert client.get("/api/regional/nada").status_code == 404
    assert client.get("/api/regional/cpi_yoy", params={"start": "ayer"}).status_code == 422


def test_regional_pages_render_and_fall_back_on_bad_params(client):
    r = client.get("/paises")
    assert r.status_code == 200 and "Argentina y Brasil, lado a lado" in r.text
    r = client.get("/paises", params={"pais": "ury", "indicador": "cpi_yoy"})
    assert r.status_code == 200 and "Argentina y Uruguay, lado a lado" in r.text
    assert "La fuente no publica este país: no hay serie." in r.text
    assert "Sin datos cargados todavía." in r.text            # Perú y Colombia tienen serie pero no datos
    assert "Fuera del ranking: dato vencido" not in r.text     # eso solo pasa con la tasa de política
    r = client.get("/paises", params={"pais": "arg", "indicador": "policy_rate"})
    assert r.status_code == 200 and "Argentina y Brasil" in r.text   # Argentina no se compara con Argentina
    assert "Fuera del ranking: dato vencido" in r.text and "demasiado viejo" in r.text
    assert client.get("/paises", params={"pais": "zzz", "indicador": "nada"}).status_code == 200
    assert 'href="/paises"' in client.get("/").text
