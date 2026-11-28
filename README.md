# Macro Dashboard

Réplica a escala chica de [Trading Economics](https://tradingeconomics.com/): un agregador de datos macroeconómicos que junta series de fuentes oficiales, las normaliza en un esquema único, las actualiza todos los días y las muestra en una web con gráficos, comparación entre países y pronósticos con backtest.

Cubre **Argentina, Brasil, Chile, México y Estados Unidos**. Suma series oficiales, cotizaciones y riesgo país de una fuente no oficial, e indicadores derivados (brecha cambiaria, tasa real ex ante e inflación anualizada).

![Inicio](docs/screenshots/01-inicio.png)

## Qué hace

- **Ingesta desde 7 fuentes**, con un conector por fuente: datos.gob.ar (INDEC y Ministerio de Economía), API del BCRA, Banco Mundial, FMI, FRED (opcional), Yahoo Finance (no oficial) y ArgentinaDatos (no oficial: dólar blue/MEP/CCL y riesgo país).
- **Indicadores derivados**, recalculados en cada ingesta: brecha del blue, MEP y CCL contra el A3500, tasa real ex ante de BADLAR, TAMAR y plazos fijos (Fisher, usando el REM), e inflación mensual anualizada, de 3 meses y interanual compuesta.
- **Actualización incremental e idempotente**: vuelve a pedir una ventana reciente para capturar revisiones, hace upsert por `(serie, fecha)` y registra cada corrida, error y revisión.
- **API REST** con FastAPI y documentación automática en `/docs`.
- **Web**: indicadores destacados, buscador, página por serie con gráfico histórico, último dato contra el anterior, comparación entre países, descarga en CSV y página de estado de los datos. Cada serie muestra su fuente con link al original.
- **Pronósticos** ETS y ARIMA para cuatro series mensuales, elegidos por backtest de origen móvil y comparados contra un modelo ingenuo. Se muestran siempre como modelo, no como dato.
- **Novedades**: cada actualización detecta datos nuevos y revisiones por serie, los guarda y los muestra en `/novedades`, en `/api/alerts` y en un feed Atom (`/feed.atom`). El workflow diario además los resume en el job, los agrega a un issue de GitHub y, si hay secrets, los manda por Telegram o mail.
- **Calendario de publicaciones** del INDEC y del BCRA (`/calendario`, `/api/calendar` y exportación `.ics`), con el estado de cada publicación en la base: próxima, cargada o "salió, falta cargar". Las fechas son las que publican las dos instituciones; no se estima ninguna.
- **Dos notebooks de análisis** hechos con los datos de la base, ejecutados y exportados (ver [Análisis](#análisis)).
- **Cron diario** en GitHub Actions que actualiza la base y la commitea.
- **102 tests** de conectores (sin red, con respuestas grabadas), normalización, upsert, ingesta, backtest, derivados, novedades, avisos, calendario y API.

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
| `make seed` | Borra la base y la reconstruye desde cero con toda la historia (unos 20 segundos). |
| `make test` | Corre los tests. |
| `make notebooks` | Ejecuta los notebooks contra la base y regenera `docs/analisis`. |
| `make screenshots` | Saca las capturas de `docs/screenshots` con la app corriendo. |
| `make zip` | Arma `../macro-dashboard.zip` sin el entorno virtual. |

Para sumar las series de FRED, sacá una API key gratis en [fred.stlouisfed.org](https://fred.stlouisfed.org/docs/api/api_key.html) y exportala antes de la ingesta: `export FRED_API_KEY=tu_key`. Sin la key, esas series se omiten y el resto funciona igual.

## Fuentes e indicadores

| Fuente | Indicadores | Frecuencia |
|---|---|---|
| [BCRA, API Estadísticas v4](https://www.bcra.gob.ar/BCRAyVos/catalogo-de-APIs-banco-central.asp) | Reservas internacionales, tipo de cambio mayorista y minorista, BADLAR, TAMAR, base monetaria, inflación mensual e interanual, expectativa de inflación (REM) | Diaria y mensual |
| [datos.gob.ar, Series de Tiempo](https://datos.gob.ar/series) | EMAE desestacionalizado, inflación núcleo interanual, desocupación (EPH), saldo comercial | Mensual y trimestral |
| [FMI, WEO DataMapper](https://www.imf.org/external/datamapper/) | Crecimiento del PIB real, inflación promedio, desempleo, deuda pública (% PIB), cuenta corriente (% PIB) para los 5 países | Anual |
| [Banco Mundial, WDI](https://data.worldbank.org/) | Inflación (IPC), crecimiento del PIB, reservas totales, balanza de bienes y servicios (% PIB) para los 5 países | Anual |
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
tests/               102 tests, sin red
.github/workflows/   CI y actualización diaria
```

## Decisiones de diseño

- **Un conector por fuente con un contrato común.** Cada conector solo sabe pedir datos a su API y devolver pares (fecha, valor). La limpieza la hace una capa aparte, así que sumar una fuente es escribir una clase. Banco Mundial y FMI piden todos los países en un solo request.
- **Catálogo declarativo.** Las series se definen en YAML, no en código. Sumar una serie de una fuente existente es agregar un bloque y revisarlo en un pull request.
- **Idempotencia antes que velocidad.** El upsert por `(serie, fecha)` permite correr la ingesta las veces que haga falta sin duplicar nada. Si un valor viejo cambia, se actualiza y queda contada la revisión.
- **Una fuente caída no frena las demás.** Los errores se registran por serie y la corrida sigue.
- **SQLite con SQL estándar.** Cero instalación y el proyecto funciona al clonarlo. El upsert usa `ON CONFLICT`, que también existe en Postgres.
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
| ![Calendario](docs/screenshots/10-calendario.png) | |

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
| `GET /api/runs` | Corridas de ingesta y errores. |

## Actualización diaria

[`.github/workflows/update-data.yml`](.github/workflows/update-data.yml) corre todos los días a las 7:00 de Argentina: ingesta incremental, calendario, pronósticos, avisos de novedades, tests y commit de `data/macro.db` si cambió. Para usar FRED, cargá `FRED_API_KEY` en *Settings → Secrets and variables → Actions* del repo. En *Settings → Actions → General* tiene que estar habilitado "Read and write permissions" para que el workflow pueda commitear.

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
- La base commiteada hace crecer el historial de git. Con más series, la base pasa a Postgres (ver el camino de escala en la arquitectura).

## Licencia

MIT. Los datos pertenecen a sus fuentes y se usan según sus términos.
