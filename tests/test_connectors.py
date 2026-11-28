from datetime import date

import httpx
import pandas as pd
import pytest

from macro.catalog import SeriesSpec
from macro.connectors import REGISTRY
from macro.connectors.base import ConnectorError, ConnectorUnavailable
from macro.connectors.bcra import BcraConnector
from macro.connectors.datos_gob_ar import DatosGobArConnector
from macro.connectors.fred import FredConnector
from macro.connectors.imf import ImfConnector
from macro.connectors.worldbank import WorldBankConnector
from macro.connectors.yahoo import YahooConnector

from .conftest import fixture, mock_http


def spec(**kw) -> SeriesSpec:
    base = dict(id="x", source="s", key="k", country="ARG", indicator="i", category="c",
                name="n", unit="%", frequency="M")
    base.update(kw)
    return SeriesSpec(**base)


def test_registry_has_one_connector_per_source(catalog):
    # "derived" es una fuente lógica, sin conector: las series se calculan en macro.derive.
    assert set(REGISTRY) == set(catalog.sources) - {"derived"}


def test_datos_gob_ar_parses_and_sends_params():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(dict(req.url.params))
        return httpx.Response(200, json=fixture("datos_gob_ar.json"))

    c = DatosGobArConnector(http=mock_http(handler))
    pts = c.fetch(spec(key="143.3_NO_PR_2004_A_31"), date(2026, 1, 1))
    assert pts[0] == ("2026-05-01", 148.1)
    assert len(pts) == 4  # el nulo lo descarta la normalización, no el conector
    assert seen["ids"] == "143.3_NO_PR_2004_A_31"
    assert seen["start_date"] == "2026-01-01"


def test_datos_gob_ar_error_payload():
    c = DatosGobArConnector(http=mock_http(lambda r: httpx.Response(200, json={"errors": [{"error": "bad id"}]})))
    with pytest.raises(ConnectorError):
        c.fetch(spec(key="nope"), None)


def test_bcra_parses_detalle():
    c = BcraConnector(http=mock_http(lambda r: httpx.Response(200, json=fixture("bcra.json"))))
    pts = c.fetch(spec(key="1", frequency="D"), date(2026, 11, 1))
    assert ("2026-11-25", 48748.0) in pts and len(pts) == 3


def test_worldbank_batches_countries_in_one_request():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, json=fixture("worldbank.json"))

    c = WorldBankConnector(http=mock_http(handler))
    specs = [spec(id="arg", key="FP.CPI.TOTL.ZG", country="ARG", frequency="A"),
             spec(id="bra", key="FP.CPI.TOTL.ZG", country="BRA", frequency="A")]
    out = c.fetch_many(specs, None)
    assert len(calls) == 1 and "ARG;BRA" in calls[0]
    assert out["arg"] == [("2025", None), ("2024", 219.88)]
    assert out["bra"] == [("2025", 5.1), ("2024", 4.4)]


def test_worldbank_error_message():
    c = WorldBankConnector(http=mock_http(
        lambda r: httpx.Response(200, json=[{"message": [{"value": "Invalid indicator"}]}])))
    out = c.fetch_many([spec(key="BAD", frequency="A")], None)
    assert isinstance(out["x"], ConnectorError)


def test_imf_filters_countries_and_drops_projections():
    c = ImfConnector(http=mock_http(lambda r: httpx.Response(200, json=fixture("imf.json"))), max_year=2026)
    out = c.fetch_many([spec(id="arg", key="NGDP_RPCH", country="ARG", frequency="A"),
                        spec(id="chl", key="NGDP_RPCH", country="CHL", frequency="A")], None)
    years = [y for y, _ in out["arg"]]
    assert "2027" not in years and "2030" not in years and "2026" in years
    assert out["chl"] == []


def test_fred_degrades_without_key():
    c = FredConnector(http=mock_http(lambda r: httpx.Response(500)), api_key="")
    with pytest.raises(ConnectorUnavailable):
        c.check_available()


def test_fred_parses_and_passes_units():
    seen = {}

    def handler(req):
        seen.update(dict(req.url.params))
        return httpx.Response(200, json=fixture("fred.json"))

    c = FredConnector(http=mock_http(handler), api_key="test")
    pts = c.fetch(spec(key="CPIAUCSL:pc1"), None)
    assert seen["series_id"] == "CPIAUCSL" and seen["units"] == "pc1"
    assert ("2026-09-01", ".") in pts


def test_yahoo_with_fake_downloader():
    idx = pd.to_datetime(["2026-11-25", "2026-11-26"]).tz_localize("America/New_York")
    df = pd.DataFrame({"Close": [100.0, 101.5]}, index=idx)
    c = YahooConnector(downloader=lambda t, s: df)
    assert c.fetch(spec(key="^GSPC", frequency="D"), None) == [("2026-11-25", 100.0), ("2026-11-26", 101.5)]


def test_http_retries_on_5xx_then_succeeds():
    attempts = {"n": 0}

    def handler(req):
        attempts["n"] += 1
        return httpx.Response(503) if attempts["n"] < 3 else httpx.Response(200, json={"ok": True})

    assert mock_http(handler).get_json("https://example.org") == {"ok": True}
    assert attempts["n"] == 3


def test_http_does_not_retry_on_404():
    attempts = {"n": 0}

    def handler(req):
        attempts["n"] += 1
        return httpx.Response(404, text="not found")

    with pytest.raises(ConnectorError):
        mock_http(handler).get_json("https://example.org")
    assert attempts["n"] == 1


def test_http_gives_up_after_max_retries():
    with pytest.raises(ConnectorError):
        mock_http(lambda r: httpx.Response(429)).get_json("https://example.org")


def test_registry_includes_argentinadatos_and_skips_derived(catalog):
    from macro.connectors import REGISTRY
    assert "argentinadatos" in REGISTRY
    assert "derived" not in REGISTRY
    assert set(REGISTRY) <= set(catalog.sources)
    assert "derived" in catalog.sources


def test_argentinadatos_batches_fx_and_uses_venta():
    from macro.connectors.argentinadatos import ArgentinaDatosConnector

    calls = []

    def handler(req: httpx.Request):
        calls.append(str(req.url))
        if "cotizaciones/dolares" in str(req.url) and "riesgo" not in str(req.url):
            return httpx.Response(200, json=fixture("argentinadatos_dolares.json"))
        raise AssertionError(req.url)

    c = ArgentinaDatosConnector(http=mock_http(handler))
    specs = [
        spec(id="blue", key="dolares/blue", frequency="D"),
        spec(id="mep", key="dolares/bolsa", frequency="D"),
        spec(id="ccl", key="dolares/contadoconliqui", frequency="D"),
    ]
    out = c.fetch_many(specs, date(2024, 1, 3))
    assert len(calls) == 1
    assert out["blue"] == [("2024-01-03", 1230), ("2024-01-04", None)]
    assert out["mep"] == [("2024-01-03", 1020)]
    assert out["ccl"] == []  # el único CCL es del 2, filtrado por start


def test_argentinadatos_riesgo_pais():
    from macro.connectors.argentinadatos import ArgentinaDatosConnector

    c = ArgentinaDatosConnector(http=mock_http(
        lambda r: httpx.Response(200, json=fixture("argentinadatos_riesgo.json"))))
    pts = c.fetch(spec(id="rp", key="finanzas/riesgo-pais", frequency="D"), None)
    assert pts == [("2024-01-02", 1900), ("2024-01-03", 1850), ("2024-01-04", None)]
