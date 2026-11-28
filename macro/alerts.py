"""Novedades: avisos cuando una corrida de ingesta detecta un dato nuevo o una revisión.

Reglas (están acá y no en la ingesta para poder probarlas solas):

* Carga inicial: si la serie no tenía datos antes de la corrida, no se genera nada.
  Cargar diez años de historia no es una novedad.
* Dato nuevo: observaciones con fecha posterior a la última que había. Si llegan
  varias juntas (por ejemplo, el lunes después de un fin de semana), se guarda una
  sola novedad con la última y la cantidad en `n_new`.
* Revisión: una observación que ya existía y cambió de valor. Se guardan como máximo
  las MAX_REVISIONS más recientes por serie y corrida.
* No se avisan revisiones de las series derivadas (son consecuencia de la revisión de
  un insumo, que ya tiene su aviso) ni de Yahoo Finance (la última barra diaria cambia
  durante el día y no es una revisión de la fuente).
* Rellenar huecos viejos (una fecha anterior a la última) tampoco es una novedad.
"""

from __future__ import annotations

import sqlite3
from xml.sax.saxutils import escape

from . import db
from .catalog import SeriesSpec
from .fmt import fmt_change, fmt_date, fmt_num
from .queries import change

MAX_REVISIONS = 5
NO_REVISION_ALERTS = {"derived", "yahoo"}


def record(
    conn: sqlite3.Connection,
    run_id: int | None,
    spec: SeriesSpec,
    events: list,
    prev_last: str | None,
) -> int:
    """Convierte los eventos del upsert en filas de `releases`. Devuelve cuántas guardó."""
    if prev_last is None or not events:
        return 0
    now = db.utcnow()
    rows: list[tuple] = []

    new = [e for e in events if e[0] == "new" and e[1] > prev_last]
    if new:
        _, d, v, _ = max(new, key=lambda e: e[1])
        prev = conn.execute(
            "SELECT date, value FROM observations WHERE series_id = ? AND date < ? ORDER BY date DESC LIMIT 1",
            (spec.id, d),
        ).fetchone()
        rows.append((run_id, spec.id, "new", d, v, prev["date"] if prev else None,
                     prev["value"] if prev else None, len(new), now))

    if spec.source not in NO_REVISION_ALERTS:
        revs = sorted((e for e in events if e[0] == "revision"), key=lambda e: e[1], reverse=True)
        for _, d, v, old in revs[:MAX_REVISIONS]:
            rows.append((run_id, spec.id, "revision", d, v, d, old, 1, now))

    if rows:
        with db.transaction(conn):
            conn.executemany(
                """INSERT INTO releases(run_id, series_id, kind, obs_date, value, prev_date,
                       prev_value, n_new, detected_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
    return len(rows)


def list_alerts(
    conn: sqlite3.Connection,
    limit: int = 100,
    kind: str | None = None,
    series_id: str | None = None,
    source: str | None = None,
    country: str | None = None,
    frequencies: list[str] | None = None,
    run_id: int | None = None,
    since: str | None = None,
) -> list[dict]:
    where, args = ["s.active = 1"], []
    for col, val in (("r.kind", kind), ("r.series_id", series_id), ("s.source_id", source),
                     ("s.country", country), ("r.run_id", run_id)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    if frequencies:
        where.append(f"s.frequency IN ({','.join('?' * len(frequencies))})")
        args += frequencies
    if since:
        where.append("r.detected_at >= ?")
        args.append(since)
    rows = conn.execute(
        f"""SELECT r.id, r.run_id, r.series_id, r.kind, r.obs_date, r.value, r.prev_date,
                   r.prev_value, r.n_new, r.detected_at,
                   s.name, s.unit, s.frequency, s.country, s.indicator, s.source_id,
                   so.short AS source_short
            FROM releases r JOIN series s ON s.id = r.series_id JOIN sources so ON so.id = s.source_id
            WHERE {' AND '.join(where)}
            ORDER BY r.detected_at DESC, r.id DESC LIMIT ?""",
        (*args, limit),
    ).fetchall()
    return [_decorate(dict(r)) for r in rows]


def _decorate(a: dict) -> dict:
    unit = a["unit"]
    val = f"{fmt_num(a['value'])} {unit}".strip()
    prev = f"{fmt_num(a['prev_value'])} {unit}".strip() if a["prev_value"] is not None else None
    when = fmt_date(a["obs_date"], a["frequency"])
    if a["kind"] == "new":
        a["title"] = f"{a['name']}: {val} ({when})"
        a["detail"] = f"Antes: {prev} ({fmt_date(a['prev_date'], a['frequency'])})." if prev else "Primer dato de la serie."
        if a["n_new"] > 1:
            a["detail"] += f" Llegaron {a['n_new']} datos nuevos juntos; se muestra el último."
    else:
        a["title"] = f"{a['name']}: {when} revisado a {val}"
        a["detail"] = f"Antes: {prev}."
    prev_obs = {"value": a["prev_value"]} if a["prev_value"] is not None else None
    a["change"] = change({"value": a["value"]}, prev_obs, unit)  # pp para tasas, % para niveles
    a["change_text"] = fmt_change(a["change"])
    a["link"] = f"/serie/{a['series_id']}"
    return a


def latest_run(conn: sqlite3.Connection) -> int | None:
    """Última corrida de ingesta. Los avisos se mandan solo de esta: si no detectó nada,
    no se repite lo de una corrida anterior."""
    r = conn.execute("SELECT MAX(id) AS r FROM ingestion_runs").fetchone()
    return r["r"]


# ---------- Atom ----------

def atom_feed(alerts: list[dict], base_url: str, title: str = "Macro Dashboard · Novedades") -> str:
    """Feed Atom 1.0. Los ids son estables (tag URI + id de la novedad)."""
    base = base_url.rstrip("/")
    updated = alerts[0]["detected_at"] if alerts else db.utcnow()
    out = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="es">',
        f"  <title>{escape(title)}</title>",
        "  <subtitle>Datos nuevos y revisiones detectados en cada actualización.</subtitle>",
        f'  <link href="{escape(base)}/novedades" rel="alternate" type="text/html"/>',
        f'  <link href="{escape(base)}/feed.atom" rel="self" type="application/atom+xml"/>',
        "  <id>tag:macro-dashboard,2026:novedades</id>",
        f"  <updated>{escape(updated)}</updated>",
    ]
    for a in alerts:
        kind = "Dato nuevo" if a["kind"] == "new" else "Revisión"
        body = f"{kind}. {a['detail']} Fuente: {a['source_short']}."
        out += [
            "  <entry>",
            f"    <title>{escape(a['title'])}</title>",
            f"    <id>tag:macro-dashboard,2026:release/{a['id']}</id>",
            f'    <link href="{escape(base + a["link"])}"/>',
            f"    <updated>{escape(a['detected_at'])}</updated>",
            f"    <summary>{escape(body)}</summary>",
            f'    <category term="{escape(a["kind"])}" label="{escape(kind)}"/>',
            "  </entry>",
        ]
    out.append("</feed>")
    return "\n".join(out) + "\n"
