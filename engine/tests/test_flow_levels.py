"""Order-flow levels as boxes over their own candles (spec §5a and Addendum 2026-12-15)."""
import pytest

from analysis.flow_levels import FlowParams, detect_flow_levels
from flow.universe import ASSETS
from flow.window import FlowWindow

BTC = ASSETS["BTC"]
STEP = 3_600_000
HALF = 200.0  # candles are 400 wide, so ATR is 400 and bandwidth 100


def candle(i, close, half=HALF):
    return {"time": i * STEP, "open": close, "high": close + half, "low": close - half,
            "close": close, "volume": 1.0}


def flat(n, price=100_000.0):
    return [candle(i, price) for i in range(n)]


def window(candles, footprint, *, vwaps=(), large=(), coverage=1.0):
    """footprint: candle index -> market -> bucket -> (buy, sell) in BTC."""
    return FlowWindow(
        asset=BTC, step_ms=STEP, from_ms=candles[0]["time"], to_ms=candles[-1]["time"] + STEP,
        footprint={candles[i]["time"]: v for i, v in footprint.items()},
        vwaps=list(vwaps), large=list(large),
        coverage={c["time"]: coverage for c in candles},
    )


def nodes(result):
    return [l for l in result["levels"] if l["kind"] in ("poc", "node")]


def centre(level):
    return (level["low"] + level["high"]) / 2


def test_the_busiest_price_is_the_poc_box():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (3.0, 3.0), 20_100: (1.0, 1.0)}} for i in range(30)}
    result = detect_flow_levels(candles, window(candles, fp))
    found = nodes(result)
    assert found[0]["kind"] == "poc"
    assert abs(centre(found[0]) - 100_002.5) <= 5
    assert found[1]["kind"] == "node"
    assert abs(centre(found[1]) - 100_502.5) <= 5
    assert found[0]["high"] - found[0]["low"] == pytest.approx(100.0)
    assert result["coverage"] == 1.0


def test_nodes_closer_than_a_bandwidth_merge():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (2.0, 2.0), 20_010: (2.0, 2.0)}} for i in range(30)}
    found = nodes(detect_flow_levels(candles, window(candles, fp)))
    assert len(found) == 1


def test_a_node_box_starts_where_its_volume_starts():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (5.0, 5.0)}} for i in range(10, 30)}
    found = nodes(detect_flow_levels(candles, window(candles, fp)))
    assert found[0]["from"] == candles[10]["time"]


def test_a_node_box_ends_at_its_break():
    closes = [100_000.0] * 5 + [100_200.0] * 10 + [99_600.0] * 10
    candles = [candle(i, c) for i, c in enumerate(closes)]
    fp = {i: {"spot": {20_000: (5.0, 5.0)}} for i in range(15)}
    poc = nodes(detect_flow_levels(candles, window(candles, fp)))[0]
    assert poc["broke"] == "down"
    assert poc["to"] == candles[15]["time"]
    assert poc["from"] == candles[0]["time"]


def test_perp_is_shifted_by_the_median_basis():
    candles = flat(30)
    fp = {i: {"perp": {20_010: (4.0, 4.0)}, "spot": {20_200: (1.0, 1.0)}} for i in range(30)}
    vwaps = [("spot", m * 60_000, 100_000.0) for m in range(30)]
    vwaps += [("perp", m * 60_000, 100_050.0) for m in range(30)]
    poc = nodes(detect_flow_levels(candles, window(candles, fp, vwaps=vwaps)))[0]
    assert abs(centre(poc) - 100_002.5) <= 5


def test_basis_is_zero_without_overlapping_minutes():
    candles = flat(30)
    fp = {i: {"perp": {20_010: (4.0, 4.0)}} for i in range(30)}
    vwaps = [("spot", m * 60_000, 100_000.0) for m in range(0, 30, 2)]
    vwaps += [("perp", m * 60_000, 100_050.0) for m in range(1, 30, 2)]
    poc = nodes(detect_flow_levels(candles, window(candles, fp, vwaps=vwaps)))[0]
    assert abs(centre(poc) - 100_052.5) <= 5


def test_selling_absorbed_is_a_support_box_from_low_to_body():
    candles = flat(30)
    candles[12] = {"time": 12 * STEP, "open": 100_000.0, "high": 100_100.0, "low": 99_700.0,
                   "close": 99_990.0, "volume": 1.0}
    fp = {i: {"spot": {20_000: (1.0, 1.0)}} for i in range(30)}
    fp[12] = {"spot": {19_960: (1.0, 40.0), 20_000: (1.0, 1.0)}}
    result = detect_flow_levels(candles, window(candles, fp))
    absorbed = [l for l in result["levels"] if l["kind"] == "absorption"]
    assert len(absorbed) == 1
    box = absorbed[0]
    assert box["held"] == "selling"
    assert (box["low"], box["high"]) == (99_700.0, 99_990.0)
    assert box["from"] == candles[12]["time"]
    assert box["side"] == "support"
    assert box["sell_usd"] > box["buy_usd"]


