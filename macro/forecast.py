"""Pronóstico de series mensuales con ETS y ARIMA, elegidos por backtest.

Esto es un modelo estadístico, no un dato oficial. El objetivo es metodológico:
mostrar cómo se evalúa un pronóstico honestamente contra un modelo ingenuo.

Uso:
    python -m macro.forecast
"""

from __future__ import annotations

import logging
import sys
import warnings
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from . import db

log = logging.getLogger("macro.forecast")

HORIZON = 6          # meses a pronosticar
BACKTEST_ORIGINS = 24  # cantidad de orígenes en el backtest (2 años)
BACKTEST_H = 1       # el backtest mide el error a 1 paso
MIN_HISTORY = 48     # meses mínimos para entrenar
TRAIN_WINDOW = 120   # se usan los últimos 10 años para entrenar


@dataclass
class ForecastResult:
    model: str
    dates: list[str]
    yhat: list[float]
    lo80: list[float]
    hi80: list[float]


# ---------- modelos ----------

# Cada modelo devuelve solo la media pronosticada. Los intervalos se construyen igual para
# todos, con los errores fuera de muestra del backtest (ver empirical_interval).

def _ets(y: pd.Series, h: int) -> np.ndarray:
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    fit = ExponentialSmoothing(y, trend="add", damped_trend=True, initialization_method="estimated").fit()
    return np.asarray(fit.forecast(h))


def _arima(y: pd.Series, h: int) -> np.ndarray:
    from statsmodels.tsa.arima.model import ARIMA

    return np.asarray(ARIMA(y, order=(1, 1, 1)).fit().forecast(h))


def _naive(y: pd.Series, h: int) -> np.ndarray:
    return np.repeat(float(y.iloc[-1]), h)


def empirical_interval(mean: np.ndarray, abs_errors: list[float], q: float = 0.8):
    """Intervalo empírico: cuantil q de los errores absolutos a 1 paso del backtest,
    ensanchado con la raíz del horizonte. No asume normalidad ni usa residuos dentro
    de muestra, que en series con quiebres (Argentina 2023-24) inflan o achican el rango."""
    width = float(np.quantile(abs_errors, q)) * np.sqrt(np.arange(1, len(mean) + 1))
    return mean - width, mean + width


MODELS: dict[str, Callable] = {"ETS": _ets, "ARIMA(1,1,1)": _arima}


# ---------- backtest ----------

def backtest(y: pd.Series, model: Callable, origins: int = BACKTEST_ORIGINS, h: int = BACKTEST_H) -> dict:
    """Backtest de origen móvil: para cada uno de los últimos `origins` puntos, entrena con
    todo lo anterior y pronostica `h` pasos. Nunca usa datos del futuro."""
    errors, pct = [], []
    n = len(y)
    for i in range(n - origins - h + 1, n - h + 1):
        train, actual = y.iloc[:i], float(y.iloc[i + h - 1])
        pred = float(model(train, h)[h - 1])
        errors.append(abs(actual - pred))
        if abs(actual) > 1e-9:
            pct.append(abs(actual - pred) / abs(actual))
    return {
        "errors": errors,
        "mae": float(np.mean(errors)),
        "mape": float(np.mean(pct) * 100) if pct else None,
        "n_origins": len(errors),
    }


def to_monthly(df: pd.DataFrame, frequency: str) -> pd.Series:
    """Serie mensual: las diarias se llevan a fin de mes (último dato del mes)."""
    s = pd.Series(df["value"].values, index=pd.to_datetime(df["date"]))
    if frequency == "D":
        s = s.resample("MS").last().dropna()
        # El mes en curso está incompleto: no se usa para entrenar.
        if len(s) and s.index[-1].to_period("M") == pd.Timestamp.today().to_period("M"):
            s = s.iloc[:-1]
    s = s.asfreq("MS")
    return s.astype(float)


def forecast_series(y: pd.Series) -> tuple[ForecastResult, list[dict]]:
    """Elige el modelo con menor MAE en backtest y pronostica HORIZON meses."""
    y = y.dropna().iloc[-TRAIN_WINDOW:]
    naive = backtest(y, _naive)
    metrics = []
    for name, fn in MODELS.items():
        try:
            m = backtest(y, fn)
        except Exception as exc:  # noqa: BLE001
            log.warning("%s falló en backtest: %s", name, exc)
            continue
        metrics.append({"model": name, **m, "naive_mae": naive["mae"]})
    if not metrics:
        raise RuntimeError("ningún modelo pudo ajustarse")
    best = min(metrics, key=lambda m: m["mae"])
    for m in metrics:
        m["selected"] = m is best
    mean = MODELS[best["model"]](y, HORIZON)
    lo, hi = empirical_interval(mean, best["errors"])
    dates = pd.date_range(y.index[-1] + pd.offsets.MonthBegin(1), periods=HORIZON, freq="MS")
    res = ForecastResult(
        model=best["model"],
        dates=[d.date().isoformat() for d in dates],
        yhat=[float(v) for v in mean],
        lo80=[float(v) for v in lo],
        hi80=[float(v) for v in hi],
    )
    return res, metrics


def run(conn=None) -> int:
    conn = conn or db.connect()
    db.init_db(conn)
    warnings.filterwarnings("ignore")
    targets = conn.execute("SELECT id, frequency FROM series WHERE forecast = 1 AND active = 1").fetchall()
    done = 0
    for t in targets:
        rows = conn.execute("SELECT date, value FROM observations WHERE series_id = ? ORDER BY date",
                            (t["id"],)).fetchall()
        df = pd.DataFrame([(r["date"], r["value"]) for r in rows], columns=["date", "value"])
        y = to_monthly(df, t["frequency"]) if len(df) else pd.Series(dtype=float)
        if y.dropna().shape[0] < MIN_HISTORY:
            log.warning("%s: historia insuficiente (%d meses)", t["id"], y.dropna().shape[0])
            continue
        try:
            res, metrics = forecast_series(y)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: %s", t["id"], exc)
            continue
        now = db.utcnow()
        with db.transaction(conn):
            conn.execute("DELETE FROM forecasts WHERE series_id = ?", (t["id"],))
            conn.execute("DELETE FROM forecast_metrics WHERE series_id = ?", (t["id"],))
            conn.executemany(
                "INSERT INTO forecasts(series_id, date, model, yhat, lo80, hi80, created_at) VALUES (?,?,?,?,?,?,?)",
                [(t["id"], d, res.model, v, lo, hi, now)
                 for d, v, lo, hi in zip(res.dates, res.yhat, res.lo80, res.hi80)],
            )
            conn.executemany(
                """INSERT INTO forecast_metrics(series_id, model, horizon, n_origins, mae, mape,
                       naive_mae, selected, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                [(t["id"], m["model"], BACKTEST_H, m["n_origins"], m["mae"], m["mape"],
                  m["naive_mae"], int(m["selected"]), now) for m in metrics],
            )
        best = next(m for m in metrics if m["selected"])
        log.info("%-24s %-13s MAE %.3f vs ingenuo %.3f", t["id"], res.model, best["mae"], best["naive_mae"])
        done += 1
    return done


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    n = run()
    print(f"Pronósticos generados: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
