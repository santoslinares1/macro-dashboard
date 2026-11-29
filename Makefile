PY ?= .venv/bin/python
PORT ?= 8000
# Postgres local levantado con docker-compose.yml
PG_URL ?= postgresql://macro:macro@localhost:5432/macro

.PHONY: setup run update seed test screenshots notebooks zip clean \
        db-up db-down db-init db-migrate db-psql run-pg update-pg test-pg

setup:            ## crea el entorno e instala dependencias
	python3 -m venv .venv
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -r requirements-dev.txt

run:              ## levanta la web y la API en http://127.0.0.1:$(PORT)
	$(PY) -m uvicorn macro.web.app:app --port $(PORT) --reload

update:           ## ingesta, calendario, pronósticos y avisos (lo mismo que corre el cron)
	$(PY) -m macro.ingest
	-$(PY) -m macro.calendario
	$(PY) -m macro.forecast
	$(PY) -m macro.notify

seed:             ## reconstruye la base SQLite desde cero con historia completa
	rm -f data/macro.db
	$(PY) -m macro.ingest --full
	-$(PY) -m macro.calendario
	$(PY) -m macro.forecast
	$(PY) -c "import sqlite3; sqlite3.connect('data/macro.db').execute('VACUUM')"

test:             ## suite completa contra SQLite
	$(PY) -m pytest -q

test-pg:          ## suite completa contra Postgres (make db-up antes). Cada test usa un esquema propio
	TEST_DATABASE_URL=$(PG_URL) $(PY) -m pytest -q

db-up:            ## levanta Postgres con docker compose y espera a que esté listo
	docker compose up -d --wait postgres

db-down:          ## apaga Postgres (los datos quedan en el volumen; `docker compose down -v` los borra)
	docker compose down

db-init:          ## crea o migra el esquema en $(PG_URL)
	DATABASE_URL=$(PG_URL) $(PY) -m macro.db init

db-migrate:       ## copia data/macro.db (SQLite) a Postgres y verifica los conteos
	DATABASE_URL=$(PG_URL) $(PY) -m macro.migrate --origen data/macro.db

db-psql:          ## consola psql dentro del contenedor
	docker compose exec postgres psql -U macro -d macro

run-pg:           ## igual que `run`, pero contra Postgres
	DATABASE_URL=$(PG_URL) $(PY) -m uvicorn macro.web.app:app --port $(PORT) --reload

update-pg:        ## igual que `update`, pero contra Postgres
	DATABASE_URL=$(PG_URL) $(MAKE) update

screenshots:      ## requiere la app corriendo en otra terminal (make run)
	$(PY) -m playwright install chromium >/dev/null 2>&1 || true
	$(PY) scripts/screenshots.py http://127.0.0.1:$(PORT)

notebooks:        ## ejecuta los notebooks contra la base y exporta HTML/Markdown a docs/analisis
	$(PY) scripts/notebooks.py

zip:              ## arma ../macro-dashboard.zip sin el venv
	$(PY) scripts/package.py

clean:
	rm -rf .pytest_cache && find . -name __pycache__ -not -path "./.venv/*" -exec rm -rf {} +
