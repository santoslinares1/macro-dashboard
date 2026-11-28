"""Yahoo Finance vía yfinance. Fuente NO oficial, solo para mercados."""

from __future__ import annotations

from datetime import date

from .. import config
from ..catalog import SeriesSpec
from .base import Connector, ConnectorError, RawPoints


class YahooConnector(Connector):
    source_id = "yahoo"

    def __init__(self, http=None, downloader=None):
        super().__init__(http)
        self._downloader = downloader

    def _history(self, ticker: str, start: date):
        if self._downloader:
            return self._downloader(ticker, start)
        import yfinance as yf  # import diferido: es pesado y solo lo usa este conector

        return yf.Ticker(ticker).history(start=start.isoformat(), interval="1d", auto_adjust=False)

    def fetch(self, spec: SeriesSpec, start: date | None) -> RawPoints:
        start = start or date.fromisoformat(config.FULL_LOAD_START)
        hist = self._history(spec.key, start)
        if hist is None or len(hist) == 0:
            raise ConnectorError(f"Yahoo {spec.key}: sin datos")
        return [(idx.date().isoformat(), float(v)) for idx, v in hist["Close"].items()]
