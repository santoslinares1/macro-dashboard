"""ArgentinaDatos, API no oficial: cotizaciones del dólar y riesgo país (EMBI).

Documentación: https://argentinadatos.com/
La API se declara no oficial. Las cotizaciones y el riesgo país suelen
reconstruirse a partir de Ámbito; el riesgo país original es el EMBI Argentina
de J.P. Morgan.
"""

from __future__ import annotations

from datetime import date

from ..catalog import SeriesSpec
from .base import Connector, ConnectorError, RawPoints

BASE = "https://api.argentinadatos.com/v1"
FX_URL = f"{BASE}/cotizaciones/dolares"
RISK_URL = f"{BASE}/finanzas/indices/riesgo-pais"


class ArgentinaDatosConnector(Connector):
    source_id = "argentinadatos"
    min_interval = 0.3

    def _fx_points(self, rows: list[dict], casa: str, start: date | None) -> RawPoints:
        points: RawPoints = []
        for r in rows:
            if r.get("casa") != casa:
                continue
            fecha = r.get("fecha")
            if start and fecha and fecha < start.isoformat():
                continue
            # El tipo vendedor es el que se usa en las brechas. Si falta, no se inventa.
            points.append((fecha, r.get("venta")))
        return points

    def _risk_points(self, rows: list[dict], start: date | None) -> RawPoints:
        points: RawPoints = []
        for r in rows:
            fecha = r.get("fecha")
            if start and fecha and fecha < start.isoformat():
                continue
            points.append((fecha, r.get("valor")))
        return points

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        return self.fetch_many([spec], start)[spec.id]  # type: ignore[return-value]

    def fetch_many(self, specs, start):
        """Un request para todas las cotizaciones y otro para el riesgo país."""
        out: dict = {}
        fx_specs = [s for s in specs if s.key.startswith("dolares/")]
        risk_specs = [s for s in specs if s.key == "finanzas/riesgo-pais"]
        other = [s for s in specs if s not in fx_specs and s not in risk_specs]

        if fx_specs:
            try:
                rows = self.http.get_json(FX_URL)
                if not isinstance(rows, list):
                    raise ConnectorError(f"ArgentinaDatos cotizaciones: respuesta inesperada")
            except Exception as exc:  # noqa: BLE001
                for s in fx_specs:
                    out[s.id] = exc
            else:
                for s in fx_specs:
                    casa = s.key.split("/", 1)[1]
                    out[s.id] = self._fx_points(rows, casa, start)

        if risk_specs:
            try:
                rows = self.http.get_json(RISK_URL)
                if not isinstance(rows, list):
                    raise ConnectorError("ArgentinaDatos riesgo país: respuesta inesperada")
            except Exception as exc:  # noqa: BLE001
                for s in risk_specs:
                    out[s.id] = exc
            else:
                pts = self._risk_points(rows, start)
                for s in risk_specs:
                    out[s.id] = pts

        for s in other:
            out[s.id] = ConnectorError(f"clave no soportada: {s.key}")
        return out
