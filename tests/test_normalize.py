from datetime import date

import pytest

from macro.normalize import normalize, parse_date, period_start, to_float


@pytest.mark.parametrize("d,freq,expected", [
    (date(2026, 5, 17), "D", date(2026, 5, 17)),
    (date(2026, 5, 17), "M", date(2026, 5, 1)),
    (date(2026, 5, 17), "Q", date(2026, 4, 1)),
    (date(2026, 12, 31), "Q", date(2026, 10, 1)),
    (date(2026, 5, 17), "A", date(2026, 1, 1)),
])
def test_period_start(d, freq, expected):
    assert period_start(d, freq) == expected


def test_parse_date_formats():
    assert parse_date("2024") == date(2024, 1, 1)
    assert parse_date("2024-03") == date(2024, 3, 1)
    assert parse_date("2024-03-15T00:00:00") == date(2024, 3, 15)


@pytest.mark.parametrize("raw,expected", [
    ("4.33", 4.33), (".", None), ("", None), (None, None), ("NA", None),
    (float("nan"), None), ("1,5", 1.5), (7, 7.0), ("abc", None),
])
def test_to_float(raw, expected):
    assert to_float(raw) == expected


def test_normalize_drops_nulls_scales_and_sorts():
    raw = [("2026-04-01", 0.079), ("2026-01-01", 0.078), ("2025-10-01", None)]
    obs = normalize(raw, "Q", scale=100)
    assert [(o.date, o.value) for o in obs] == [("2026-01-01", 7.8), ("2026-04-01", 7.9)]


def test_normalize_annual_year_strings():
    obs = normalize([("2024", "219.88"), ("2025", None)], "A")
    assert [(o.date, o.value) for o in obs] == [("2024-01-01", 219.88)]


def test_normalize_dedupes_same_period_keeps_last():
    obs = normalize([("2026-03-05", 1.0), ("2026-03-28", 2.0)], "M")
    assert len(obs) == 1 and obs[0].value == 2.0


def test_normalize_skips_bad_dates():
    assert normalize([("not-a-date", 1.0), ("2026-01-01", 2.0)], "M")[0].value == 2.0
