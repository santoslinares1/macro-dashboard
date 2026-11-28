"""FMI, DataMapper API (World Economic Outlook)."""

from __future__ import annotations

from datetime import date

from ..catalog import SeriesSpec
from .base import Connector, ConnectorError, RawPoints

BASE_URL = "https://www.imf.org/external/datamapper/api/v1/{indicator}"


class ImfConnector(Connector):
    """El WEO trae estimaciones para el año en curso y proyecciones a cinco años.
    Se guardan solo los años hasta el actual: las proyecciones no son datos."""

    source_id = "imf"
    min_interval = 0.5

    def __init__(self, http=None, max_year: int | None = None):
        super().__init__(http)
        self.max_year = max_year or date.today().year

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        return self.fetch_many([spec], start)[spec.id]  # type: ignore[return-value]

    def fetch_many(self, specs, start):
        out: dict = {}
        by_key: dict[str, list[SeriesSpec]] = {}
        for s in specs:
            by_key.setdefault(s.key, []).append(s)
        for indicator, group in by_key.items():
            try:
                # La API ignora el filtro de países en la URL y devuelve todos: se filtra acá.
                data = self.http.get_json(BASE_URL.format(indicator=indicator))
                values = data.get("values", {}).get(indicator)
                if values is None:
                    raise ConnectorError(f"FMI {indicator}: sin valores")
            except Exception as exc:  # noqa: BLE001
                for s in group:
                    out[s.id] = exc
                continue
            for s in group:
                yearly = values.get(s.country, {})
                out[s.id] = [
                    (y, v)
                    for y, v in yearly.items()
                    if int(y) <= self.max_year and (start is None or int(y) >= start.year)
                ]
        return out
