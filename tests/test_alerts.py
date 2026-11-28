import xml.etree.ElementTree as ET

import httpx
import pytest
from fastapi.testclient import TestClient

from macro import alerts, config, db, ingest, notify
from macro.catalog import SeriesSpec
from macro.normalize import Observation

from .test_ingest_and_db import FakeConnector, make_catalog


def rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM releases ORDER BY id")]


def test_first_load_is_not_news_then_new_and_revised_are(conn):
    cat = make_catalog()
    fake = FakeConnector({"ok-m": [("2026-01-01", 1.0), ("2026-02-01", 2.0), ("2026-03-01", 3.0)],
                          "broken": [("2026-01-01", 1.0)]})
    t1 = ingest.run(catalog=cat, conn=conn, connectors={"fake": fake})
    assert t1["alerts"] == 0 and rows(conn) == []

    # llegan dos meses juntos, se revisa marzo y aparece un dato viejo que faltaba
    fake.data["ok-m"] = [("2025-12-01", 0.5), ("2026-01-01", 1.0), ("2026-02-01", 2.0), ("2026-03-01", 3.5),
                         ("2026-04-01", 4.0), ("2026-05-01", 5.0)]
    t2 = ingest.run(catalog=cat, conn=conn, connectors={"fake": fake})
    got = rows(conn)
    assert t2["alerts"] == len(got) == 2
    new = next(r for r in got if r["kind"] == "new")
    assert (new["series_id"], new["obs_date"], new["value"], new["n_new"]) == ("ok-m", "2026-05-01", 5.0, 2)
    assert (new["prev_date"], new["prev_value"]) == ("2026-04-01", 4.0)
    rev = next(r for r in got if r["kind"] == "revision")
    assert (rev["obs_date"], rev["value"], rev["prev_value"]) == ("2026-03-01", 3.5, 3.0)
    assert rev["run_id"] == t2["run_id"] == new["run_id"]

    # repetir la corrida no duplica nada
    ingest.run(catalog=cat, conn=conn, connectors={"fake": fake})
    assert len(rows(conn)) == 2


def spec(source="bcra", freq="M"):
    return SeriesSpec("x", source, "k", "ARG", "ind", "Cat", "Serie X", "%", freq)


@pytest.mark.parametrize("source,expected", [("bcra", 2), ("yahoo", 1), ("derived", 1)])
def test_revision_alert_rules(conn, source, expected):
    from macro.catalog import Catalog, SourceSpec
    srcs = {s: SourceSpec(s, s, "https://x", True, s) for s in ("bcra", "yahoo", "derived")}
    sp = spec(source)
    db.sync_catalog(conn, Catalog(srcs, {"ARG": "Argentina"}, [sp]))
    db.upsert_observations(conn, "x", [Observation("2026-01-01", 1.0)])
    events: list = []
    db.upsert_observations(conn, "x", [Observation("2026-01-01", 1.5), Observation("2026-02-01", 2.0)], events)
    assert alerts.record(conn, db.start_run(conn, "incremental"), sp, events, "2026-01-01") == expected


def test_revisions_are_capped_per_series_and_run(conn):
    from macro.catalog import Catalog, SourceSpec
    sp = spec()
    db.sync_catalog(conn, Catalog({"bcra": SourceSpec("bcra", "BCRA", "https://x", True, "BCRA")},
                                  {"ARG": "Argentina"}, [sp]))
    db.upsert_observations(conn, "x", [Observation(f"2026-{m:02d}-01", 1.0) for m in range(1, 10)])
    events: list = []
    db.upsert_observations(conn, "x", [Observation(f"2026-{m:02d}-01", 2.0) for m in range(1, 10)], events)
    assert alerts.record(conn, db.start_run(conn, "incremental"), sp, events, "2026-09-01") == alerts.MAX_REVISIONS
    assert {r["obs_date"] for r in rows(conn)} == {f"2026-{m:02d}-01" for m in range(5, 10)}


# ---------- API, feed y página ----------

@pytest.fixture
def client(tmp_path, monkeypatch, catalog):
    path = tmp_path / "news.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    conn = db.connect(path)
    db.init_db(conn)
    db.sync_catalog(conn, catalog)
    run_id = db.start_run(conn, "incremental")
    for sid, kind, d, v, pd, pv in [
        ("arg-inflacion-mensual", "new", "2026-10-01", 2.2, "2026-09-01", 1.9),
        ("arg-reservas", "new", "2026-11-25", 110.0, "2026-11-24", 100.0),
        ("arg-emae-desest", "revision", "2026-07-01", 150.5, "2026-07-01", 150.0),
    ]:
        conn.execute(
            "INSERT INTO releases(run_id, series_id, kind, obs_date, value, prev_date, prev_value, n_new, detected_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)", (run_id, sid, kind, d, v, pd, pv, "2026-11-28T10:00:00+00:00"))
    conn.commit()
    conn.close()
    from macro.web.app import app

    return TestClient(app)


