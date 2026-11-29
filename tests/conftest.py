import json
import os
import uuid
from pathlib import Path

import httpx
import pytest

from macro import config, db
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


# Con TEST_DATABASE_URL=postgresql://... toda la suite corre contra Postgres (cada test usa un
# esquema propio que se borra al terminar). Sin la variable corre contra SQLite en un archivo temporal.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip() or None

# Variables del entorno que cambian el comportamiento del código y que un test no debe heredar
# (por ejemplo, GITHUB_STEP_SUMMARY existe en CI y hace que notify escriba un archivo).
ENV_TO_CLEAR = (
    "GITHUB_STEP_SUMMARY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST", "SMTP_PORT",
    "SMTP_USER", "SMTP_PASSWORD", "ALERT_EMAIL_TO", "ALERT_EMAIL_FROM", "DASHBOARD_URL",
    "DATABASE_URL", "MACRO_DB_PATH",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ENV_TO_CLEAR:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config, "DATABASE_URL", None)


@pytest.fixture
def db_target(tmp_path, monkeypatch):
    """Base de datos vacía y aislada para el test. Deja configurado `config` para que
    `db.connect()` y la app web (que lee `config`) apunten a ella. Devuelve el destino."""
    if TEST_DATABASE_URL:
        sep = "&" if "?" in TEST_DATABASE_URL else "?"
        schema = "t_" + uuid.uuid4().hex[:12]
        target = f"{TEST_DATABASE_URL}{sep}schema={schema}"
        monkeypatch.setattr(config, "DATABASE_URL", target)
        yield target
        admin = db.connect(TEST_DATABASE_URL)
        admin.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        admin.commit()
        admin.close()
    else:
        path = tmp_path / "test.db"
        monkeypatch.setattr(config, "DB_PATH", path)
        yield str(path)


@pytest.fixture
def conn(db_target):
    c = db.connect(db_target)
    db.init_db(c)
    yield c
    c.close()
