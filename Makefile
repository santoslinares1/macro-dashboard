PY ?= .venv/bin/python
PORT ?= 8000

.PHONY: setup run update seed test screenshots zip clean

setup:            ## crea el entorno e instala dependencias
	python3 -m venv .venv
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -r requirements-dev.txt

run:              ## levanta la web y la API en http://127.0.0.1:$(PORT)
	$(PY) -m uvicorn macro.web.app:app --port $(PORT) --reload

update:           ## ingesta incremental + pronósticos (lo mismo que corre el cron)
	$(PY) -m macro.ingest
	$(PY) -m macro.forecast

seed:             ## reconstruye la base desde cero con historia completa
	rm -f data/macro.db
	$(PY) -m macro.ingest --full
	$(PY) -m macro.forecast
	$(PY) -c "import sqlite3; sqlite3.connect('data/macro.db').execute('VACUUM')"

test:
	$(PY) -m pytest -q

screenshots:      ## requiere la app corriendo en otra terminal (make run)
	$(PY) -m playwright install chromium >/dev/null 2>&1 || true
	$(PY) scripts/screenshots.py http://127.0.0.1:$(PORT)

zip:              ## arma ../macro-dashboard.zip sin el venv
	$(PY) scripts/package.py

clean:
	rm -rf .pytest_cache && find . -name __pycache__ -not -path "./.venv/*" -exec rm -rf {} +