def test_api_alerts_filters(client):
    allr = client.get("/api/alerts").json()
    assert len(allr) == 3
    first = next(a for a in allr if a["series_id"] == "arg-inflacion-mensual")
    assert first["title"] == "Inflación mensual (IPC): 2,20 % (oct 2026)"
    assert first["detail"].startswith("Antes: 1,90 %") and first["change_text"] == "+0,30 pp" and first["change"]["kind"] == "pp"
    assert first["link"] == "/serie/arg-inflacion-mensual"
    assert {a["series_id"] for a in client.get("/api/alerts", params={"freq": "M"}).json()} == {
        "arg-inflacion-mensual", "arg-emae-desest"}
    assert len(client.get("/api/alerts", params={"kind": "revision"}).json()) == 1
    assert client.get("/api/alerts", params={"kind": "otra"}).status_code == 422


def test_atom_feed_is_valid_and_hides_daily_by_default(client):
    r = client.get("/feed.atom")
    assert r.headers["content-type"].startswith("application/atom+xml")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(r.content)
    entries = root.findall("a:entry", ns)
    assert len(entries) == 2
    assert all(e.find("a:link", ns).get("href").startswith("http://testserver/serie/") for e in entries)
    assert len({e.find("a:id", ns).text for e in entries}) == 2
    assert len(ET.fromstring(client.get("/feed.atom?diarias=1").content).findall("a:entry", ns)) == 3


def test_news_page_and_home_render(client):
    html = client.get("/novedades").text
    assert "Inflación mensual (IPC)" in html and "Reservas" not in html
    assert "Reservas" in client.get("/novedades?diarias=1").text
    assert "Inflación mensual" in client.get("/").text


# ---------- avisos ----------

def seeded(conn, catalog):
    db.sync_catalog(conn, catalog)
    run_id = db.start_run(conn, "incremental")
    for sid, kind, d, v, pv in [("arg-inflacion-mensual", "new", "2026-10-01", 2.2, 1.9),
                                ("arg-reservas", "new", "2026-11-25", 110.0, 100.0),
                                ("arg-emae-desest", "revision", "2026-07-01", 150.5, 150.0)]:
        conn.execute("INSERT INTO releases(run_id, series_id, kind, obs_date, value, prev_date, prev_value, n_new,"
                     " detected_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                     (run_id, sid, kind, d, v, d, pv, "2026-11-28T10:00:00+00:00"))
    conn.commit()
    return run_id


def test_notify_summary_file_and_no_channels(conn, catalog, tmp_path, monkeypatch):
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST", "ALERT_EMAIL_TO", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(k, raising=False)
    seeded(conn, catalog)
    out = tmp_path / "summary.md"
    res = notify.notify(conn, out=str(out), base_url="https://example.org")
    assert res["alerts"] == 2 and res["channels"] == ["archivo"]
    md = out.read_text(encoding="utf-8")
    assert "### Datos nuevos" in md and "### Revisiones" in md
    assert "[Inflación mensual (IPC): 2,20 % (oct 2026)](https://example.org/serie/arg-inflacion-mensual)" in md
    assert "Reservas" not in md  # diaria: queda afuera
    assert "Reservas" in notify.render_markdown(notify.select(conn, include_daily=True)[1])


def test_notify_does_nothing_when_last_run_found_nothing(conn, catalog, tmp_path):
    seeded(conn, catalog)
    db.start_run(conn, "incremental")  # corrida posterior sin novedades
    out = tmp_path / "summary.md"
    res = notify.notify(conn, out=str(out))
    assert res["alerts"] == 0 and not out.exists()


def test_notify_telegram_and_email_and_job_summary(conn, catalog, tmp_path, monkeypatch):
    seeded(conn, catalog)
    sent = []

    def handler(request: httpx.Request):
        sent.append(request)
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TKN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("ALERT_EMAIL_TO", "yo@example.org")
    summary = tmp_path / "step.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    mails = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            mails.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            mails.append(("tls",))

        def login(self, u, p):
            mails.append(("login", u))

        def send_message(self, msg):
            mails.append(("send", msg["To"], msg["Subject"]))

    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = notify.notify(conn, telegram_client=client)
    assert res["channels"] == ["job-summary", "telegram", "email"]
    assert sent[0].url.path == "/botTKN/sendMessage" and b'"chat_id":"42"' in sent[0].content.replace(b" ", b"")
    assert ("send", "yo@example.org", "Macro Dashboard: 2 novedades de datos") in mails
    assert "Inflación mensual" in summary.read_text(encoding="utf-8")


def test_a_failing_channel_does_not_break_the_others(conn, catalog, monkeypatch):
    seeded(conn, catalog)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("ALERT_EMAIL_TO", "yo@example.org")
    boom = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    monkeypatch.setattr(notify.smtplib, "SMTP", lambda *a, **k: (_ for _ in ()).throw(OSError("sin red")))
    res = notify.notify(conn, telegram_client=boom)
    assert res["alerts"] == 2 and res["channels"] == []
