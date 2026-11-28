"""FRED (Reserva Federal de St. Louis). Opcional: requiere FRED_API_KEY."""

from __future__ import annotations

from datetime import date

from .. import config
from ..catalog import SeriesSpec
from .base import Connector, ConnectorUnavailable, RawPoints

BASE_URL = "https://api.stlouisfed.org/fred/series/observations"


class FredConnector(Connector):
    source_id = "fred"
    min_interval = 0.6  # límite de FRED: 120 requests por minuto

    def __init__(self, http=None, api_key: str | None = None):
        super().__init__(http)
        self.api_key = api_key if api_key is not None else config.FRED_API_KEY

    def check_available(self) -> None:
        if not self.api_key:
            raise ConnectorUnavailable("FRED_API_KEY no está definida; se omiten las series de FRED")

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        self.check_available()
        series_id, _, units = spec.key.partition(":")
        params = {
            "series_id": series_id,
            "api_key": self.api_key,
            "file_type": "json",
            "observation_start": (start or date.fromisoformat(config.FULL_LOAD_START)).isoformat(),
        }
        if units:
            params["units"] = units
        data = self.http.get_json(BASE_URL, params=params)
        # FRED marca los faltantes con ".", que la normalización descarta.
        return [(o["date"], o["value"]) for o in data.get("observations", [])]
