from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from macro import calendario as cal
from macro import config, db
from macro.connectors.base import ConnectorError
from macro.normalize import Observation

from .conftest import FIXTURES, mock_http

INDEC = (FIXTURES / "indec_calendar.html").read_text(encoding="utf-8")
BCRA = (FIXTURES / "bcra_calendar.html").read_text(encoding="utf-8")
NOW = datetime(2026, 11, 28, 9, 0, tzinfo=cal.AR_TZ)


@pytest.mark.parametrize("title,expected", [
    ("Índice de precios al consumidor (IPC). Cobertura nacional. Octubre de 2026", "2026-10-01"),
    ("Estimador mensual de actividad económica (EMAE). Septiembre de 2026", "2026-09-01"),
    ("Mercado de trabajo. Tasas e indicadores socioeconómicos. Tercer trimestre de 2026", "2026-07-01"),
    ("Mercado de trabajo. Tasas e indicadores socioeconómicos. Cuarto trimestre de 2026.", "2026-10-01"),
    ("Mercado de trabajo. Indicadores de informalidad laboral (EPH). Cuarto trimestre de 2023 a cuarto trimestre de 2024.", None),
    ("Encuesta de Tendencia de Negocios. Expectativas noviembre de 2026-enero de 2027", None),
    ("Censo Nacional Agropecuario 2018. Resultados preliminares", None),
])
def test_parse_period(title, expected):
    assert cal.parse_period(title) == expected


def test_parse_indec_fixture():
    ev = cal.parse_indec(INDEC)
    assert ev and all(e.source == "indec" for e in ev)
    assert not any("no publicado" in e.title for e in ev)  # publicado = 0 se descarta
    ipc = next(e for e in ev if e.title.endswith("Cobertura nacional. Noviembre de 2026"))
    assert (ipc.date, ipc.time, ipc.period) == ("2026-12-15", "16:00", "2026-11-01")
    assert ev == sorted(ev, key=lambda e: (e.date, e.time or "", e.title))
    past = next(e for e in ev if e.title.endswith("Cobertura nacional. Octubre de 2026"))
    assert past.url.startswith("https://www.indec.gob.ar/uploads/")
    assert ipc.url == cal.SOURCES["indec"]["page"]
    assert len({e.id for e in ev}) == len(ev)


def test_parse_indec_fails_loudly_when_format_changes():
    with pytest.raises(ConnectorError, match="CalendarJson"):
        cal.parse_indec("<html>nada</html>")
    with pytest.raises(ConnectorError, match="JSON"):
        cal.parse_indec("var CalendarJson = '[{rota';\n")


def test_parse_bcra_fixture():
    ev = cal.parse_bcra(BCRA)
    assert len(ev) == 33 and all(e.source == "bcra" and e.time is None for e in ev)
    rem = next(e for e in ev if e.date == "2026-12-04")
    assert rem.title == "Relevamiento de Expectativas de Mercado (REM)" and rem.period == "2026-11-01"
    assert next(e for e in ev if e.date == "2026-11-05" and "REM" in e.title).period == "2026-10-01"
    assert next(e for e in ev if e.date == "2026-12-09").period is None
    assert next(e for e in ev if e.date == "2026-01-07").period == "2025-12-01"  # cruce de año


def test_fetch_source_sends_ajax_header_for_indec_only():
    seen = {}

    def handler(request):
        import httpx
        seen[str(request.url)] = request.headers.get("x-requested-with")
        return httpx.Response(200, text=INDEC if "indec" in request.url.host else BCRA)

    http = mock_http(handler)
    cal.fetch_source("indec", http)
    cal.fetch_source("bcra", http)
    assert seen["https://www.indec.gob.ar/Calendario/Fecha/0"] == "XMLHttpRequest"
    assert seen["https://www.bcra.gob.ar/calendario-de-informes/"] is None


