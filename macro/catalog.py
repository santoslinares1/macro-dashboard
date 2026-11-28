"""Carga y validación del catálogo de series (config/series.yaml)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import config

VALID_FREQUENCIES = {"D", "M", "Q", "A"}


@dataclass(frozen=True)
class SourceSpec:
    id: str
    name: str
    url: str
    official: bool
    short: str = ""


@dataclass(frozen=True)
class SeriesSpec:
    id: str
    source: str
    key: str
    country: str
    indicator: str
    category: str
    name: str
    unit: str
    frequency: str
    scale: float = 1.0
    forecast: bool = False
    notes: str = ""
    source_url: str = ""


@dataclass
class Catalog:
    sources: dict[str, SourceSpec]
    countries: dict[str, str]
    series: list[SeriesSpec]
    compare: list[dict] = field(default_factory=list)

    def by_source(self) -> dict[str, list[SeriesSpec]]:
        out: dict[str, list[SeriesSpec]] = {}
        for s in self.series:
            out.setdefault(s.source, []).append(s)
        return out

    def get(self, series_id: str) -> SeriesSpec | None:
        return next((s for s in self.series if s.id == series_id), None)


def source_url_for(source: str, key: str, country: str) -> str:
    """Link público a la serie original, para mostrar en la web."""
    base_key = key.split(":")[0]
    if source == "datos_gob_ar":
        return f"https://datos.gob.ar/series/api/series/?ids={base_key}"
    if source == "bcra":
        return f"https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/{base_key}"
    if source == "worldbank":
        return f"https://data.worldbank.org/indicator/{base_key}?locations={_iso2(country)}"
    if source == "imf":
        return f"https://www.imf.org/external/datamapper/{base_key}@WEO/{country}"
    if source == "fred":
        return f"https://fred.stlouisfed.org/series/{base_key}"
    if source == "yahoo":
        return f"https://finance.yahoo.com/quote/{base_key}"
    return ""


_ISO2 = {"ARG": "AR", "BRA": "BR", "CHL": "CL", "MEX": "MX", "USA": "US", "WLD": "1W"}


def _iso2(iso3: str) -> str:
    return _ISO2.get(iso3, iso3)


def load_catalog(path: Path | str | None = None) -> Catalog:
    path = Path(path or config.CATALOG_PATH)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))

    sources = {
        sid: SourceSpec(id=sid, name=s["name"], url=s["url"], official=bool(s.get("official", True)),
                        short=s.get("short", sid))
        for sid, s in raw["sources"].items()
    }
    countries = dict(raw.get("countries", {}))

    items: list[dict] = list(raw.get("series", []))
    mc = raw.get("multi_country") or {}
    for ind in mc.get("indicators", []):
        for c in mc.get("countries", []):
            item = dict(ind)
            item["country"] = c
            item["id"] = f"{c.lower()}-{ind['indicator'].replace('_', '-')}"
            items.append(item)

    series: list[SeriesSpec] = []
    seen: set[str] = set()
    for it in items:
        if it["id"] in seen:
            raise ValueError(f"id de serie duplicado: {it['id']}")
        seen.add(it["id"])
        if it["source"] not in sources:
            raise ValueError(f"{it['id']}: fuente desconocida {it['source']}")
        if it["frequency"] not in VALID_FREQUENCIES:
            raise ValueError(f"{it['id']}: frecuencia inválida {it['frequency']}")
        series.append(
            SeriesSpec(
                id=it["id"],
                source=it["source"],
                key=str(it["key"]),
                country=it["country"],
                indicator=it["indicator"],
                category=it["category"],
                name=it["name"],
                unit=it["unit"],
                frequency=it["frequency"],
                scale=float(it.get("scale", 1.0)),
                forecast=bool(it.get("forecast", False)),
                notes=it.get("notes", ""),
                source_url=it.get("source_url") or source_url_for(it["source"], str(it["key"]), it["country"]),
            )
        )
    return Catalog(sources=sources, countries=countries, series=series, compare=raw.get("compare", []))
