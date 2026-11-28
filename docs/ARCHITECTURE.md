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
    end

    subgraph Ingesta
        C[Conectores<br/>uno por fuente]
        N[Normalización<br/>fechas, unidades, nulos]
        U[Upsert idempotente]
        D[Derivación<br/>brecha, tasa real, infl. anualizada]
    end

    S[(SQLite<br/>Postgres-ready)]
    F[Pronóstico<br/>ETS / ARIMA + backtest]
    API[FastAPI<br/>JSON + HTML]
    W[Web<br/>Jinja + Chart.js]
    GH[GitHub Actions<br/>cron diario]

    A1 & A2 & A3 & A4 & A5 & A6 & A7 --> C --> N --> U --> S
    S --> D --> S
    S --> F --> S
    S --> API --> W
    GH -. dispara .-> C
    GH -. dispara .-> F
```

## 4. Componentes

### 4.1 Ingesta (ETL)
- **Catálogo** (`config/series.yaml`): define cada serie con id, fuente, clave en la fuente, país, indicador, unidad, frecuencia, escala y link. Para Banco Mundial y FMI se define el indicador una vez y se expande a los cinco países.
- **Conectores** (`macro/connectors/`): una clase por fuente que hereda de `Connector`. Cada una sabe pedir datos a su API y devolver una lista de `Observation(date, value)` por serie. Se registran en un diccionario, así que sumar una fuente nueva es escribir una clase y una línea de registro. Los conectores que permiten pedir varias series juntas (Banco Mundial, FMI) implementan `fetch_many` para hacer un request por indicador y no uno por país.
- **Cliente HTTP compartido**: timeout, reintentos con backoff exponencial ante errores de red, 429 y 5xx, y un límite de requests por segundo por fuente.
- **Normalización** (`macro/normalize.py`): fechas al inicio del período según la frecuencia, aplicación de escala (por ejemplo, 0,079 a 7,9 %), descarte de nulos y no numéricos, deduplicación por fecha.
- **Orquestador** (`macro/ingest.py`): recorre el catálogo agrupado por fuente, decide el rango a pedir, llama al conector, normaliza, hace el upsert y registra la corrida. Al final llama a `macro.derive` para recalcular las series derivadas.
- **Derivación** (`macro/derive.py`): lee observaciones ya guardadas y escribe series nuevas con el mismo upsert idempotente. Las fórmulas y los insumos se declaran en `config/series.yaml` bajo `derived:`. No hay conector para la fuente lógica `derived`. Si falta un insumo, esa fecha o esa serie se omite; no se interpola ni se rellena.

### 4.2 Almacenamiento
SQLite en `data/macro.db`. Todo el acceso pasa por `macro/db.py` con SQL estándar (`INSERT ... ON CONFLICT DO UPDATE`), que funciona igual en Postgres. Los cambios de esquema se aplican con una lista de migraciones mínimas (`ALTER TABLE ... ADD COLUMN`) al iniciar.

### 4.3 API
FastAPI con dos caras sobre la misma capa de consultas:
- `/api/...`: JSON para cualquier cliente. Documentación automática en `/docs`.
- Páginas HTML renderizadas en el servidor con Jinja2.

Las dos usan `macro/queries.py`, que calcula el último dato contra el anterior (en puntos porcentuales para tasas y en porcentaje para niveles) y hace la búsqueda sin distinguir tildes.

### 4.4 Frontend
HTML renderizado en el servidor, CSS propio y Chart.js servido localmente para los gráficos. No hay build de JavaScript.

### 4.5 Scheduler
Un workflow de GitHub Actions corre todos los días a las 10:00 UTC (7:00 en Argentina): instala dependencias, corre la ingesta incremental, recalcula los pronósticos, corre los tests y commitea la base si cambió. También se puede disparar a mano.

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
    sources ||--o{ series : publica
    series ||--o{ observations : tiene
    series ||--o{ forecasts : tiene
    series ||--o{ forecast_metrics : tiene
    ingestion_runs ||--o{ ingestion_errors : registra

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
6. `macro.derive` recalcula las series derivadas con lo ya guardado y hace el mismo upsert.
7. Se registra la corrida en `ingestion_runs` y los errores en `ingestion_errors`.
8. `python -m macro.forecast` recalcula pronósticos y métricas.
9. La API lee de la base; la caché se invalida sola porque la clave incluye el id de la última corrida.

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
| Hoy | 50 a 100 | SQLite, un proceso, cron diario en GitHub Actions, base commiteada en el repo. |
| 1 | ~1.000 | Postgres administrado. La base sale del repo. Ingesta en paralelo por fuente con un pool de workers. Catálogo en la base en vez de YAML. Búsqueda en SQL en vez de filtrar en memoria. |
| 2 | ~10.000 | Cola de tareas (Celery o RQ) con una tarea por serie y prioridad según frecuencia. Calendario de publicación por fuente para pedir solo cuando hay dato nuevo. Redis para caché. Índices por `(series_id, date)` y particionado por año. |
| 3 | ~50.000 | TimescaleDB o ClickHouse para observaciones, metadata en Postgres. Búsqueda con full text (Postgres `tsvector` u OpenSearch). API detrás de CDN. Monitoreo de frescura con alertas. Equipo de curaduría para el catálogo. |

Lo que no cambia en ninguna etapa: el contrato del conector, la clave natural de las observaciones y el upsert idempotente. Por eso se pueden reemplazar las piezas de a una.

## 11. Decisiones técnicas y trade-offs

| Decisión | Por qué | Lo que se resigna |
|---|---|---|
| Python | Ecosistema de datos (pandas, statsmodels) y conectores simples. | Menos rendimiento que Go para ingesta masiva. No importa a esta escala. |
| SQLite | Cero instalación, un archivo, se puede commitear. SQL estándar para migrar. | Un solo escritor a la vez. Alcanza con una ingesta diaria. |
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
2. Calendario de publicaciones (cuándo sale cada dato) y vista "próximos datos".
3. Tipo de cambio real y más series derivadas (ya está la brecha, la tasa real y la inflación anualizada).
4. Exportar a Excel y descargar varias series juntas.
5. Postgres y despliegue (Render o Fly.io) con la base fuera del repo.
6. Más fuentes: OCDE, BCB (Brasil), Banco Central de Chile, Banxico.
7. Alertas por mail cuando sale un dato.
