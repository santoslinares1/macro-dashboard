"""datos.gob.ar, API de Series de Tiempo (INDEC, Ministerio de Economía, BCRA)."""

from __future__ import annotations

from datetime import date

from ..catalog import SeriesSpec
from .base import Connector, ConnectorError, RawPoints

BASE_URL = "https://apis.datos.gob.ar/series/api/series/"
PAGE = 1000


class DatosGobArConnector(Connector):
    source_id = "datos_gob_ar"
    min_interval = 0.3

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        # La clave admite un modo de representación: "ID:percent_change_a_year_ago".
        points: RawPoints = []
        offset = 0
        while True:
            params = {"ids": spec.key, "format": "json", "limit": PAGE, "start": offset}
            if start:
                params["start_date"] = start.isoformat()
            data = self.http.get_json(BASE_URL, params=params)
            if "data" not in data:
                raise ConnectorError(f"{spec.key}: {data.get('errors') or data}")
            rows = data["data"]
            points.extend((row[0], row[1]) for row in rows)
            offset += len(rows)
            if len(rows) < PAGE or offset >= data.get("count", 0):
                return points
