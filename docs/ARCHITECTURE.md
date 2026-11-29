# Arquitectura de Macro Dashboard

Réplica a escala chica de un agregador de datos macroeconómicos tipo Trading Economics. Junta series de fuentes oficiales gratuitas, las normaliza, las guarda en una base propia y las muestra en una web con gráficos, comparación entre países y pronósticos.

## 1. Objetivos y no objetivos

**Objetivos**
- Centralizar entre 50 y 100 series macro de Argentina, Brasil, Chile, México y Estados Unidos en un esquema único.
- Actualizar todo una vez por día sin intervención manual.
- Mostrar cada serie con su fuente, link al original, unidad, frecuencia y fecha del último dato.
- Comparar países con el mismo indicador.
- Pronosticar algunas series con modelos estadísticos simples y medir qué tan bien predicen.
- Calcular indicadores derivados (brecha cambiaria, tasa real ex ante, inflación anualizada) a partir de series ya guardadas, y mostrarlos en la web y en la API.
- Que se levante en una computadora con dos comandos (`make setup` y `make run`).

**No objetivos**
- Datos en tiempo real o intradiarios.
- Cuentas de usuario, alertas o pagos.
- Pronósticos "de verdad" para tomar decisiones de inversión. El módulo de pronóstico es un ejercicio metodológico y se rotula como modelo.
- Redistribuir comercialmente datos de mercado de terceros.

## 2. Requerimientos

**Funcionales**
1. Ingesta desde varias fuentes, con un conector por fuente.
2. Catálogo de series declarativo (un archivo YAML), sin tocar código para sumar una serie de una fuente existente.
3. API REST para listar, buscar y leer series, observaciones, comparaciones y pronósticos.
4. Web con: inicio con indicadores destacados, buscador, página por serie con gráfico histórico, último dato contra el anterior, tabla comparativa por país y página de estado de la ingesta.
5. Pronóstico con backtest para un subconjunto de series.
6. Series derivadas declaradas en el catálogo, recalculadas en cada ingesta, sin inventar valores faltantes.

**No funcionales**
- **Idempotencia:** correr la ingesta dos veces seguidas no duplica ni rompe nada.
- **Tolerancia a fallas:** si una fuente se cae, el resto se actualiza igual y queda registrado el error.
- **Trazabilidad:** cada corrida queda en una tabla con filas insertadas, revisadas y errores, y cada error con la serie que lo causó.
- **Respeto a las fuentes:** límite de requests por segundo y reintentos con backoff.
- **Portabilidad:** SQLite por defecto, SQL estándar para pasar a Postgres sin reescribir.
- **Rendimiento:** respuestas de la API por debajo de 100 ms con la base local.
- **Testeable:** los conectores se prueban sin red, con respuestas grabadas.

## 3. Diagrama

```mermaid
flowchart LR
    subgraph Fuentes oficiales
        A1[datos.gob.ar<br/>INDEC / Economía]
        A2[BCRA API v4]
        A3[Banco Mundial API]
        A4[FMI DataMapper]
        A5[FRED<br/>opcional]
        A6[Yahoo Finance<br/>no oficial]
        A7[ArgentinaDatos<br/>no oficial]
        A8[BIS<br/>tasas, FX, inflación]
    end

    subgraph Ingesta
        C[Conectores<br/>uno por fuente]
        N[Normalización<br/>fechas, unidades, nulos]
        U[Upsert idempotente]
        D[Derivación<br/>brecha, tasa real, infl. anualizada]
    end

    S[(PostgreSQL<br/>o SQLite)]
    F[Pronóstico<br/>ETS / ARIMA + backtest]
    API[FastAPI<br/>JSON + HTML]
    W[Web<br/>Jinja + Chart.js]
    GH[GitHub Actions<br/>cron diario]

    A1 & A2 & A3 & A4 & A5 & A6 & A7 & A8 --> C --> N --> U --> S
    S --> D --> S
    S --> F --> S
    S --> API --> W
    GH -. dispara .-> C
    GH -. dispara .-> F
```

## 4. Componentes

