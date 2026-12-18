"""The buy-and-hold curve a strategy's equity is drawn against."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backtest.metrics import EQUITY_POINTS, buy_hold_curve, downsample, trade_period
from backtest.signals import TapeSignal
from models.backtest_schemas import ExitPlan
from walks import H, T0, random_walk


def sig(i, direction="bullish"):
    return TapeSignal(i, T0 + i * H, f"s{i}", direction, False)


PLAN = ExitPlan(stop_pct=2, target_pct=4, max_bars=50, fee_pct=0, slippage_pct=0)


def test_the_benchmark_shares_every_timestamp_with_the_strategy():
    # Long enough to be thinned, and an offset start so the first close is not candle 0.
    candles = random_walk(3_000, seed=7)
    m = trade_period(candles, [sig(i) for i in range(120, 2_900, 60)], 100, 2_900, PLAN, "skip", H)
    equity, hold = m["equity"], m["buy_hold_equity"]
    assert len(equity) <= EQUITY_POINTS + 1
    assert [t for t, _ in hold] == [t for t, _ in equity]
    assert hold[0] == [candles[100]["time"], 1.0]
    last = candles[2_899]["close"] / candles[100]["close"]
    assert hold[-1][1] == pytest.approx(last, abs=1e-5)
    # The curve's last point and the headline number tell the same story.
    assert (hold[-1][1] - 1) * 100 == pytest.approx(m["buy_hold_pct"], abs=1e-3)


def test_a_short_period_is_not_thinned():
    candles = random_walk(40, seed=3)
    m = trade_period(candles, [], 0, 40, PLAN, "skip", H)
    assert len(m["buy_hold_equity"]) == len(m["equity"]) == 40
    for k, (t, v) in enumerate(m["buy_hold_equity"]):
        assert t == candles[k]["time"]
        assert v == pytest.approx(candles[k]["close"] / candles[0]["close"], abs=1e-5)


def test_the_refactored_downsample_picks_as_before():
    """The strategy curve's picks are pinned: first, every step-th, and the last."""
    candles = random_walk(1_203, seed=2)
    equity = [1 + k / 10_000 for k in range(1_203)]
    out = downsample(candles, 0, equity)
    step = 3  # ceil(1203 / 500)
    expected = list(range(0, 1_203, step))
    if expected[-1] != 1_202:
        expected.append(1_202)
    assert [t for t, _ in out] == [candles[k]["time"] for k in expected]
    assert out[-1][1] == pytest.approx(equity[-1], abs=1e-5)


def test_an_empty_period_draws_no_benchmark():
    candles = random_walk(5)
    assert downsample(candles, 0, []) == []
    assert buy_hold_curve(candles, 0, 0) == []