def test_refresh_keeps_old_data_when_a_source_fails_and_handles_reschedules(conn):
    import httpx

    def ok(request):
        return httpx.Response(200, text=INDEC if "indec" in request.url.host else BCRA)

    res = cal.refresh(conn, http=mock_http(ok), today="2026-11-28")
    assert res["indec"]["events"] > 5 and res["bcra"]["events"] == 33
    n = conn.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0]

    # INDEC se cae: queda lo que había y se informa el error
    res = cal.refresh(conn, http=mock_http(lambda r: httpx.Response(503)), today="2026-11-28")
    assert "error" in res["indec"] and "error" in res["bcra"]
    assert conn.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0] == n

    # BCRA reprograma el REM del 4/12 al 10/12 y la fecha vieja desaparece; lo ya publicado se conserva
    moved = BCRA.replace("04 dic 2026", "10 dic 2026")
    cal.refresh(conn, ["bcra"], http=mock_http(lambda r: httpx.Response(200, text=moved)), today="2026-11-28")
    dates = [r[0] for r in conn.execute(
        "SELECT event_date FROM calendar_events WHERE source='bcra' AND title LIKE 'Relevamiento%' ORDER BY 1")]
    assert "2026-12-04" not in dates and "2026-12-10" in dates and "2026-11-05" in dates
    cov = {c["source"]: c for c in cal.coverage(conn)}
    assert cov["bcra"]["last_date"] == "2026-12-31" and cov["indec"]["n_events"] > 5


def test_empty_page_is_an_error_not_an_empty_calendar(conn):
    import httpx
    res = cal.refresh(conn, ["bcra"], http=mock_http(lambda r: httpx.Response(200, text="<html></html>")))
    assert "error" in res["bcra"]


@pytest.fixture
def loaded(conn, catalog):
    import httpx

    def ok(request):
        return httpx.Response(200, text=INDEC if "indec" in request.url.host else BCRA)

    db.sync_catalog(conn, catalog)
    cal.refresh(conn, http=mock_http(ok), today="2026-11-28")
    return conn


def by_title(events, fragment, date=None):
    return next(e for e in events if fragment in e["title"] and (date is None or e["date"] == date))


def test_status_released_pending_upcoming(loaded, catalog):
    conn = loaded
    # IPC de octubre ya cargado (con aviso) en una serie; EMAE de setiembre no; el IPC de octubre
    # se carga en las 3 series salvo el núcleo -> "parcial"
    db.upsert_observations(conn, "arg-inflacion-mensual", [Observation("2026-09-01", 1.9)])
    db.upsert_observations(conn, "arg-inflacion-interanual", [Observation("2026-09-01", 30.0)])
    events: list = []
    db.upsert_observations(conn, "arg-inflacion-mensual", [Observation("2026-10-01", 2.2)], events)
    from macro import alerts
    alerts.record(conn, db.start_run(conn, "incremental"), catalog.get("arg-inflacion-mensual"), events, "2026-09-01")
    db.upsert_observations(conn, "arg-inflacion-interanual", [Observation("2026-10-01", 31.0)])

    ev = cal.list_events(conn, catalog, "2026-11-01", "2026-12-31", only_linked=True, now=NOW)
    ipc = by_title(ev, "Cobertura nacional. Octubre", "2026-11-12")
    assert ipc["status"] == "parcial"
    loaded_by_series = {s["id"]: s["loaded"] for s in ipc["series"]}
    assert loaded_by_series == {"arg-inflacion-mensual": True, "arg-inflacion-interanual": True,
                                "arg-ipc-nucleo-yoy": False}
    assert next(s for s in ipc["series"] if s["id"] == "arg-inflacion-mensual")["detected_at"]
    assert next(s for s in ipc["series"] if s["id"] == "arg-inflacion-interanual")["detected_at"] is None

    emae = by_title(ev, "EMAE). Septiembre")
    assert emae["status"] == "pendiente" and emae["date"] < NOW.date().isoformat()
    assert by_title(ev, "Cobertura nacional. Noviembre")["status"] == "proximo"
    assert by_title(ev, "Relevamiento", "2026-11-05")["status"] == "pendiente"  # sin dato del REM en la base
    assert all(e["series"] for e in ev)

    db.upsert_observations(conn, "arg-ipc-nucleo-yoy", [Observation("2026-10-01", 2.0)])
    ev = cal.list_events(conn, catalog, "2026-11-12", "2026-11-12", only_linked=True, now=NOW)
    assert ev[0]["status"] == "cargado"


