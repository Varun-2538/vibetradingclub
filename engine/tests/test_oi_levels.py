"""Open interest attributed to the prices perp traded at (design 2026-12-15 §3), an estimate."""
import pytest

from analysis.oi_levels import oi_profile
from flow.universe import ASSETS
from flow.window import FlowWindow

BTC = ASSETS["BTC"]
M = 60_000
FIVE = 300_000
T0 = 1_797_000_000_000 - 1_797_000_000_000 % FIVE


def candles(n):
    return [{"time": T0 + i * FIVE, "open": 60_000.0, "high": 60_100.0, "low": 59_900.0,
             "close": 60_000.0, "volume": 1.0} for i in range(n)]


def window(n, oi, perp):
    """perp: (minute_ms, vwap, usd)."""
    return FlowWindow(asset=BTC, step_ms=FIVE, from_ms=T0, to_ms=T0 + n * FIVE,
                      vwaps=[("perp", t, v) for t, v, _ in perp], perp_usd={t: u for t, _, u in perp},
                      oi=list(oi), coverage={T0 + i * FIVE: 1.0 for i in range(n)})


def test_an_oi_rise_lands_on_the_minutes_that_traded():
    w = window(2, oi=[(T0, 100.0), (T0 + FIVE, 110.0)],
               perp=[(T0 + M, 60_000.0, 3e6), (T0 + 2 * M, 60_100.0, 1e6)])
    p = oi_profile(candles(2), w, 0)
    assert p.open_usd(0, 59_990, 60_010) == pytest.approx(7.5 * 60_000, rel=1e-3)
    assert p.open_usd(0, 60_090, 60_110) == pytest.approx(2.5 * 60_100, rel=1e-3)
    assert p.opened_usd(0, 1, 59_000, 61_000) == pytest.approx(7.5 * 60_000 + 2.5 * 60_100, rel=1e-3)


def test_an_oi_fall_closes_pro_rata():
    w = window(3, oi=[(T0, 100.0), (T0 + FIVE, 110.0), (T0 + 2 * FIVE, 105.0)],
               perp=[(T0 + M, 60_000.0, 1e6), (T0 + FIVE + M, 60_000.0, 1e6)])
    p = oi_profile(candles(3), w, 0)
    before = p.open_usd(0, 59_990, 60_010)
    assert p.open_usd(1, 59_990, 60_010) == pytest.approx(before / 2)
    assert p.opened_usd(0, 2, 59_990, 60_010) == pytest.approx(before)  # gross opened is unchanged


def test_closing_more_than_was_modelled_clamps_at_zero():
    w = window(3, oi=[(T0, 100.0), (T0 + FIVE, 110.0), (T0 + 2 * FIVE, 70.0)],
               perp=[(T0 + M, 60_000.0, 1e6), (T0 + FIVE + M, 60_000.0, 1e6)])
    p = oi_profile(candles(3), w, 0)
    assert p.open_usd(1, 0, 1e9) == 0.0
    assert p.total_open_usd() == 0.0


def test_an_oi_gap_is_spread_over_its_minutes():
    n = 24
    samples = [(T0 + k * FIVE, 100.0) for k in range(n) if not 6 < k < 12]
    samples = [(t, 110.0 if t >= T0 + 12 * FIVE else c) for t, c in samples]
    perp = [(T0 + k * M, 60_000.0, 1e6) for k in range(n * 5)]
    p = oi_profile(candles(n), window(n, samples, perp), 0)
    # +10 coins between the samples at 30 and 60 minutes, spread over those 30 minutes once
    assert p.opened_usd(0, n - 1, 0, 1e9) == pytest.approx(10 * 60_002.5)
    assert p.opened_usd(0, 5, 0, 1e9) == 0.0
    assert p.opened_usd(6, 11, 0, 1e9) == pytest.approx(10 * 60_002.5)


def test_an_interval_without_perp_trades_is_unattributed():
    w = window(2, oi=[(T0, 100.0), (T0 + FIVE, 110.0)], perp=[])
    p = oi_profile(candles(2), w, 0)
    assert p.open_usd(1, 0, 1e9) == 0.0
    assert p.unattributed_coin == pytest.approx(10.0)


def test_too_few_oi_samples_gives_no_profile():
    w = window(200, oi=[(T0, 1.0), (T0 + FIVE, 2.0), (T0 + 2 * FIVE, 3.0)],
               perp=[(T0 + M, 60_000.0, 1e6)])
    assert oi_profile(candles(200), w, 0) is None


def test_coverage_is_the_modelled_share_of_todays_open_interest():
    w = window(2, oi=[(T0, 100.0), (T0 + FIVE, 110.0)], perp=[(T0 + M, 60_000.0, 1e6)])
    assert oi_profile(candles(2), w, 0).coverage() == pytest.approx(10 / 110)


def test_perp_prices_move_onto_the_spot_grid():
    w = window(2, oi=[(T0, 100.0), (T0 + FIVE, 110.0)], perp=[(T0 + M, 60_050.0, 1e6)])
    p = oi_profile(candles(2), w, 10)  # perp trades 10 buckets ($50) above spot
    assert p.open_usd(1, 59_990, 60_010) == pytest.approx(10 * 60_002.5)


def test_a_long_wide_window_stays_small_in_memory():
    import tracemalloc

    sol = ASSETS["SOL"]
    hour, n = 3_600_000, 1000
    cs = [{"time": T0 + i * hour, "open": 200.0, "high": 250.0, "low": 150.0, "close": 200.0, "volume": 1.0}
          for i in range(n)]
    perp = [(T0 + k * 5 * M, 150.0 + (k % 1000) * 0.1, 1e6) for k in range(n * 12)]
    oi = [(T0 + k * FIVE, 1_000.0 + k) for k in range(n * 12)]
    w = FlowWindow(asset=sol, step_ms=hour, from_ms=T0, to_ms=T0 + n * hour,
                   vwaps=[("perp", t, v) for t, v, _ in perp], perp_usd={t: u for t, _, u in perp},
                   oi=oi, coverage={c["time"]: 1.0 for c in cs})
    tracemalloc.start()
    p = oi_profile(cs, w, 0)
    assert p.open_usd(n - 1, 199, 201) > 0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak < 30_000_000  # a dense candles x buckets grid would be ~240 MB here


def test_a_minute_far_outside_the_candles_is_ignored():
    w = window(2, oi=[(T0, 100.0), (T0 + FIVE, 110.0)],
               perp=[(T0 + M, 60_000.0, 1e6), (T0 + 2 * M, 1.0, 1e6)])  # a broken VWAP
    p = oi_profile(candles(2), w, 0)
    assert p.open_usd(1, 0, 1_000) == 0.0
    assert p.open_usd(1, 59_990, 60_010) == pytest.approx(10 * 60_002.5)
