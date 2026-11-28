"""Orquestador de la ingesta.

Uso:
    python -m macro.ingest            # incremental
    python -m macro.ingest --full     # historia completa desde MACRO_FULL_LOAD_START
    python -m macro.ingest --source bcra --series arg-reservas
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta

from . import alerts, db
from .catalog import Catalog, SeriesSpec, load_catalog
from .connectors import REGISTRY, ConnectorUnavailable
from . import derive
from .normalize import normalize

log = logging.getLogger("macro.ingest")

# Cuánto se vuelve atrás desde el último dato para capturar revisiones.
REVISION_WINDOW = {"D": timedelta(days=30), "M": timedelta(days=366), "Q": timedelta(days=2 * 366)}


def incremental_start(last: str | None, frequency: str) -> date | None:
    """Fecha desde la que pedir. None = historia completa.
    Las anuales se piden siempre completas: son pocas filas y se revisan seguido."""
    if last is None or frequency == "A":
        return None
    return date.fromisoformat(last) - REVISION_WINDOW[frequency]


def run(
    catalog: Catalog | None = None,
    conn=None,
    full: bool = False,
    sources: list[str] | None = None,
    series_ids: list[str] | None = None,
    connectors: dict | None = None,
) -> dict:
    catalog = catalog or load_catalog()
    conn = conn or db.connect()
    db.init_db(conn)
    db.sync_catalog(conn, catalog)

    run_id = db.start_run(conn, "full" if full else "incremental")
    totals = {"inserted": 0, "revised": 0, "errors": 0, "series_ok": 0, "skipped": 0, "alerts": 0}

    for source_id, specs in catalog.by_source().items():
        if sources and source_id not in sources:
            continue
        if series_ids:
            specs = [s for s in specs if s.id in series_ids]
        if not specs:
            continue

        if source_id == "derived":
            continue
        if source_id not in REGISTRY and not (connectors or {}).get(source_id):
            log.error("fuente sin conector: %s", source_id)
            totals["errors"] += 1
            continue

        connector = (connectors or {}).get(source_id) or REGISTRY[source_id]()
        try:
            connector.check_available()
        except ConnectorUnavailable as exc:
            log.warning("%s: %s", source_id, exc)
            totals["skipped"] += len(specs)
            continue

        # Agrupar por fecha de inicio para que los conectores en lote hagan un solo pedido.
        groups: dict[date | None, list[SeriesSpec]] = {}
        for s in specs:
            start = None if full else incremental_start(db.last_date(conn, s.id), s.frequency)
            groups.setdefault(start, []).append(s)

        for start, group in groups.items():
            results = connector.fetch_many(group, start)
            for s in group:
                res = results.get(s.id)
                if isinstance(res, Exception) or res is None:
                    msg = f"{type(res).__name__}: {res}" if res is not None else "sin resultado"
                    log.error("%s: %s", s.id, msg)
                    db.log_error(conn, run_id, s.id, msg)
                    totals["errors"] += 1
                    continue
                obs = normalize(res, s.frequency, s.scale)
                if not obs:
                    msg = "la fuente no devolvió observaciones válidas"
                    if db.last_date(conn, s.id) is None:
                        log.error("%s: %s", s.id, msg)
                        db.log_error(conn, run_id, s.id, msg)
                        totals["errors"] += 1
                    continue
                prev_last = db.last_date(conn, s.id)
                events: list = []
                stats = db.upsert_observations(conn, s.id, obs, events)
                totals["alerts"] += alerts.record(conn, run_id, s, events, prev_last)
                totals["inserted"] += stats["inserted"]
                totals["revised"] += stats["revised"]
                totals["series_ok"] += 1
                log.info("%-28s %5d nuevas %4d revisadas  último dato %s",
                         s.id, stats["inserted"], stats["revised"], obs[-1].date)

    # Las derivadas se calculan al final, con lo que quedó guardado en esta corrida.
    d = derive.run(conn, catalog, series_ids=series_ids, run_id=run_id)
    totals["alerts"] += d.get("alerts", 0)
    totals["inserted"] += d["inserted"]
    totals["revised"] += d["revised"]
    totals["errors"] += d["errors"]
    totals["series_ok"] += d["series_ok"]
    totals["skipped"] += d["skipped"]
    totals["derived_ok"] = d["series_ok"]
    for sid, msg in d.get("error_details") or []:
        db.log_error(conn, run_id, sid, msg)

    db.finish_run(conn, run_id, totals["inserted"], totals["revised"], totals["errors"])
    totals["run_id"] = run_id
    return totals


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ingesta de series macro")
    p.add_argument("--full", action="store_true", help="carga completa en vez de incremental")
    p.add_argument("--source", action="append", help="solo esta fuente (se puede repetir)")
    p.add_argument("--series", action="append", help="solo esta serie (se puede repetir)")
    p.add_argument("-q", "--quiet", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    t = run(full=args.full, sources=args.source, series_ids=args.series)
    print(f"Corrida {t['run_id']}: {t['series_ok']} series OK, {t['inserted']} filas nuevas, "
          f"{t['revised']} revisadas, {t['errors']} errores, {t['skipped']} omitidas, "
          f"{t['alerts']} novedades")
    # Falla solo si no se pudo actualizar ninguna serie.
    return 1 if t["series_ok"] == 0 and t["errors"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