### 4.1 Ingesta (ETL)
- **Catálogo** (`config/series.yaml`): define cada serie con id, fuente, clave en la fuente, país, indicador, unidad, frecuencia, escala y link. Para Banco Mundial y FMI se define el indicador una vez y se expande a los diez países (cada indicador puede traer su propia lista de países, para pedir solo lo que la fuente publica).
- **Conectores** (`macro/connectors/`): una clase por fuente que hereda de `Connector`. Cada una sabe pedir datos a su API y devolver una lista de `Observation(date, value)` por serie. Se registran en un diccionario, así que sumar una fuente nueva es escribir una clase y una línea de registro. Los conectores que permiten pedir varias series juntas (Banco Mundial, FMI) implementan `fetch_many` para hacer un request por indicador y no uno por país.
- **Cliente HTTP compartido**: timeout, reintentos con backoff exponencial ante errores de red, 429 y 5xx, y un límite de requests por segundo por fuente.
- **Normalización** (`macro/normalize.py`): fechas al inicio del período según la frecuencia, aplicación de escala (por ejemplo, 0,079 a 7,9 %), descarte de nulos y no numéricos, deduplicación por fecha.
- **Orquestador** (`macro/ingest.py`): recorre el catálogo agrupado por fuente, decide el rango a pedir, llama al conector, normaliza, hace el upsert y registra la corrida. Al final llama a `macro.derive` para recalcular las series derivadas.
- **Derivación** (`macro/derive.py`): lee observaciones ya guardadas y escribe series nuevas con el mismo upsert idempotente. Las fórmulas y los insumos se declaran en `config/series.yaml` bajo `derived:`. No hay conector para la fuente lógica `derived`. Si falta un insumo, esa fecha o esa serie se omite; no se interpola ni se rellena.

