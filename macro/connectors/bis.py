"""BIS (Banco de Pagos Internacionales), API de datos SDMX en CSV. Sin clave.

La clave de la serie en el catálogo es `FLUJO/clave-SDMX`, con `{area}` donde va el país
(código ISO de 2 letras), por ejemplo `WS_CBPOL/M.{area}` o `WS_XRU/M.{area}..A`.
Se hace un solo pedido por plantilla con todos los países juntos (`M.AR+BR+CL`).
Documentación: https://stats.bis.org/api-doc/v2/
"""

from __future__ import annotations

import csv
import io
from datetime import date

from .. import config
from ..catalog import SeriesSpec, iso2
from .base import Connector, ConnectorError, RawPoints

BASE_URL = "https://stats.bis.org/api/v2/data/dataflow/BIS/{flow}/1.0/{key}"


class BisConnector(Connector):
    source_id = "bis"
    min_interval = 0.5

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        res = self.fetch_many([spec], start)[spec.id]
        if isinstance(res, Exception):
            raise res
        return res

    def fetch_many(self, specs, start):
        out: dict = {}
        by_template: dict[str, list[SeriesSpec]] = {}
        for s in specs:
            by_template.setdefault(s.key, []).append(s)
        for template, group in by_template.items():
            try:
                rows = self._request(template, [iso2(s.country) for s in group], start)
            except Exception as exc:  # noqa: BLE001
                for s in group:
                    out[s.id] = exc
                continue
            for s in group:
                code = iso2(s.country)
                out[s.id] = [(r["TIME_PERIOD"], r["OBS_VALUE"]) for r in rows if r.get("REF_AREA") == code]
        return out

    def _request(self, template: str, areas: list[str], start: date | None) -> list[dict]:
        if "/" not in template or "{area}" not in template:
            raise ConnectorError(f"BIS: clave inválida {template!r} (se espera FLUJO/clave con {{area}})")
        flow, key = template.split("/", 1)
        text = self.http.get_text(
            BASE_URL.format(flow=flow, key=key.replace("{area}", "+".join(sorted(set(areas))))),
            params={"startPeriod": (start or date.fromisoformat(config.FULL_LOAD_START)).strftime("%Y-%m"),
                    "format": "csv"},
            headers={"Accept": "text/csv"},
        )
        if not text.lstrip().startswith("FREQ,") and "TIME_PERIOD" not in text.split("\n", 1)[0]:
            raise ConnectorError(f"BIS {flow}: respuesta inesperada ({text[:80]!r})")
        return list(csv.DictReader(io.StringIO(text)))
