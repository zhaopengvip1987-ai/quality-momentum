"""Unit tests for the sizing/schedule logic (no network, no orders)."""

from datetime import datetime
from zoneinfo import ZoneInfo

from bind import bind_nonce
from bot import BASE_WEIGHTS, due_slot, exposure_scale, is_stale

ET = ZoneInfo("America/New_York")


def ctx(day=0.0, above=True, vol=0.12):
    return {"spy_last": 700.0, "above_sma20": above, "vol_ann": vol, "day_change": day}


def test_base_gross_is_about_a_third():
    assert abs(sum(BASE_WEIGHTS.values()) - 0.32) < 1e-9


def test_calm_uptrend_full_scale():
    assert exposure_scale(ctx()) == 1.0


def test_below_trend_cuts_exposure():
    assert exposure_scale(ctx(above=False)) == 0.4


def test_high_volatility_scales_down():
    assert exposure_scale(ctx(vol=0.28)) == 0.5


def test_intraday_tail_guard():
    assert exposure_scale(ctx(day=-0.013)) == 0.5
    assert exposure_scale(ctx(day=-0.03)) == 0.0


def test_first_day_ramp_slots():
    now = datetime(2026, 12, 23, 10, 5, tzinfo=ET)
    assert due_slot(now, []) == ("2026-12-23T10:00", 0.5)
    now = datetime(2026, 12, 23, 16, 0, tzinfo=ET)
    assert due_slot(now, ["2026-12-23T10:00", "2026-12-23T13:00"]) == ("2026-12-23T15:30", 1.0)


def test_no_slot_on_christmas_or_weekend():
    assert due_slot(datetime(2026, 12, 25, 11, 0, tzinfo=ET), []) is None
    assert due_slot(datetime(2026, 12, 26, 11, 0, tzinfo=ET), []) is None


def test_early_close_day_has_two_slots():
    now = datetime(2026, 12, 24, 12, 45, tzinfo=ET)
    assert due_slot(now, ["2026-12-24T10:00"]) == ("2026-12-24T12:30", 1.0)


def test_stale_quote_guard():
    assert is_stale(None, 1_000_000) is True
    assert is_stale(1_000_000 - 600, 1_000_000) is False
    assert is_stale(1_000_000 - 3600, 1_000_000) is True


def test_bind_nonce_shape():
    nonce = bind_nonce("predicted-stocks-week-01", "acct", "agt_x")
    assert nonce.startswith("mf1:") and len(nonce) == 44
    assert nonce == bind_nonce("predicted-stocks-week-01", "acct", "agt_x")
