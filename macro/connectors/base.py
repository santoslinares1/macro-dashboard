"""Contrato común de los conectores y cliente HTTP con reintentos y rate limit."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from datetime import date

import httpx

from ..catalog import SeriesSpec

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class ConnectorError(Exception):
    """Error de una fuente que no se resuelve reintentando."""


class ConnectorUnavailable(ConnectorError):
    """La fuente no está disponible en este entorno (por ejemplo, falta la API key)."""


class HttpClient:
    """httpx con timeout, reintentos con backoff exponencial y un intervalo mínimo
    entre requests (rate limit simple por conector)."""

    def __init__(
        self,
        min_interval: float = 0.0,
        max_retries: int = 4,
        backoff: float = 1.0,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ):
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.backoff = backoff
        self._sleep = sleep
        self._last = 0.0
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            follow_redirects=True,
            headers={"User-Agent": "macro-dashboard/0.1 (+https://github.com/)"},
        )

    def get_json(self, url: str, params: dict | None = None):
        r = self._get(url, params)
        try:
            return r.json()
        except ValueError as exc:
            raise ConnectorError(f"respuesta no JSON en {url}") from exc

    def get_text(self, url: str, params: dict | None = None, headers: dict | None = None) -> str:
        return self._get(url, params, headers).text

    def _get(self, url: str, params: dict | None = None, headers: dict | None = None) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()
            try:
                r = self._client.get(url, params=params, headers=headers)
            except httpx.TransportError as exc:  # timeouts, DNS, conexión
                last_exc = exc
            else:
                if r.status_code in RETRY_STATUS:
                    last_exc = ConnectorError(f"HTTP {r.status_code} en {url}")
                elif r.status_code >= 400:
                    raise ConnectorError(f"HTTP {r.status_code} en {url}: {r.text[:200]}")
                else:
                    return r
            if attempt < self.max_retries:
                delay = self.backoff * 2 ** (attempt - 1)
                log.warning("reintento %s/%s en %.1fs: %s", attempt, self.max_retries, delay, last_exc)
                self._sleep(delay)
        raise ConnectorError(f"sin respuesta después de {self.max_retries} intentos: {last_exc}")

    def close(self) -> None:
        self._client.close()


RawPoints = list[tuple[str, object]]


class Connector(ABC):
    """Un conector sabe pedir series a una fuente y devolver pares (fecha, valor) crudos.
    La normalización (escala, fechas, nulos) la hace el orquestador, no el conector."""

    source_id: str = ""
    min_interval: float = 0.0

    def __init__(self, http: HttpClient | None = None):
        self.http = http or HttpClient(min_interval=self.min_interval)

    def check_available(self) -> None:
        """Levanta ConnectorUnavailable si no se puede usar (por defecto, siempre se puede)."""

    @abstractmethod
    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        """Observaciones crudas de una serie desde `start` (None = historia completa)."""

    def fetch_many(self, specs: list[SeriesSpec], start: date | None) -> dict[str, RawPoints | Exception]:
        """Varias series. Por defecto, una por una; los conectores que soportan
        pedidos en lote lo sobrescriben. Un error en una serie no corta las demás."""
        out: dict[str, RawPoints | Exception] = {}
        for spec in specs:
            try:
                out[spec.id] = self.fetch(spec, start)
            except Exception as exc:  # noqa: BLE001
                out[spec.id] = exc
        return out