def test_unlinked_past_events_and_same_day_time(loaded, catalog):
    past = cal.list_events(loaded, catalog, "2026-11-01", "2026-11-27", now=NOW)
    unl = [e for e in past if not e["series"]]
    assert unl and all(e["status"] == "pasado" for e in unl)
    ipc = by_title(cal.list_events(loaded, catalog, "2026-12-15", "2026-12-15", now=NOW), "Cobertura nacional")
    assert ipc["status"] == "proximo"
    # el mismo día, antes de la hora de publicación: "hoy"; después: ya salió
    before = datetime(2026, 12, 15, 10, 0, tzinfo=cal.AR_TZ)
    after = datetime(2026, 12, 15, 17, 0, tzinfo=cal.AR_TZ)
    assert by_title(cal.list_events(loaded, catalog, "2026-12-15", "2026-12-15", now=before), "Cobertura nacional")["status"] == "hoy"
    assert by_title(cal.list_events(loaded, catalog, "2026-12-15", "2026-12-15", now=after), "Cobertura nacional")["status"] == "pendiente"


def test_filters(loaded, catalog):
    only_bcra = cal.list_events(loaded, catalog, source="bcra", now=NOW)
    assert only_bcra and {e["source"] for e in only_bcra} == {"bcra"}
    by_series = cal.list_events(loaded, catalog, series_id="arg-emae-desest", now=NOW)
    assert by_series and all("EMAE" in e["title"] for e in by_series)
    assert cal.list_events(loaded, catalog, q="canasta", now=NOW)
    assert len(cal.list_events(loaded, catalog, limit=3, now=NOW)) == 3
    desc = cal.list_events(loaded, catalog, "2026-11-01", "2026-12-31", now=NOW, descending=True)
    assert [e["date"] for e in desc] == sorted((e["date"] for e in desc), reverse=True)


def test_ics_output(loaded, catalog):
    ev = cal.list_events(loaded, catalog, "2026-12-01", "2026-12-31", now=NOW, only_linked=True)
    ics = cal.to_ics(ev)
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert ics.count("BEGIN:VEVENT") == ics.count("END:VEVENT") == len(ev) > 0
    # INDEC con hora (TZID) y BCRA de día completo
    assert "DTSTART;TZID=America/Argentina/Buenos_Aires:20261215T160000" in ics
    assert "DTSTART;VALUE=DATE:20261204" in ics and "DTEND;VALUE=DATE:20261205" in ics
    assert "UID:bcra-2026-12-04-" in ics and "TZOFFSETTO:-0300" in ics
    # las comas se escapan y las líneas dobladas se pueden desdoblar sin perder texto
    unfolded = ics.replace("\r\n ", "")
    assert "SUMMARY:INDEC: Índice de precios al consumidor (IPC). Cobertura nacional. Noviembre de 2026" in unfolded
    assert "Fecha prevista\\; el BCRA puede reprogramarla" in unfolded


@pytest.fixture
def client(tmp_path, monkeypatch, loaded):
    loaded.commit()
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(cal, "now_ar", lambda: NOW)
    from macro.web import app as appmod
    return TestClient(appmod.app)


def test_calendar_api_and_pages(client):
    r = client.get("/api/calendar", params={"linked": "true", "to": "2026-12-31"}).json()
    assert {s["source"] for s in r["sources"]} == {"indec", "bcra"}
    assert r["events"] and all(e["date"] >= "2026-11-28" for e in r["events"])
    assert all(e["series"] for e in r["events"])
    assert client.get("/api/calendar", params={"source": "otra"}).status_code == 422
    ics = client.get("/calendario.ics", params={"source": "bcra"})
    assert ics.headers["content-type"].startswith("text/calendar") and "BEGIN:VEVENT" in ics.text
    assert "SUMMARY:INDEC" not in ics.text and "SUMMARY:BCRA" in ics.text
    for path in ["/calendario", "/calendario?fuente=bcra&series=1", "/calendario?mes=2026-12", "/calendario?mes=basura", "/"]:
        assert client.get(path).status_code == 200
    html = client.get("/calendario?mes=2026-12").text
    assert "Índice de precios al consumidor (IPC)" in html and "/serie/arg-inflacion-mensual" in html
    assert "no publica un calendario de reuniones" in html
