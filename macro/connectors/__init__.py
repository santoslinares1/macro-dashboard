"""Registro de conectores. Sumar una fuente = escribir la clase y agregarla acá."""

from .base import Connector, ConnectorError, ConnectorUnavailable, HttpClient
from .bcra import BcraConnector
from .bis import BisConnector
from .datos_gob_ar import DatosGobArConnector
from .fred import FredConnector
from .imf import ImfConnector
from .worldbank import WorldBankConnector
from .argentinadatos import ArgentinaDatosConnector
from .yahoo import YahooConnector

REGISTRY: dict[str, type[Connector]] = {
    c.source_id: c
    for c in (DatosGobArConnector, BcraConnector, WorldBankConnector, ImfConnector, FredConnector, YahooConnector, ArgentinaDatosConnector, BisConnector)
}

__all__ = ["REGISTRY", "Connector", "ConnectorError", "ConnectorUnavailable", "HttpClient"]
