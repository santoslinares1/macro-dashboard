import json
from pathlib import Path

import httpx
import pytest

from macro import db
from macro.catalog import load_catalog
from macro.connectors.base import HttpClient

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def mock_http(handler) -> HttpClient:
    """HttpClient que no sale a la red y no duerme entre reintentos."""
    return HttpClient(transport=httpx.MockTransport(handler), sleep=lambda s: None, backoff=0)


@pytest.fixture
def catalog():
    return load_catalog()


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    db.init_db(c)
    yield c
    c.close()
