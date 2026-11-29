# Macro Dashboard

Réplica a escala chica de [Trading Economics](https://tradingeconomics.com/): un agregador de datos macroeconómicos que junta series de fuentes oficiales, las normaliza en un esquema único, las actualiza todos los días y las muestra en una web con gráficos, comparación entre países y pronósticos con backtest.

Cubre **Argentina, Brasil, Chile, México, Uruguay, Paraguay, Bolivia, Perú, Colombia y Estados Unidos**. Suma series oficiales, cotizaciones y riesgo país de una fuente no oficial, indicadores derivados (brecha cambiaria, tasa real ex ante e inflación anualizada) y un [panel por país](#panel-regional) para comparar Argentina con la región. Corre sobre **PostgreSQL** o, sin configurar nada, sobre SQLite.

![Inicio](docs/screenshots/01-inicio.png)

![Panel regional](docs/screenshots/11-paises.png)

## Qué hace

- **Ingesta desde 8 fuentes**, con un conector por fuente: datos.gob.ar (INDEC y Ministerio de Economía), API del BCRA, Banco Mundial, FMI, BIS (tasas de política, tipos de cambio e inflación mensual de la región), FRED (opcional), Yahoo Finance (no oficial) y ArgentinaDatos (no oficial: dólar blue/MEP/CCL y riesgo país).
- **PostgreSQL o SQLite**: con `DATABASE_URL` todo corre sobre Postgres; sin esa variable, sobre el archivo `data/macro.db`. Hay esquema versionado, un script que migra los datos de SQLite a Postgres y la suite de tests corre en los dos motores (ver [Postgres](#postgres)).
- **Panel regional** en `/paises`: Argentina contra Brasil, Chile, Uruguay, Paraguay, Bolivia, Perú, Colombia y México en inflación, PIB, desempleo, tasa de política, tipo de cambio, riesgo país, deuda y cuenta corriente, con gráfico multi-país, ranking y la fecha y frecuencia de cada dato (ver [Panel regional](#panel-regional)).
- **Indicadores derivados**, recalculados en cada ingesta: brecha del blue, MEP y CCL contra el A3500, tasa real ex ante de BADLAR, TAMAR y plazos fijos (Fisher, usando el REM), e inflación mensual anualizada, de 3 meses y interanual compuesta.
- **Actualización incremental e idempotente**: vuelve a pedir una ventana reciente para capturar revisiones, hace upsert por `(serie, fecha)` y registra cada corrida, error y revisión.
- **API REST** con FastAPI y documentación automática en `/docs`.
- **Web**: indicadores destacados, buscador, página por serie con gráfico histórico, último dato contra el anterior, comparación entre países, descarga en CSV y página de estado de los datos. Cada serie muestra su fuente con link al original.
- **Pronósticos** ETS y ARIMA para cuatro series mensuales, elegidos por backtest de origen móvil y comparados contra un modelo ingenuo. Se muestran siempre como modelo, no como dato.
- **Novedades**: cada actualización detecta datos nuevos y revisiones por serie, los guarda y los muestra en `/novedades`, en `/api/alerts` y en un feed Atom (`/feed.atom`). El workflow diario además los resume en el job, los agrega a un issue de GitHub y, si hay secrets, los manda por Telegram o mail.
- **Calendario de publicaciones** del INDEC y del BCRA (`/calendario`, `/api/calendar` y exportación `.ics`), con el estado de cada publicación en la base: próxima, cargada o "salió, falta cargar". Las fechas son las que publican las dos instituciones; no se estima ninguna.
- **Dos notebooks de análisis** hechos con los datos de la base, ejecutados y exportados (ver [Análisis](#análisis)).
- **Cron diario** en GitHub Actions que actualiza la base (la commitea si es SQLite, o la actualiza en el lugar si hay un Postgres externo).
- **136 tests** (la suite corre en SQLite y en Postgres) de conectores (sin red, con respuestas grabadas), normalización, upsert, ingesta, backtest, derivados, novedades, avisos, calendario y API.

## Cómo correrlo

Requiere Python 3.11 o superior. La base ya viene cargada en `data/macro.db`, así que no hace falta correr la ingesta para verla funcionando.

```bash
make setup     # crea .venv e instala dependencias
make run       # abre http://127.0.0.1:8000
```

Sin `make` (por ejemplo, en Windows):

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt      # en Windows: .venv\Scripts\pip
.venv/bin/python -m uvicorn macro.web.app:app --port 8000
```

Otros comandos:

| Comando | Qué hace |
|---|---|
| `make update` | Ingesta incremental, calendario, pronósticos y avisos (lo mismo que corre el cron). |
| `make seed` | Borra la base SQLite y la reconstruye desde cero con toda la historia (unos 20 segundos). |
| `make test` | Corre los tests contra SQLite. |
| `make test-pg` | Corre los mismos tests contra Postgres (cada test usa un esquema propio y lo borra). |
| `make db-up` / `make db-down` | Levanta o apaga el Postgres de `docker-compose.yml`. |
| `make db-init` | Crea o migra el esquema en Postgres. |
| `make db-migrate` | Copia `data/macro.db` a Postgres y verifica los conteos. |
| `make run-pg` / `make update-pg` | `run` y `update` contra Postgres. |
| `make notebooks` | Ejecuta los notebooks contra la base y regenera `docs/analisis`. |
| `make screenshots` | Saca las capturas de `docs/screenshots` con la app corriendo. |
| `make zip` | Arma `../macro-dashboard.zip` sin el entorno virtual. |

Para sumar las series de FRED, sacá una API key gratis en [fred.stlouisfed.org](https://fred.stlouisfed.org/docs/api/api_key.html) y exportala antes de la ingesta: `export FRED_API_KEY=tu_key`. Sin la key, esas series se omiten y el resto funciona igual.

## Postgres

La base principal es PostgreSQL cuando existe la variable `DATABASE_URL`. Sin ella, el proyecto usa SQLite (`data/macro.db`), que sigue siendo el modo más simple para clonar y mirar, y el que usa el cron si no hay una base externa.

Con Docker (es lo único que hace falta además de Python):

```bash
make setup                                   # una sola vez
make db-up                                   # docker compose up -d --wait postgres (usuario/clave/base: macro)
make db-migrate                              # copia data/macro.db a Postgres y verifica los conteos
make run-pg                                  # http://127.0.0.1:8000 leyendo de Postgres
```

Lo mismo, sin `make`:

```bash
docker compose up -d --wait postgres
export DATABASE_URL=postgresql://macro:macro@localhost:5432/macro
.venv/bin/python -m macro.db init            # crea el esquema (idempotente)
.venv/bin/python -m macro.migrate --origen data/macro.db
.venv/bin/python -m uvicorn macro.web.app:app --port 8000
```

Con la base ya en Postgres, `make update-pg` (o `python -m macro.ingest`, `macro.calendario`, `macro.forecast`, `macro.notify` con `DATABASE_URL` exportada) la mantiene al día. Para arrancar de cero, sin migrar nada: `make db-init` y `DATABASE_URL=... python -m macro.ingest --full`.

- **Migración de datos** (`python -m macro.migrate`): copia las diez tablas en una sola transacción, conserva los ids de `ingestion_runs` y `releases`, ajusta las secuencias y compara los conteos fila a fila entre origen y destino. Si el destino ya tiene datos, se niega, salvo con `--reemplazar`. Si algo falla, el destino queda como estaba.
- **Esquema**: lo crea `macro/db.py` (`python -m macro.db init|status`). Está escrito en SQL de SQLite y se traduce a Postgres (`INTEGER PRIMARY KEY AUTOINCREMENT` pasa a `SERIAL`, `REAL` a `DOUBLE PRECISION`). La tabla `schema_migrations` guarda las versiones aplicadas.
- **Esquema propio**: `DATABASE_URL=postgresql://...?schema=macro` usa el esquema `macro` en vez de `public` (parámetro propio de esta app; los tests lo usan para aislarse).
- **Tests en los dos motores**: `make test` (SQLite) y `make test-pg` (`TEST_DATABASE_URL=postgresql://macro:macro@localhost:5432/macro`). Los tests nunca leen `DATABASE_URL`, así que no pueden tocar una base real. Detalle en la [sección 16 de la arquitectura](docs/ARCHITECTURE.md#16-postgres).
- **Conexiones**: la web abre una conexión por pedido. Con mucho tráfico conviene sumar un pool (`psycopg_pool`) o un PgBouncer delante.

## Fuentes e indicadores

| Fuente | Indicadores | Frecuencia |
|---|---|---|
| [BCRA, API Estadísticas v4](https://www.bcra.gob.ar/BCRAyVos/catalogo-de-APIs-banco-central.asp) | Reservas internacionales, tipo de cambio mayorista y minorista, BADLAR, TAMAR, base monetaria, inflación mensual e interanual, expectativa de inflación (REM) | Diaria y mensual |
| [datos.gob.ar, Series de Tiempo](https://datos.gob.ar/series) | EMAE desestacionalizado, inflación núcleo interanual, desocupación (EPH), saldo comercial | Mensual y trimestral |
| [FMI, WEO DataMapper](https://www.imf.org/external/datamapper/) | Crecimiento del PIB real, inflación promedio, desempleo, deuda pública (% PIB), cuenta corriente (% PIB) para los 10 países | Anual |
| [Banco Mundial, WDI](https://data.worldbank.org/) | Inflación (IPC), crecimiento del PIB, reservas totales, balanza de bienes y servicios (% PIB) para los 10 países | Anual |
| [BIS, datos abiertos](https://data.bis.org/) | Tasa de política monetaria (fin de mes), inflación interanual (IPC) y tipo de cambio frente al USD (promedio mensual) de la región | Mensual |
| [Yahoo Finance](https://finance.yahoo.com/) (no oficial) | S&P 500, Ibovespa, oro, petróleo WTI, soja | Diaria |
| [ArgentinaDatos](https://argentinadatos.com/) (no oficial) | Dólar blue, MEP y CCL (vendedor); riesgo país EMBI Argentina | Diaria |
| [FRED](https://fred.stlouisfed.org/) (opcional) | Fed Funds, bono del Tesoro a 10 años, inflación CPI de EE.UU. | Mensual y diaria |
| Calculado (esta base) | Brecha blue/MEP/CCL vs. A3500; tasa real ex ante BADLAR, TAMAR y depósitos a 30 días; inflación anualizada, de 3 meses e interanual compuesta | Diaria y mensual |

El detalle de cada serie (id en la fuente, unidad, escala) está en [`config/series.yaml`](config/series.yaml). Cada id se probó contra la API real antes de sumarlo.

## Arquitectura

```
config/series.yaml ──► conectores ──► normalización ──► upsert ──► SQLite ──► FastAPI ──► web
                       (1 por fuente)  (fechas, escala,  (idempotente)  │        (JSON + HTML)
                                        nulos)                          └──► pronóstico (ETS/ARIMA + backtest)
```

El diseño completo (requerimientos, modelo de datos, estrategia de actualización, caché, calidad de datos, camino de escala a 50.000 series y trade-offs) está en [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

```
macro/
  catalog.py         carga y valida el catálogo YAML
  connectors/        un conector por fuente + cliente HTTP con reintentos y rate limit
  normalize.py       fechas al inicio del período, escala de unidades, nulos, duplicados
  db.py              esquema, upsert idempotente, registro de corridas
  ingest.py          orquestador (python -m macro.ingest)
  derive.py          series derivadas (brecha, tasa real, inflación anualizada)
  alerts.py          detección y consulta de novedades, feed Atom
  notify.py          avisos de la última corrida (job summary, Telegram, mail)
  calendario.py      calendario INDEC y BCRA: scraping, estados, iCalendar
  forecast.py        ETS/ARIMA + backtest (python -m macro.forecast)
  queries.py         capa de lectura con caché
  web/               FastAPI, plantillas Jinja2, CSS y Chart.js
notebooks/           análisis ejecutados (inflación vs. tipo de cambio; tasa real y brecha)
tests/               136 tests (134 en SQLite, 2 más solo con Postgres), sin red
.github/workflows/   CI y actualización diaria
```

## Decisiones de diseño

- **Un conector por fuente con un contrato común.** Cada conector solo sabe pedir datos a su API y devolver pares (fecha, valor). La limpieza la hace una capa aparte, así que sumar una fuente es escribir una clase. Banco Mundial y FMI piden todos los países en un solo request.
- **Catálogo declarativo.** Las series se definen en YAML, no en código. Sumar una serie de una fuente existente es agregar un bloque y revisarlo en un pull request.
- **Idempotencia antes que velocidad.** El upsert por `(serie, fecha)` permite correr la ingesta las veces que haga falta sin duplicar nada. Si un valor viejo cambia, se actualiza y queda contada la revisión.
- **Una fuente caída no frena las demás.** Los errores se registran por serie y la corrida sigue.
- **Postgres como base principal, SQLite como respaldo.** El mismo SQL (`ON CONFLICT`, `RETURNING`) corre en los dos motores detrás de una capa mínima en `macro/db.py`, sin ORM. SQLite sigue siendo lo que se usa al clonar y en el cron cuando no hay una base externa; Postgres es lo que se usa para correr en serio. Los tests corren en los dos.
- **FastAPI con HTML del servidor en vez de Streamlit.** Streamlit es más rápido para prototipar, pero no expone una API y se nota que es un prototipo. Así la API sirve para cualquier cliente y la web carga rápido, sin build de JavaScript.
- **Derivados declarativos.** Las fórmulas viven en el YAML, no esparcidas en la web. Se recalculan en cada ingesta con el mismo upsert. Si falta un insumo, ese punto no existe: no se interpola.
- **Pronósticos honestos.** Se mide el error fuera de muestra contra un modelo ingenuo, y los intervalos salen de esos errores. En varias series el modelo apenas le gana al ingenuo, o no le gana, y la web lo muestra así.

## Pronósticos: qué muestran

Para cada serie se entrena con los últimos 10 años de datos mensuales y se hace un backtest de origen móvil: en cada uno de los últimos 24 meses se entrena solo con lo anterior y se pronostica el mes siguiente. Se elige el modelo con menor error absoluto medio (MAE). Con la base actual:

| Serie | Modelo elegido | MAE | MAE ingenuo |
|---|---|---|---|
| Reservas del BCRA (fin de mes) | ETS | 2.269 M USD | 2.359 M USD |
| Inflación mensual | ETS | 0,39 pp | 0,39 pp |
| EMAE desestacionalizado | ETS | 1,49 | 1,48 |
| Saldo comercial | ETS | 572 M USD | 581 M USD |

La conclusión es esperable: en series macro argentinas, modelos univariados simples casi no le ganan a repetir el último valor. Ver esa comparación es justamente lo que vale del módulo.

## Capturas

| | |
|---|---|
| ![Serie con pronóstico](docs/screenshots/02-serie-pronostico.png) | ![Tipo de cambio](docs/screenshots/03-serie-tipo-de-cambio.png) |
| ![Comparar países](docs/screenshots/04-comparar-paises.png) | ![Buscador](docs/screenshots/05-buscador.png) |
| ![Estado de datos](docs/screenshots/06-estado-de-datos.png) | ![API](docs/screenshots/07-api-docs.png) |
| ![Brecha cambiaria](docs/screenshots/08-brecha-cambiaria.png) | ![Novedades](docs/screenshots/09-novedades.png) |
| ![Calendario](docs/screenshots/10-calendario.png) | ![Región, tasas](docs/screenshots/12-paises-tasas.png) |
| ![Región, tipo de cambio](docs/screenshots/13-paises-tipo-de-cambio.png) | |

## API

| Endpoint | Descripción |
|---|---|
| `GET /api/series?q=&country=&category=&source=` | Lista y búsqueda con último dato y variación. |
| `GET /api/series/{id}` | Metadatos y último dato contra el anterior. |
| `GET /api/series/{id}/observations?start=&end=` | Serie histórica. |
| `GET /api/series/{id}/observations.csv` | Descarga en CSV. |
| `GET /api/series/{id}/forecast` | Pronóstico y métricas del backtest. |
| `GET /api/indicators/{indicador}` | Un indicador en todos los países. |
| `GET /api/compare` | Tabla comparativa entre países. |
| `GET /api/derived` | Indicadores derivados (y el riesgo país) con último dato y fórmula. |
| `GET /api/alerts?kind=&series=&source=&country=&freq=&since=` | Datos nuevos y revisiones detectados en cada ingesta. |
| `GET /feed.atom` | Feed Atom de novedades (sin series diarias salvo `?diarias=1`). |
| `GET /api/calendar?from=&to=&source=&series=&linked=` | Calendario de publicaciones con estado y series vinculadas. |
| `GET /calendario.ics?source=` | Calendario en formato iCalendar. |
| `GET /api/regional` | Panel regional: último dato de cada país por indicador, con fecha, frecuencia, fuente y ranking. |
| `GET /api/regional/vs/{país}` | Argentina contra un país (código ISO3), indicador por indicador. |
| `GET /api/regional/{indicador}?countries=ARG,BRA&start=` | Serie histórica multi-país de un indicador del panel. |
| `GET /api/runs` | Corridas de ingesta y errores. |

## Panel regional

`/paises` compara Argentina con Brasil, Chile, Uruguay, Paraguay, Bolivia, Perú, Colombia y México. Tiene un selector de país, una tabla lado a lado con Argentina, un gráfico con todos los países por indicador (con botón para ocultar Argentina cuando su escala aplana al resto), un ranking regional con el último dato y su fecha, y una matriz con todo. La misma información sale por API en `/api/regional`.

> Las series del panel (BIS y los cinco países nuevos del FMI y del Banco Mundial) se cargan con la ingesta. Hasta la primera corrida del cron diario (o de `make update`, que baja la historia desde 2010 en unos minutos) el panel aparece vacío.

| Indicador | Fuente | Frecuencia | Países con dato |
|---|---|---|---|
| Inflación interanual | [BIS, Long series on consumer prices](https://data.bis.org/topics/CPI) | Mensual | Argentina, Brasil, Chile, Colombia, México, Perú |
| Inflación promedio anual | FMI WEO | Anual | Los nueve |
| Crecimiento del PIB | FMI WEO | Anual | Los nueve |
| Desempleo | FMI WEO | Anual | Los nueve |
| Tasa de política monetaria | [BIS, Central bank policy rates](https://data.bis.org/topics/CBPOL) | Mensual, fin de mes | Argentina (hasta junio de 2025), Brasil, Chile, Colombia, México, Perú |
| Tipo de cambio, variación interanual | [BIS, US dollar exchange rates](https://data.bis.org/topics/XRU), calculada acá sobre el promedio mensual | Mensual | Los nueve (Bolivia termina en abril de 2026, Paraguay en agosto) |
| Riesgo país (spread soberano) | ArgentinaDatos (no oficial) | Diaria | Solo Argentina |
| Deuda bruta del gobierno general (% PIB) | FMI WEO | Anual | Los nueve |
| Cuenta corriente (% PIB) | FMI WEO | Anual | Los nueve |

**Cómo se evita comparar lo que no es comparable.**

- Cada celda lleva su fecha y su frecuencia, y cada indicador avisa cuando las fechas del último dato no coinciden entre países.
- La diferencia contra Argentina se calcula con el último dato de cada país, y se marca "fechas distintas" cuando no son del mismo período. Si alguno de los dos datos está vencido, no se calcula.
- El FMI publica estimaciones para el año en curso: se marcan `est.`.
- El ranking ordena de mayor a menor y solo incluye datos vigentes. Un dato muy atrasado (la última tasa de política de Argentina es de junio de 2025: el BIS informa que desde el 10 de julio de 2025 no hay tasa de política adoptada) figura aparte, sin puesto.
- Los niveles de tipo de cambio no se comparan entre países (cada uno tiene su moneda): se compara la variación interanual del promedio mensual. Positivo = la moneda local se depreció frente al dólar.
- Si la fuente no publica un país, la celda queda vacía y dice que no hay serie. No se completa con otra fuente ni se estima.

**Limitaciones.**

- Uruguay, Paraguay y Bolivia no tienen tasa de política ni inflación mensual: el BIS no los publica en esos conjuntos. Para ellos queda la inflación promedio anual del FMI y el resto de los indicadores anuales.
- Riesgo país solo para Argentina. La única fuente pública y gratuita que encontramos con el spread de los demás países (el EMBIG que publica el BCRP de Perú) responde desde un servidor con protección anti-bots y devuelve una página de verificación en vez de datos, así que no se puede consultar de forma automática. Está documentado en vez de forzarlo. Si en algún momento responde, alcanza con un conector de unas 50 líneas y las series en `config/series.yaml`.
- La inflación del BIS es la que cada oficina de estadística le informa al BIS: puede diferir en decimales de la local (para Argentina, 33,5 % en setiembre de 2026 contra 33,3 % de la compuesta de mensuales del BCRA) y llega con rezago.
- Desempleo: definiciones y coberturas nacionales distintas. El FMI las toma de cada país.

## Actualización diaria

[`.github/workflows/update-data.yml`](.github/workflows/update-data.yml) corre todos los días a las 7:00 de Argentina: ingesta incremental (incluye el panel regional), calendario, pronósticos, avisos de novedades, tests y, si la base es SQLite, commit de `data/macro.db` si cambió.

**Base del cron: secret `DATABASE_URL`.** Es opcional.

- *Si no existe* (el caso por defecto), el workflow actualiza `data/macro.db` y la commitea, como antes. No hace falta configurar nada.
- *Si existe* (por ejemplo `postgresql://usuario:clave@host:5432/base`, de un Neon, Supabase, Railway o RDS accesible desde internet), la ingesta, los pronósticos y los avisos corren contra esa base, el esquema se crea solo la primera vez y **no se commitea ningún archivo**. Para cargarla, migrá antes los datos con `python -m macro.migrate` o dejá que la primera corrida baje toda la historia desde 2010. Los tests del workflow ignoran `DATABASE_URL`: nunca tocan la base real.
- El Postgres tiene que aceptar conexiones desde los runners de GitHub (rango de IPs variable): usá un proveedor administrado con acceso por TLS o abierto por usuario y clave. Los notebooks (`make notebooks`) leen siempre un archivo SQLite (`data/macro.db` o la ruta de `MACRO_DB`), no Postgres.
 Para usar FRED, cargá `FRED_API_KEY` en *Settings → Secrets and variables → Actions* del repo. En *Settings → Actions → General* tiene que estar habilitado "Read and write permissions" para que el workflow pueda commitear.

**Avisos.** Siempre se escribe un resumen en la página del job y se agrega (o abre) un issue "Novedades de datos" con lo que se detectó; si no querés el issue, creá la variable de repositorio `NOTIFY_ISSUES` con valor `false`. Opcionales, por secrets del repo: `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` para Telegram; `SMTP_HOST`, `ALERT_EMAIL_TO` (y `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_EMAIL_FROM`) para mail. Sin ellos, esos canales no hacen nada. Detalle en la [sección 13 de la arquitectura](docs/ARCHITECTURE.md#13-novedades-alertas).

## Calendario de publicaciones

Dos fuentes, ambas páginas públicas que se leen por scraping:

- [INDEC, Calendario de difusión](https://www.indec.gob.ar/indec/web/Calendario-Fecha-0): 2.743 publicaciones, de enero de 2019 a septiembre de 2027.
- [BCRA, Calendario de informes](https://www.bcra.gob.ar/calendario-de-informes/): 96 publicaciones de 2026 (REM, Informe Monetario Mensual, IPOM, etc.).

El BCRA no publica fechas de reuniones ni de anuncios de la tasa de política monetaria, así que no figuran. Las fechas del BCRA pueden reprogramarse y por eso se vuelven a leer todos los días. Cobertura, estados y fragilidades en la [sección 14 de la arquitectura](docs/ARCHITECTURE.md#14-calendario-de-publicaciones). `make update` (o `python -m macro.calendario`) lo actualiza.

## Análisis

Dos informes cortos hechos solo con los datos de la base. Los notebooks están ejecutados (se ven directo en GitHub) y exportados a Markdown y HTML:

| Informe | Pregunta | Lectura |
|---|---|---|
| **Inflación vs. tipo de cambio, 2018-2025** · [notebook](notebooks/01-inflacion-vs-tipo-de-cambio.ipynb) · [markdown](docs/analisis/01-inflacion-vs-tipo-de-cambio.md) · [html](docs/analisis/01-inflacion-vs-tipo-de-cambio.html) | ¿Cuánto de las devaluaciones se traslada a los precios y con cuánta demora? | Correlación de 0,67 entre la inflación mensual y la variación mensual del A3500, que cae a 0,27 con dos meses de rezago. Un punto de depreciación se asocia con 0,5 a 0,65 puntos de inflación acumulados en seis meses, pero ese número se desvanece cuando se controla por la inercia de la inflación: no es un traslado causal. El vínculo cambia con el régimen. |
| **Tasa real y brecha cambiaria** · [notebook](notebooks/02-tasa-real-y-brecha.ipynb) · [markdown](docs/analisis/02-tasa-real-y-brecha.md) · [html](docs/analisis/02-tasa-real-y-brecha.html) | ¿La brecha se mueve con la tasa real? | Con el cepo, tasa real de -11,7 % y brecha del blue de 70 %; antes y después, tasa real positiva y brecha de 2-3 %. Dentro del cepo, la correlación es de -0,68 en niveles y de -0,25 en diferencias: gran parte es tendencia compartida. |

Los dos terminan con lo que los datos no permiten afirmar. `make notebooks` los vuelve a ejecutar.

## Limitaciones

- Los datos anuales del Banco Mundial y del FMI llegan con rezago. El último año del FMI suele ser una estimación.
- Yahoo Finance y ArgentinaDatos no son fuentes oficiales y pueden cambiar sin aviso. El riesgo país que publica ArgentinaDatos proviene del EMBI de J.P. Morgan, habitualmente vía Ámbito: se muestra como no oficial y no se presenta como un dato de J.P. Morgan.
- Las novedades solo existen desde que se empezó a guardar el historial: la primera carga de cada serie no genera avisos.
- El calendario depende del formato de dos páginas web que no tienen API; si cambian, la actualización lo informa y conserva lo anterior.
- La base SQLite commiteada hace crecer el historial de git. Con una base Postgres externa y el secret `DATABASE_URL`, el cron deja de commitear.
- `docker-compose.yml` y el job de CI con Postgres se escribieron con la configuración estándar de las imágenes oficiales; los tests de este repo se corrieron contra un PostgreSQL 16 real, pero no dentro de Docker.
- El panel regional compara lo que las fuentes públicas permiten (ver [Panel regional](#panel-regional)): hay países sin tasa de política ni inflación mensual y el riesgo país es solo de Argentina.

## Licencia

MIT. Los datos pertenecen a sus fuentes y se usan según sus términos.