### 4.2 Almacenamiento
PostgreSQL si existe `DATABASE_URL`; si no, SQLite en `data/macro.db`. Todo el acceso pasa por `macro/db.py` con SQL estándar (`INSERT ... ON CONFLICT DO UPDATE`, `RETURNING`), que corre igual en los dos motores. Los cambios de esquema se aplican con una lista de migraciones versionadas (tabla `schema_migrations`) al iniciar. Detalle en la [sección 16](#16-postgres).

### 4.3 API
FastAPI con dos caras sobre la misma capa de consultas:
- `/api/...`: JSON para cualquier cliente. Documentación automática en `/docs`.
- Páginas HTML renderizadas en el servidor con Jinja2.

Las dos usan `macro/queries.py`, que calcula el último dato contra el anterior (en puntos porcentuales para tasas y en porcentaje para niveles) y hace la búsqueda sin distinguir tildes.

### 4.4 Frontend
HTML renderizado en el servidor, CSS propio y Chart.js servido localmente para los gráficos. No hay build de JavaScript.

### 4.5 Scheduler
Un workflow de GitHub Actions corre todos los días a las 10:00 UTC (7:00 en Argentina): instala dependencias, corre la ingesta incremental, actualiza el calendario de publicaciones, recalcula los pronósticos, manda los avisos de novedades, corre los tests y commitea la base si cambió. También se puede disparar a mano.

### 4.6 Pronóstico
`macro/forecast.py` toma las series marcadas con `forecast: true` (reservas, inflación mensual, EMAE y saldo comercial), las lleva a frecuencia mensual (las diarias, al último dato de cada mes completo) y usa los últimos 10 años.

- **Modelos:** ETS (Holt con tendencia amortiguada) y ARIMA(1,1,1).
- **Backtest de origen móvil:** en cada uno de los últimos 24 meses entrena solo con los datos anteriores y pronostica un mes. Se calcula MAE y MAPE, y también el MAE de un modelo ingenuo (repetir el último valor).
- **Selección:** gana el modelo con menor MAE. Como se elige y se reporta sobre la misma ventana, el error reportado es algo optimista. Con más tiempo, se separaría una ventana de validación y otra de prueba.
- **Intervalos:** empíricos, con el cuantil 80 % de los errores absolutos del backtest, ensanchados con la raíz del horizonte. No asumen normalidad ni dependen de residuos dentro de muestra, que en series con quiebres (Argentina 2023-24) dan rangos poco realistas.
- **Salida:** pronóstico a 6 meses en `forecasts` y métricas en `forecast_metrics`. En la web se muestra con la etiqueta "Modelo estadístico, no es un dato oficial" y con la mejora contra el ingenuo, aunque sea negativa.

### 4.7 Indicadores derivados
Se calculan después de cada ingesta (y por lo tanto también en el cron diario) a partir de series ya guardadas. Quedan en la misma tabla `observations`, con `source_id = derived`. En la web se ven en "Indicadores derivados" y en la API en `/api/derived` y como series normales.

**Brecha cambiaria.** `((cotización vendedora / A3500) - 1) x 100`. El denominador es siempre el tipo de cambio mayorista Com. A3500 del BCRA (`arg-tc-mayorista`). El numerador es el dólar blue, el MEP (casa `bolsa`) o el CCL (casa `contadoconliqui`), ingeridos desde [ArgentinaDatos](https://argentinadatos.com/), una API no oficial que agrega cotizaciones, en general a partir de Ámbito. Si un día no hay A3500, se usa el último valor de hasta 7 días antes. Si el rezago es mayor, ese punto no se calcula. Historia útil: blue desde 2011, CCL desde 2013, MEP desde octubre de 2018.

**Tasa real ex ante.** Fórmula de Fisher: `(1 + i)/(1 + π^e) - 1`, no una resta simple. `i` es la TNA del día (BADLAR, TAMAR o depósitos a 30 días, todas del BCRA). `π^e` es la última mediana del REM de inflación esperada a 12 meses (variable 29 del BCRA, `arg-rem-inflacion-12m`) con fecha igual o anterior, hasta 100 días. El REM se pudo obtener de la API del BCRA; no hizo falta una alternativa ex post. La encuesta del mes se guarda el día 1, así que en los primeros días del mes el cálculo puede adelantarse un poco a la publicación real de la encuesta.

**Inflación anualizada.** A partir del IPC mensual del BCRA (`arg-inflacion-mensual`):
- del mes: `((1 + m/100) ^ 12 - 1) x 100`
- de 3 meses: producto de tres meses consecutivos, elevado a 4, menos 1
- interanual compuesta: producto de 12 meses consecutivos, menos 1

Si falta un mes en la ventana, ese punto no se calcula. La interanual compuesta debería acercarse al IPC interanual oficial (`arg-inflacion-interanual`), que se sigue publicando como serie de fuente.

**Riesgo país.** No es una serie calculada: se ingesta de [ArgentinaDatos, `/v1/finanzas/indices/riesgo-pais`](https://api.argentinadatos.com/v1/finanzas/indices/riesgo-pais), que publica el EMBI Argentina de J.P. Morgan, habitualmente a partir de Ámbito. Historia desde enero de 1999, en puntos básicos. Se muestra en la misma sección porque es el indicador que se pidió junto a los derivados, y se rotula como no oficial. No se redistribuye el dato de J.P. Morgan de forma directa.

## 5. Modelo de datos

```mermaid
erDiagram
    schema_migrations
    sources ||--o{ series : publica
    series ||--o{ observations : tiene
    series ||--o{ forecasts : tiene
    series ||--o{ forecast_metrics : tiene
    ingestion_runs ||--o{ ingestion_errors : registra
    ingestion_runs ||--o{ releases : detecta
    series ||--o{ releases : tiene

    sources {
        text id PK
        text name
        text short
        text url
        int official
    }
    series {
        text id PK
        text source_id FK
        text source_key
        text indicator
        text name
        text country
        text category
        text unit
        text frequency
        real scale
        text source_url
        text notes
        int forecast
        int active
        text last_date
        text updated_at
    }
    observations {
        text series_id PK
        text date PK
        real value
        text fetched_at
        int revision_count
    }
    forecasts {
        text series_id PK
        text date PK
        text model
        real yhat
        real lo80
        real hi80
        text created_at
    }
    forecast_metrics {
        text series_id PK
        text model
        int horizon
        int n_origins
        real mae
        real mape
        real naive_mae
        int selected
        text created_at
    }
    ingestion_runs {
        int id PK
        text started_at
        text finished_at
        text mode
        int inserted
        int revised
        int errors
    }
    ingestion_errors {
        int run_id FK
        text series_id
        text message
    }
    releases {
        int id PK
        int run_id FK
        text series_id FK
        text kind
        text obs_date
        real value
        text prev_date
        real prev_value
        int n_new
        text detected_at
    }
    calendar_events {
        text id PK
        text source
        text event_date
        text event_time
        text title
        text period
        text url
    }
    calendar_sources {
        text source PK
        text fetched_at
        int n_events
        text first_date
        text last_date
    }
```

- **Clave natural** de una observación: `(series_id, date)`. Es lo que hace idempotente al upsert.
- `indicator` agrupa series comparables entre países (por ejemplo `gdp_growth`).
- `revision_count` cuenta cuántas veces cambió un valor ya guardado.
- `active = 0` marca series que salieron del catálogo. Sus datos no se borran.

## 6. Flujo de datos

1. El scheduler (o `make update`) ejecuta `python -m macro.ingest`.
2. El orquestador sincroniza `sources` y `series` con el catálogo.
3. Para cada fuente, calcula desde qué fecha pedir cada serie y llama al conector.
4. El conector devuelve observaciones crudas; la normalización las limpia.
5. Upsert en `observations` en una transacción por serie. Se actualizan `last_date` y `updated_at`.
6. Con las filas insertadas o revisadas del upsert, `macro.alerts` guarda las novedades (sección 13).
7. `macro.derive` recalcula las series derivadas con lo ya guardado y hace el mismo upsert (y las mismas novedades).
8. Se registra la corrida en `ingestion_runs` y los errores en `ingestion_errors`.
9. `python -m macro.calendario` actualiza el calendario de publicaciones (sección 14).
10. `python -m macro.forecast` recalcula pronósticos y métricas.
11. `python -m macro.notify` avisa las novedades de la corrida (resumen del job, issue, Telegram, mail).
12. La API lee de la base; la caché se invalida sola porque la clave incluye el id de la última corrida.

## 7. Estrategia de actualización

- **Incremental:** se pide desde `last_date` menos una ventana de revisión según frecuencia (diaria 30 días, mensual 12 meses, trimestral 8 trimestres). Las anuales de Banco Mundial y FMI se piden completas porque son pocas filas y se revisan seguido.
- **Carga completa:** `--full` ignora `last_date` y pide desde `MACRO_FULL_LOAD_START` (2010 por defecto) en las fuentes que aceptan rango de fechas (BCRA, Yahoo, FRED). datos.gob.ar, Banco Mundial y FMI devuelven la historia completa de la serie.
- **Upsert idempotente:** `INSERT ... ON CONFLICT(series_id, date) DO UPDATE` solo cuando el valor cambió. Si cambió, suma uno a `revision_count`.
- **Reintentos:** hasta 4 intentos con backoff exponencial (1, 2, 4 s) ante timeouts, 429 y 5xx. Un 4xx distinto de 429 no se reintenta.
- **Rate limit:** intervalo mínimo entre requests por conector (por ejemplo 0,3 s para datos.gob.ar).
- **Aislamiento de fallas:** un error en una serie se registra y se sigue con la próxima. La corrida termina con código distinto de cero solo si falló todo.

## 8. Caché

- **En proceso:** las consultas pesadas (comparación y listado o búsqueda) se guardan en un diccionario con TTL de 10 minutos. La clave incluye el archivo de la base, el id de la última corrida de ingesta y la fecha del último pronóstico, así que una ingesta nueva invalida todo sin coordinación.
- **HTTP:** la API responde con `Cache-Control: public, max-age=300`. Con los datos actualizados una vez por día, alcanza.
- **A escala:** reemplazar el diccionario por Redis y poner un CDN delante de las respuestas JSON.

## 9. Calidad de datos

- **Faltantes:** los nulos se descartan, no se rellenan. El gráfico muestra huecos. Ningún valor se inventa.
- **Revisiones:** las fuentes corrigen datos viejos (PIB, EMAE). La ventana de revisión los vuelve a pedir y `revision_count` deja registro.
- **Unidades:** cada serie declara su unidad y una escala para llevarla a esa unidad. Las tasas se guardan en porcentaje (7,9 y no 0,079).
- **Frecuencia:** las fechas se guardan al inicio del período (`2026-04-01` es el segundo trimestre de 2026). La frecuencia se guarda en la serie y no se mezcla en un mismo gráfico sin avisar.
- **Datos no oficiales:** las series de Yahoo Finance quedan marcadas como `official = 0` y la web lo muestra.
- **Estimaciones:** el FMI publica estimaciones para el año en curso y proyecciones futuras. Se guardan solo hasta el año actual y la serie lo aclara en sus notas.
- **Frescura:** la página de estado muestra la fecha del último dato de cada serie y marca las atrasadas respecto de su frecuencia.

## 10. Camino de escala: de 50 a 50.000 series

| Etapa | Series | Cambios |
|---|---|---|
| Hoy | 50 a 160 | Postgres (o SQLite), un proceso, cron diario en GitHub Actions. Con SQLite la base va commiteada en el repo; con Postgres externo, no. |
| 1 | ~1.000 | Postgres administrado. La base sale del repo. Ingesta en paralelo por fuente con un pool de workers. Catálogo en la base en vez de YAML. Búsqueda en SQL en vez de filtrar en memoria. |
| 2 | ~10.000 | Cola de tareas (Celery o RQ) con una tarea por serie y prioridad según frecuencia. Calendario de publicación por fuente para pedir solo cuando hay dato nuevo. Redis para caché. Índices por `(series_id, date)` y particionado por año. |
| 3 | ~50.000 | TimescaleDB o ClickHouse para observaciones, metadata en Postgres. Búsqueda con full text (Postgres `tsvector` u OpenSearch). API detrás de CDN. Monitoreo de frescura con alertas. Equipo de curaduría para el catálogo. |

Lo que no cambia en ninguna etapa: el contrato del conector, la clave natural de las observaciones y el upsert idempotente. Por eso se pueden reemplazar las piezas de a una.

## 11. Decisiones técnicas y trade-offs

| Decisión | Por qué | Lo que se resigna |
|---|---|---|
| Python | Ecosistema de datos (pandas, statsmodels) y conectores simples. | Menos rendimiento que Go para ingesta masiva. No importa a esta escala. |
| PostgreSQL principal, SQLite de respaldo | Postgres para correr en serio (concurrencia, base fuera del repo); SQLite para clonar y mirar sin instalar nada. El mismo SQL corre en los dos. | Una capa propia mínima en lugar de un ORM, y dos motores que probar (la suite corre en ambos). |
| FastAPI | Tipado, validación y documentación OpenAPI automática. Sirve JSON y HTML desde el mismo proceso. | Nada relevante. |
| Web con Jinja + Chart.js en vez de Streamlit | Streamlit es más rápido de armar pero se ve como un prototipo y no expone una API. Así queda una separación clara entre API y presentación, y la web carga rápido. | Más HTML y CSS a mano. |
| Sin framework de frontend (React) | No hace falta estado complejo. Evita un build de Node. | Si crece la interactividad, migrar a Next.js consumiendo la misma API. |
| Catálogo en YAML | Legible, versionado en git, revisable en un pull request. | Con miles de series conviene pasarlo a la base. |
| GitHub Actions como scheduler | Gratis, sin servidor, con logs. | Granularidad mínima de 5 minutos y sin garantía de horario exacto. |
| Base commiteada en el repo | El proyecto se ve funcionando al clonar, sin correr la ingesta. | El historial de git crece con cada actualización. En la etapa 1 se mueve a Postgres. |
| ETS y ARIMA de statsmodels | Modelos clásicos, explicables y con intervalos. | No capturan quiebres de régimen, frecuentes en Argentina. Por eso el backtest contra el ingenuo. |
| yfinance para mercados | Gratis y simple. | No es oficial ni tiene garantías. Se marca como tal. |

## 12. Roadmap

1. **MVP (hecho):** 7 fuentes más una capa de derivados, ~80 series (más FRED si hay key), catálogo YAML, ingesta incremental, API con descarga CSV, web, pronóstico con backtest, cron diario, tests.
2. **Calendario de publicaciones, novedades y notebooks de análisis (hecho):** secciones 13 a 15.
3. Tipo de cambio real y más series derivadas (ya está la brecha, la tasa real y la inflación anualizada).
4. Exportar a Excel y descargar varias series juntas.
5. Postgres (hecho, ver sección 16) y despliegue (Render o Fly.io) con la base fuera del repo.
6. Más fuentes: OCDE, BCB (Brasil), Banco Central de Chile, Banxico.
7. Calendario del BCRA con reuniones y anuncios de la tasa de política monetaria, si el BCRA llega a publicarlo (hoy no existe).

## 13. Novedades (alertas)

**Qué es una novedad.** Cada corrida de ingesta compara lo que bajó de las fuentes con lo que ya estaba guardado. `db.upsert_observations` devuelve, además de los contadores, la lista de filas insertadas o revisadas, y `macro/alerts.py` las convierte en filas de la tabla `releases`:

- **Dato nuevo (`new`):** observaciones con fecha posterior a la última que tenía la serie. Si llegan varias juntas (por ejemplo, el lunes), se guarda una sola con la última fecha y la cantidad en `n_new`. Se guarda también el valor anterior.
- **Revisión (`revision`):** una observación que ya existía cambió de valor. Se guarda el valor viejo. Máximo cinco por serie y corrida, las más recientes.

**Qué no es una novedad.**

- La primera carga de una serie (sin datos previos). Cargar diez años de historia no es un aviso.
- Rellenar un hueco con una fecha anterior a la última.
- Las revisiones de las series derivadas (consecuencia de la revisión de un insumo, que ya tiene su aviso) y las de Yahoo Finance (la última barra diaria se mueve durante el día).

Estas reglas están en el docstring de `macro/alerts.py` y cubiertas por `tests/test_alerts.py`. Como la detección compara contra la corrida anterior, correr la ingesta dos veces seguidas no duplica nada.

**Dónde se ve.**

| Superficie | Detalle |
|---|---|
| `/novedades` | Feed agrupado por día, con filtros por tipo, fuente y país. Por defecto sin series diarias (cotizaciones, reservas), que cambian todos los días; se incluyen con `diarias=1`. |
| `/api/alerts` | JSON. Filtros: `kind` (`new` o `revision`), `series`, `source`, `country`, `freq` (por ejemplo `M,Q,A`), `run_id`, `since`, `limit`. |
| `/feed.atom` | Atom 1.0 para cualquier lector de feeds. Mismos criterios que la página (sin diarias salvo `?diarias=1`). Los ids de las entradas son estables. |
| Portada y página de cada serie | Últimas novedades y próxima publicación. |

**Avisos fuera de la web** (`python -m macro.notify`, un paso del workflow diario). Avisa solo lo de la última corrida y, por defecto, sin series diarias:

1. **Resumen del job** de GitHub Actions (`$GITHUB_STEP_SUMMARY`): siempre que haya novedades.
2. **Issue "Novedades de datos"** (etiqueta `novedades`): si no hay uno abierto lo crea; si hay, agrega un comentario. Usa el `GITHUB_TOKEN` del workflow (permiso `issues: write`). Se desactiva creando la variable de repositorio `NOTIFY_ISSUES` con valor `false`.
3. **Telegram:** si existen los secrets `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`.
4. **Mail:** si existen `SMTP_HOST` y `ALERT_EMAIL_TO` (opcionales `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_EMAIL_FROM`).

Sin secrets, Telegram y mail no hacen nada. Un canal que falla se registra y no corta a los demás. Con la variable `DASHBOARD_URL` del repositorio, los avisos llevan links absolutos a las series. Los pasos de GitHub Actions no se pueden probar desde acá: lo que sí tiene tests es la lógica de `notify.py` (selección, texto, Telegram con transporte simulado, mail con SMTP simulado).

**Limitación.** La base se commitea en el repo y el historial de novedades vive en ella; si se reconstruye con `make seed`, el historial se pierde (y la carga completa no genera avisos, por diseño).

## 14. Calendario de publicaciones

**Fuentes.** Dos páginas públicas, sin API documentada. No se estima ni se completa ninguna fecha a mano.

| Fuente | Qué trae | Cómo se lee | Cobertura (28/11/2026) |
|---|---|---|---|
| INDEC, [Calendario de difusión](https://www.indec.gob.ar/indec/web/Calendario-Fecha-0) | Todas las publicaciones del INDEC, con fecha y hora. | La página arma el calendario con un pedido AJAX a `/Calendario/Fecha/0` (requiere el header `X-Requested-With: XMLHttpRequest`), que devuelve HTML con el JSON en una variable JavaScript (`var CalendarJson`). | 2.743 publicaciones, del 03/01/2019 al 30/09/2027. |
| BCRA, [Calendario de informes](https://www.bcra.gob.ar/calendario-de-informes/) | Cronograma anual: REM, Informe Monetario Mensual, IPOM, Informe de Estabilidad Financiera, Boletín Estadístico, Informe sobre Bancos, Balance Cambiario, etc. | Tabla HTML. | 96 publicaciones, solo 2026 (hasta el 31/12/2026). El BCRA aclara que las fechas pueden reprogramarse. Se publica al cierre del día hábil, sin hora. |

**Lo que falta y por qué.**

- El BCRA **no publica un calendario de reuniones ni de anuncios de la tasa de política monetaria**: su página de comunicados lista solo los ya emitidos. Por eso no hay fechas de decisiones de tasa en el calendario. No se infieren de reglas viejas (el esquema de COPOM mensual de 2018 ya no rige).
- No hay fechas del BCRA para 2027 porque todavía no las publicó.
- Los calendarios en PDF del INDEC (`calendario_2sem2026.pdf`, `calendario_1sem2027.pdf`) tienen la misma información que la página, que es la que se usa.

**Fragilidad.** Ambos son scraping de HTML. Si cambia el formato, el parser levanta un error explícito (`ConnectorError`), la actualización conserva lo que ya había y el paso del workflow está marcado `continue-on-error`. Los parsers tienen tests con extractos reales de las dos páginas (`tests/fixtures/indec_calendar.html` y `bcra_calendar.html`, de los que se sacaron los datos personales de quien cargó cada fila).

**Modelo.** Tablas `calendar_events` (una fila por publicación: fecha, hora si la hay, título, período de referencia, link) y `calendar_sources` (cuándo se consultó cada fuente, cuántas publicaciones y qué rango de fechas). Al actualizar, las fechas pasadas se conservan siempre; de las futuras se borra lo que la fuente dejó de listar (reprogramaciones).

**Período y series vinculadas.** El período de referencia sale del final del título ("... Octubre de 2026", "... Tercer trimestre de 2026"); si el título tiene dos períodos, queda vacío. En el REM el período es el mes anterior a la publicación, porque el propio informe dice "publicado el 5 de noviembre, relevamiento del 28 al 30 de octubre". La sección `calendar_links` de `config/series.yaml` une publicaciones con series por expresión regular sobre el título: IPC nacional con inflación mensual, interanual y núcleo; EMAE; Intercambio comercial (ICA); Mercado de trabajo (EPH); REM con la expectativa a 12 meses. Las publicaciones sin regla (la mayoría) se muestran sin vínculo.

**Estado de cada publicación** (se calcula al consultar, no se guarda):

| Estado | Cuándo |
|---|---|
| Próximo / Hoy | La fecha (y hora, si hay) no pasó. |
| Cargado en la base | Pasó la fecha y todas las series vinculadas tienen un dato igual o posterior al período. Si hubo una novedad registrada se muestra el día en que se detectó. |
| Cargado en parte | Algunas series sí y otras no. |
| Salió, falta cargar | Pasó la fecha y la base todavía no tiene el dato. Es información real, no un error: datos.gob.ar suele actualizarse días después de que el INDEC publica. |
| Fecha pasada | Publicación sin series vinculadas: solo se sabe que la fecha pasó. |

**Superficies.** `/calendario` (próximos 45 días y últimos 14, o un mes entero con `?mes=2026-12`; filtros por fuente y por series del dashboard), `/api/calendar` (filtros `from`, `to`, `source`, `series`, `linked`, `q`) y `/calendario.ics` (iCalendar con zona horaria de Buenos Aires: las del INDEC con hora, 30 minutos; las del BCRA de día completo). Argentina no tiene horario de verano, así que la zona se define con un desplazamiento fijo de -03:00.

## 15. Notebooks de análisis

En `notebooks/` hay dos análisis cortos hechos solo con datos de la base (`MACRO_DB` permite apuntar a otra):

1. `01-inflacion-vs-tipo-de-cambio.ipynb`: traslado de devaluaciones a precios entre 2018 y 2025 (correlaciones con rezago, regresión de rezagos distribuidos con errores HAC, modelo con inercia, ventanas móviles, causalidad en los dos sentidos).
2. `02-tasa-real-y-brecha.ipynb`: relación entre la tasa real ex ante y la brecha del blue y del CCL, por régimen cambiario, en niveles y en diferencias.

Se entregan **ejecutados** (con tablas y gráficos guardados) y exportados a `docs/analisis/` en Markdown (se ve en GitHub) y HTML autónomo. `make notebooks` (o `python scripts/notebooks.py`) los vuelve a ejecutar contra la base actual y regenera las exportaciones. El texto de cada notebook cita números de la base al 28/11/2026; las celdas de código recalculan todo, pero el texto hay que revisarlo a mano si los datos cambian (las ventanas terminan en diciembre de 2025, así que solo lo movería una revisión de datos oficiales). `tests/test_notebooks.py` verifica que estén ejecutados, sin errores y con gráficos.


## 16. Postgres

**Qué se hizo.** `macro/db.py` abre la base que indique `DATABASE_URL` (psycopg 3) o, si no hay, el archivo SQLite. El resto del código (consultas, ingesta, derivadas, novedades, calendario, pronósticos, API) sigue escrito con marcadores `?` y filas accesibles por nombre; la capa adapta eso a cada driver. No se usó un ORM: son diez tablas y consultas simples, y un ORM habría reescrito todo sin ganar nada.

**Diferencias que absorbe la capa:**

| Tema | SQLite | PostgreSQL |
|---|---|---|
| Marcadores | `?` | `%s` (se convierte, respetando literales entre comillas) |
| Filas | `sqlite3.Row` | clase `Row` (tupla con acceso por nombre) |
| Claves autoincrementales | `INTEGER PRIMARY KEY AUTOINCREMENT` | `SERIAL`; el id nuevo se obtiene con `RETURNING id` en los dos |
| Reales | `REAL` | `DOUBLE PRECISION` (el esquema se traduce al crearlo) |
| Introspección de columnas | `PRAGMA table_info` | `information_schema.columns` |
| `LIKE` | insensible a mayúsculas | sensible: la búsqueda del calendario usa `LOWER(...) LIKE LOWER(?)` |
| Identidad de la base para la caché | archivo | host, puerto, base y esquema |

**Esquema y migraciones.** `init_db` crea lo que falta (`CREATE TABLE IF NOT EXISTS`) y aplica las migraciones pendientes de la lista `MIGRATIONS` (versión, descripción, `ALTER TABLE ... ADD COLUMN`), anotándolas en `schema_migrations`. `python -m macro.db status` muestra la versión. La web verifica el esquema una vez por proceso y no en cada pedido.

**Carga de observaciones.** El upsert pasó a `executemany` por serie: una ida y vuelta por lote y no por fila, que en Postgres remoto importa. Sigue siendo idempotente y sigue contando revisiones.

**Migración de datos.** `python -m macro.migrate` copia las tablas en orden de claves foráneas, dentro de una transacción, y compara conteos. Con los datos reales (93.100 observaciones, 2.839 eventos de calendario) tarda poco más de un segundo contra un Postgres local.

**Tests en los dos motores.** `tests/conftest.py` decide el motor: con `TEST_DATABASE_URL`, cada test crea un esquema propio (`?schema=t_...`) y lo borra al terminar, así que la suite puede correr en paralelo con otras sobre la misma base. Además aísla el entorno (`GITHUB_STEP_SUMMARY`, claves de avisos, `DATABASE_URL`) para que un test pase igual en CI, en una notebook o con un Postgres real configurado.

**CI.** `ci.yml` tiene dos jobs: tests con SQLite y tests con un service container `postgres:16`, más una prueba de la migración de la base commiteada. `update-data.yml` usa el secret opcional `DATABASE_URL` (ver README).

**Lo que falta para producción:** un pool de conexiones, TLS obligatorio en la URL (`?sslmode=require`) y copias de seguridad, que dependen del proveedor.

## 17. Panel regional

**Datos.** Todo sale de series de la misma tabla `observations`. Se sumaron cinco países (Uruguay, Paraguay, Bolivia, Perú y Colombia) a los indicadores del FMI y del Banco Mundial, y una fuente nueva, el **BIS** (`macro/connectors/bis.py`), que publica en CSV por SDMX sin clave:

| Conjunto BIS | Clave en el catálogo | Qué trae |
|---|---|---|
| `WS_CBPOL` | `WS_CBPOL/M.{area}` | tasa de política monetaria, fin de mes |
| `WS_LONG_CPI` | `WS_LONG_CPI/M.{area}.771` | inflación interanual (unidad 771) |
| `WS_XRU` | `WS_XRU/M.{area}..A` | tipo de cambio por USD, promedio del período |

El conector pide todos los países de una misma clave en un solo request (`M.AR+BR+CL`) y reparte las filas por país. Los países que el BIS no publica no tienen serie en el catálogo (cada indicador del bloque `multi_country` puede traer su lista `countries`), así que la ingesta no genera errores permanentes por datos que no existen. La variación interanual del tipo de cambio es una serie derivada (`yoy_pct`) calculada sobre la del BIS.

**Presentación.** El bloque `regional` de `config/series.yaml` declara los indicadores del panel, su orden, las notas y qué serie aporta cada país (por defecto `<iso3>-<indicador>`). `macro/regional.py` arma la matriz indicador x país con una sola consulta, y la usan por igual la página `/paises` y `/api/regional`. Reglas:

- Cada celda trae valor, fecha, frecuencia, fuente, si es estimación (FMI, año en curso) y si está rezagada (más de 30 días en las diarias, 90 en las mensuales y un año en las anuales detrás del país con el dato más nuevo).
- El ranking es de mayor a menor y solo con datos vigentes. Los rezagados se muestran aparte y no se restan contra los demás.
- Una celda vacía distingue "la fuente no publica este país" (no hay serie en el catálogo) de "todavía sin datos".
- Una serie calculada se rotula con la fuente de la que sale ("Calculado sobre BIS").

**Qué no se hizo.** Spread soberano de los demás países: la única fuente gratuita sin clave que encontramos (EMBIG del BCRP, Perú) está detrás de una protección anti-bots y no responde a pedidos automáticos. No se buscó una forma de saltearla. Tasas de política de Uruguay, Paraguay y Bolivia: el BIS no las publica.
