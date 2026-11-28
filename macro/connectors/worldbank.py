"""Banco Mundial, API v2 (World Development Indicators)."""

from __future__ import annotations

from datetime import date

from ..catalog import SeriesSpec
from .base import Connector, ConnectorError, RawPoints

BASE_URL = "https://api.worldbank.org/v2/country/{countries}/indicator/{indicator}"


class WorldBankConnector(Connector):
    source_id = "worldbank"
    min_interval = 0.2

    def _request(self, indicator: str, countries: list[str], start: date | None) -> list[dict]:
        rows: list[dict] = []
        page = 1
        while True:
            params = {"format": "json", "per_page": 1000, "page": page}
            if start:
                params["date"] = f"{start.year}:{date.today().year}"
            data = self.http.get_json(
                BASE_URL.format(countries=";".join(countries), indicator=indicator), params=params
            )
            if not isinstance(data, list) or len(data) < 2:
                msg = data[0].get("message") if isinstance(data, list) and data else data
                raise ConnectorError(f"Banco Mundial {indicator}: {msg}")
            meta, page_rows = data[0], data[1] or []
            rows.extend(page_rows)
            if page >= int(meta.get("pages", 1)):
                return rows
            page += 1

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        return self.fetch_many([spec], start)[spec.id]  # type: ignore[return-value]

    def fetch_many(self, specs, start):
        """Un request por indicador para todos los países juntos."""
        out: dict = {}
        by_key: dict[str, list[SeriesSpec]] = {}
        for s in specs:
            by_key.setdefault(s.key, []).append(s)
        for indicator, group in by_key.items():
            try:
                rows = self._request(indicator, [s.country for s in group], start)
            except Exception as exc:  # noqa: BLE001
                for s in group:
                    out[s.id] = exc
                continue
            for s in group:
                out[s.id] = [(r["date"], r["value"]) for r in rows if r.get("countryiso3code") == s.country]
        return out
