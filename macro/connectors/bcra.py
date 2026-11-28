"""BCRA, API de Estadísticas Monetarias v4.0."""

from __future__ import annotations

from datetime import date

from .. import config
from ..catalog import SeriesSpec
from .base import Connector, ConnectorError, RawPoints

BASE_URL = "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/{id}"
PAGE = 3000


class BcraConnector(Connector):
    source_id = "bcra"
    min_interval = 0.3

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        desde = (start or date.fromisoformat(config.FULL_LOAD_START)).isoformat()
        hasta = date.today().isoformat()
        points: RawPoints = []
        offset = 0
        while True:
            data = self.http.get_json(
                BASE_URL.format(id=spec.key),
                params={"desde": desde, "hasta": hasta, "limit": PAGE, "offset": offset},
            )
            if data.get("status") != 200 or "results" not in data:
                raise ConnectorError(f"BCRA {spec.key}: {data.get('errorMessages') or data}")
            rows = []
            for block in data["results"]:
                rows.extend(block.get("detalle", []))
            points.extend((r["fecha"], r["valor"]) for r in rows)
            total = data.get("metadata", {}).get("resultset", {}).get("count", 0)
            offset += PAGE
            if not rows or offset >= total:
                return points