def test_buy_and_sell_dollars_are_counted_inside_the_box_only():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (1.0, 3.0), 20_200: (1.0, 1.0)}} for i in range(30)}
    # (market, candle, bucket, count): two prints in the POC's band, one in the far node's.
    large = [("spot", 5 * STEP, 20_000, 2), ("spot", 6 * STEP, 20_200, 1)]
    poc = nodes(detect_flow_levels(candles, window(candles, fp, large=large)))[0]
    assert abs(centre(poc) - 100_002.5) <= 5
    assert poc["buy_usd"] == pytest.approx(30 * 1.0 * 100_002.5)
    assert poc["sell_usd"] == pytest.approx(30 * 3.0 * 100_002.5)
    assert poc["usd"] == pytest.approx(poc["buy_usd"] + poc["sell_usd"])
    assert poc["large_prints"] == 2


def test_under_half_coverage_gives_no_levels():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (3.0, 3.0)}} for i in range(30)}
    result = detect_flow_levels(candles, window(candles, fp, coverage=0.4))
    assert result["levels"] == []
    assert result["coverage"] == pytest.approx(0.4)


def test_a_tiny_flat_window_does_not_break():
    one = [{"time": 0, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 0.0}]
    result = detect_flow_levels(one, window(one, {0: {"spot": {20: (1.0, 1.0)}}}))
    assert isinstance(result["levels"], list)
    assert detect_flow_levels(one, window(one, {}))["levels"] == []
    assert detect_flow_levels([], window(one, {}))["levels"] == []


def test_a_box_that_never_breaks_runs_to_the_last_candle_of_a_long_window():
    # Price leaves the box and comes back every 11 bars: it is visited, so it never expires.
    candles = [candle(i, 100_000.0 if i % 11 == 0 else 101_000.0) for i in range(150)]
    fp = {i: {"spot": {20_000: (3.0, 3.0)}} for i in range(150)}
    poc = nodes(detect_flow_levels(candles, window(candles, fp)))[0]
    assert poc["broke"] is None
    assert poc["to"] == candles[-1]["time"]


def test_default_params_match_todays_constants():
    p = FlowParams()
    assert (p.bandwidth_atr, p.node_start_share, p.absorb_sigma, p.absorb_max_move_atr,
            p.max_nodes, p.max_absorption, p.oi_min_share, p.expiry_bars) == (0.25, 0.20, 2.0, 0.3, 5, 3, 0.0, 50)


def test_max_nodes_param_limits_the_nodes():
    candles = flat(40)
    # six prices $500 apart, each busier than the next
    fp = {i: {"spot": {19_900 + 100 * k: (6.0 - k, 6.0 - k) for k in range(6)}} for i in range(40)}
    w = window(candles, fp)
    assert len(nodes(detect_flow_levels(candles, w))) == 5
    assert len(nodes(detect_flow_levels(candles, w, FlowParams(max_nodes=2)))) == 2


def test_an_untouched_box_ends_after_expiry_bars():
    # Trades at 100,000 on bars 10..15, then price leaves for good.
    candles = [candle(i, 100_000.0 if i < 16 else 101_000.0) for i in range(300)]
    fp = {i: {"spot": {20_000: (5.0, 5.0)}} for i in range(10, 16)}
    poc = nodes(detect_flow_levels(candles, window(candles, fp), FlowParams(expiry_bars=50)))[0]
    assert poc["from"] == candles[10]["time"]
    assert poc["to"] == candles[60]["time"]


def with_oi(w, candles, perp_prices, rise=1.0):
    """Binance OI every 5 minutes, rising by `rise` each time; perp trades a minute at each price."""
    five, minute = 300_000, 60_000
    start, end = candles[0]["time"], candles[-1]["time"] + STEP
    w.oi = [(t, 1_000.0 + rise * k) for k, t in enumerate(range(start - five, end, five))]
    w.vwaps = [("perp", t, perp_prices[(t // minute) % len(perp_prices)]) for t in range(start, end, minute)]
    w.perp_usd = {t: 1e6 for _, t, _ in w.vwaps}
    return w


def test_boxes_carry_oi_when_the_window_has_it():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (5.0, 5.0)}} for i in range(30)}
    result = detect_flow_levels(candles, with_oi(window(candles, fp), candles, [100_000.0]))
    poc = nodes(result)[0]
    assert poc["oi_open_usd"] > 0
    assert poc["oi_opened_usd"] >= poc["oi_open_usd"]
    assert 0 < result["oi_coverage"] <= 1


def test_oi_min_share_drops_boxes_with_little_open_interest():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (5.0, 5.0), 20_200: (4.0, 4.0)}} for i in range(30)}
    w = with_oi(window(candles, fp), candles, [100_000.0])  # contracts open only at the POC's price
    assert len(nodes(detect_flow_levels(candles, w))) == 2
    kept = nodes(detect_flow_levels(candles, w, FlowParams(oi_min_share=0.1)))
    assert [k["kind"] for k in kept] == ["poc"]


def test_without_oi_boxes_have_no_oi_fields_and_the_share_is_ignored():
    candles = flat(30)
    fp = {i: {"spot": {20_000: (5.0, 5.0), 20_200: (4.0, 4.0)}} for i in range(30)}
    result = detect_flow_levels(candles, window(candles, fp), FlowParams(oi_min_share=0.5))
    assert len(nodes(result)) == 2
    assert "oi_coverage" not in result
    assert all("oi_open_usd" not in l for l in result["levels"])


def test_without_levels_open_interest_is_not_modelled():
    candles = flat(30)
    result = detect_flow_levels(candles, with_oi(window(candles, {}), candles, [100_000.0]))
    assert result["levels"] == [] and "oi_coverage" not in result
