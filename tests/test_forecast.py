import numpy as np
import pandas as pd

from macro import db, forecast
from macro.normalize import Observation


def monthly(values, start="2015-01-01"):
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="MS"), dtype=float)


def test_backtest_naive_on_linear_trend_has_constant_error():
    y = monthly(np.arange(60, dtype=float))  # sube 1 por mes
    r = forecast.backtest(y, forecast._naive, origins=12, h=1)
    assert r["n_origins"] == 12
    assert r["mae"] == 1.0  # el ingenuo siempre llega 1 unidad tarde


def test_backtest_never_sees_the_future():
    y = monthly(np.arange(40, dtype=float))
    seen_lengths = []

    def spy(train, h):
        seen_lengths.append(len(train))
        return np.repeat(float(train.iloc[-1]), h)

    forecast.backtest(y, spy, origins=5, h=1)
    assert seen_lengths == [35, 36, 37, 38, 39]


def test_ets_beats_naive_on_trend():
    rng = np.random.default_rng(0)
    y = monthly(np.arange(80) * 2.0 + rng.normal(0, 0.5, 80))
    res, metrics = forecast.forecast_series(y)
    best = next(m for m in metrics if m["selected"])
    assert best["mae"] < best["naive_mae"]
    assert len(res.yhat) == forecast.HORIZON
    assert all(lo <= m <= hi for lo, m, hi in zip(res.lo80, res.yhat, res.hi80))
    assert res.dates[0] == "2021-09-01"


def test_empirical_interval_widens_with_horizon():
    lo, hi = forecast.empirical_interval(np.zeros(4), [1.0] * 10)
    widths = hi - lo
    assert np.all(np.diff(widths) > 0) and widths[0] == 2.0


def test_to_monthly_from_daily_takes_month_end():
    df = pd.DataFrame({"date": ["2020-01-02", "2020-01-31", "2020-02-10"], "value": [1.0, 2.0, 3.0]})
    s = forecast.to_monthly(df, "D")
    assert s.loc["2020-01-01"] == 2.0 and s.loc["2020-02-01"] == 3.0


def test_run_writes_forecasts(conn, catalog):
    db.sync_catalog(conn, catalog)
    rng = np.random.default_rng(1)
    vals = 2 + np.sin(np.arange(72) / 6) + rng.normal(0, 0.1, 72)
    dates = pd.date_range("2020-01-01", periods=72, freq="MS")
    db.upsert_observations(conn, "arg-inflacion-mensual",
                           [Observation(d.date().isoformat(), float(v)) for d, v in zip(dates, vals)])
    assert forecast.run(conn) == 1
    assert conn.execute("SELECT COUNT(*) FROM forecasts WHERE series_id='arg-inflacion-mensual'").fetchone()[0] == 6
    sel = conn.execute("SELECT COUNT(*) FROM forecast_metrics WHERE selected=1").fetchone()[0]
    assert sel == 1
