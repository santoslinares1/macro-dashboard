"""Carga y validación del catálogo de series (config/series.yaml)."""

from __future__ import annotations

import re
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
    formula: str = ""
    inputs: tuple[tuple[str, str], ...] = ()


@dataclass
class Catalog:
    sources: dict[str, SourceSpec]
    countries: dict[str, str]
    series: list[SeriesSpec]
    compare: list[dict] = field(default_factory=list)
    calendar_links: list[dict] = field(default_factory=list)
    regional: dict = field(default_factory=dict)

    def by_source(self) -> dict[str, list[SeriesSpec]]:
        out: dict[str, list[SeriesSpec]] = {}
        for s in self.series:
            out.setdefault(s.source, []).append(s)
        return out

    def get(self, series_id: str) -> SeriesSpec | None:
        return next((s for s in self.series if s.id == series_id), None)

    def derived(self) -> list[SeriesSpec]:
        return [s for s in self.series if s.source == "derived"]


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
    if source == "bis":
        flow = base_key.split("/")[0]
        return f"https://data.bis.org/topics/{_BIS_TOPIC.get(flow, 'CBPOL')}"
    if source == "fred":
        return f"https://fred.stlouisfed.org/series/{base_key}"
    if source == "yahoo":
        return f"https://finance.yahoo.com/quote/{base_key}"
    if source == "argentinadatos":
        if key.startswith("dolares/"):
            return f"https://api.argentinadatos.com/v1/cotizaciones/dolares/{key.split('/', 1)[1]}"
        if key == "finanzas/riesgo-pais":
            return "https://api.argentinadatos.com/v1/finanzas/indices/riesgo-pais"
        return "https://argentinadatos.com/"
    return ""


_BIS_TOPIC = {"WS_CBPOL": "CBPOL", "WS_XRU": "XRU", "WS_LONG_CPI": "CPI"}

_ISO2 = {"ARG": "AR", "BRA": "BR", "CHL": "CL", "MEX": "MX", "USA": "US", "WLD": "1W",
         "URY": "UY", "PRY": "PY", "BOL": "BO", "PER": "PE", "COL": "CO"}


def iso2(iso3: str) -> str:
    return _ISO2.get(iso3, iso3)


_iso2 = iso2


def _calendar_links(raw: dict, series_ids: set[str]) -> list[dict]:
    """Reglas que unen una publicación del calendario (por título) con series del catálogo."""
    out = []
    for rule in raw.get("calendar_links") or []:
        unknown = [s for s in rule["series"] if s not in series_ids]
        if unknown:
            raise ValueError(f"calendar_links: series inexistentes {unknown}")
        re.compile(rule["match"])
        out.append({"source": rule["source"], "match": rule["match"], "series": list(rule["series"])})
    return out


def _regional(raw: dict, countries: dict[str, str], series: list[SeriesSpec]) -> dict:
    """Valida el bloque `regional`: países conocidos, indicadores y series que existen."""
    reg = raw.get("regional") or {}
    if not reg:
        return {}
    ids = {s.id for s in series}
    unknown = [c for c in reg.get("countries", []) if c not in countries]
    if unknown:
        raise ValueError(f"regional: países sin nombre en `countries`: {unknown}")
    if reg.get("default_country") not in reg.get("countries", []):
        raise ValueError("regional: default_country tiene que estar en la lista de países")
    for item in reg.get("indicators", []):
        for c, sid in (item.get("series") or {}).items():
            if sid not in ids:
                raise ValueError(f"regional: {item['indicator']} apunta a una serie inexistente {sid}")
    return reg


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
    for d in raw.get("derived") or []:
        item = dict(d)
        item["source"] = "derived"
        item["key"] = item.get("key") or item.get("formula") or "derived"
        items.append(item)
    mc = raw.get("multi_country") or {}
    for ind in mc.get("indicators", []):
        for c in ind.get("countries") or mc.get("countries", []):
            item = {k: v for k, v in ind.items() if k != "countries"}
            item["country"] = c
            item["id"] = f"{c.lower()}-{ind['indicator'].replace('_', '-')}"
            if item["source"] == "derived":
                # "{c}" en los inputs se reemplaza por el país en minúsculas
                item["inputs"] = {k: str(v).format(c=c.lower()) for k, v in (ind.get("inputs") or {}).items()}
                item["key"] = item.get("key") or item.get("formula") or "derived"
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
        if it["source"] == "derived" and not it.get("formula"):
            raise ValueError(f"{it['id']}: una serie derivada necesita formula")
        if it["source"] == "derived" and not it.get("inputs"):
            raise ValueError(f"{it['id']}: una serie derivada necesita inputs")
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
                formula=str(it.get("formula") or ""),
                inputs=tuple((str(k), str(v)) for k, v in (it.get("inputs") or {}).items()),
            )
        )
    return Catalog(sources=sources, countries=countries, series=series, compare=raw.get("compare", []),
                   calendar_links=_calendar_links(raw, seen), regional=_regional(raw, countries, series))
