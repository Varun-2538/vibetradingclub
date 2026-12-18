"""The flow window: footprint per candle, VWAPs, large trades and coverage, read once."""
from flow.universe import ASSETS
from flow.window import FlowWindow, load_flow_window

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
BTC = ASSETS["BTC"]


class FakeRepo:
    """Records the ranges it was asked for and returns canned rows."""

    def __init__(self, footprint=(), vwaps=(), large=(), coverage=None, oi=()):
        self.calls = []
        self._oi = list(oi)
        self._footprint = list(footprint)
        self._vwaps = list(vwaps)
        self._large = list(large)
        self._coverage = dict(coverage or {})

    async def window_footprint(self, asset, from_ms, to_ms, step_ms):
        self.calls.append(("footprint", asset, from_ms, to_ms, step_ms))
        return self._footprint

    async def window_vwaps(self, asset, from_ms, to_ms):
        self.calls.append(("vwaps", asset, from_ms, to_ms))
        return self._vwaps

    async def window_oi(self, asset, from_ms, to_ms):
        self.calls.append(("oi", asset, from_ms, to_ms))
        return self._oi

    async def window_large_trades(self, asset, from_ms, to_ms, step_ms, bucket):
        self.calls.append(("large", asset, from_ms, to_ms, step_ms, bucket))
        return self._large

    async def window_coverage_by_candle(self, asset, from_ms, to_ms, step_ms):
        self.calls.append(("coverage", asset, from_ms, to_ms, step_ms))
        return self._coverage


async def test_window_is_clipped_to_retention():
    now = 100 * DAY_MS
    repo = FakeRepo()
    window = await load_flow_window(repo, BTC, 50 * DAY_MS, now, HOUR_MS, now_ms=now, retention_days=30)
    assert window.from_ms == 70 * DAY_MS
    assert window.to_ms == now
    assert {c[2] for c in repo.calls} == {70 * DAY_MS}
    assert all(c[1] == "BTC" for c in repo.calls)


async def test_a_window_older_than_retention_queries_nothing():
    now = 100 * DAY_MS
    repo = FakeRepo()
    window = await load_flow_window(repo, BTC, 10 * DAY_MS, 20 * DAY_MS, HOUR_MS, now_ms=now, retention_days=30)
    assert repo.calls == []
    assert window.footprint == {} and window.coverage == {}
    assert window.coverage_between(10 * DAY_MS, 20 * DAY_MS) == 0.0


async def test_rows_are_grouped_by_candle_market_and_bucket():
    now = 100 * DAY_MS
    t0 = 99 * DAY_MS
    repo = FakeRepo(
        footprint=[
            ("spot", t0, 20_000, 1.0, 2.0),
            ("spot", t0, 20_001, 3.0, 0.0),
            ("perp", t0, 20_000, 5.0, 6.0),
            ("spot", t0 + HOUR_MS, 20_002, 0.5, 0.5),
        ],
        vwaps=[("spot", t0, 100_000.0, 5e6)],
        large=[("perp", t0, 20_000, 3)],
        coverage={t0: 1.0},
    )
    window = await load_flow_window(repo, BTC, t0, now, HOUR_MS, now_ms=now, retention_days=30)
    assert window.footprint[t0]["spot"] == {20_000: (1.0, 2.0), 20_001: (3.0, 0.0)}
    assert window.footprint[t0]["perp"] == {20_000: (5.0, 6.0)}
    assert window.footprint[t0 + HOUR_MS]["spot"] == {20_002: (0.5, 0.5)}
    assert window.vwaps == [("spot", t0, 100_000.0)]
    # Large trades arrive counted per candle and bucket, not one row per trade.
    assert window.large == [("perp", t0, 20_000, 3)]
    assert ("large", "BTC", t0, now, HOUR_MS, BTC.bucket) in repo.calls
    assert window.asset is BTC and window.step_ms == HOUR_MS


def test_slice_keeps_only_candles_in_range():
    t0 = 0
    window = FlowWindow(
        asset=BTC, step_ms=HOUR_MS, from_ms=t0, to_ms=3 * HOUR_MS,
        footprint={t0 + i * HOUR_MS: {"spot": {i: (1.0, 1.0)}} for i in range(3)},
        vwaps=[("spot", i * HOUR_MS, 1.0) for i in range(3)],
        large=[("spot", i * HOUR_MS, 7, 1) for i in range(3)],
        coverage={i * HOUR_MS: 1.0 for i in range(3)},
    )
    part = window.slice(HOUR_MS, 2 * HOUR_MS)
    assert list(part.footprint) == [HOUR_MS]
    assert list(part.coverage) == [HOUR_MS]
    assert part.vwaps == [("spot", HOUR_MS, 1.0)]
    assert part.large == [("spot", HOUR_MS, 7, 1)]
    assert (part.from_ms, part.to_ms) == (HOUR_MS, 2 * HOUR_MS)


def test_coverage_between_counts_missing_candles_as_zero():
    window = FlowWindow(
        asset=BTC, step_ms=HOUR_MS, from_ms=0, to_ms=4 * HOUR_MS,
        footprint={}, vwaps=[], large=[],
        coverage={0: 1.0, HOUR_MS: 0.5},
    )
    # Four candles: 1.0, 0.5, missing, missing.
    assert window.coverage_between(0, 4 * HOUR_MS) == 0.375
    assert window.coverage_between(0, 2 * HOUR_MS) == 0.75
    assert window.coverage_between(5 * HOUR_MS, 5 * HOUR_MS) == 0.0


async def test_too_little_coverage_reads_only_the_coverage():
    now = 100 * DAY_MS
    # A 1d chart of 100 days: only the last 30 can have flow.
    repo = FakeRepo(coverage={(70 + d) * DAY_MS: 1.0 for d in range(30)})
    window = await load_flow_window(repo, BTC, 0, now, DAY_MS, now_ms=now, retention_days=30,
                                    min_coverage=0.5)
    assert [c[0] for c in repo.calls] == ["coverage"]
    assert window.footprint == {} and window.large == []
    assert window.coverage_between(0, now) == 0.3


async def test_oi_and_perp_notional_are_loaded():
    now = 100 * DAY_MS
    t0 = 99 * DAY_MS
    repo = FakeRepo(
        vwaps=[("spot", t0, 100_000.0, 4e6), ("perp", t0, 100_050.0, 9e6),
               ("perp", t0 + 60_000, 100_060.0, 1e6)],
        oi=[(t0 - 300_000, 80_000.0), (t0, 80_010.0)],
        coverage={t0: 1.0},
    )
    window = await load_flow_window(repo, BTC, t0, now, HOUR_MS, now_ms=now, retention_days=30)
    assert window.vwaps == [("spot", t0, 100_000.0), ("perp", t0, 100_050.0), ("perp", t0 + 60_000, 100_060.0)]
    assert window.perp_usd == {t0: 9e6, t0 + 60_000: 1e6}
    assert window.oi == [(t0 - 300_000, 80_000.0), (t0, 80_010.0)]
    assert ("oi", "BTC", t0, now) in repo.calls


def test_slice_keeps_one_oi_sample_before_its_start():
    t0 = 99 * DAY_MS
    w = FlowWindow(asset=BTC, step_ms=HOUR_MS, from_ms=t0, to_ms=t0 + 5 * HOUR_MS,
                   oi=[(t0 + k * 300_000, float(k)) for k in range(60)],
                   perp_usd={t0 + k * 60_000: 1.0 for k in range(300)})
    part = w.slice(t0 + HOUR_MS, t0 + 2 * HOUR_MS)
    assert part.oi[0] == (t0 + HOUR_MS - 300_000, 11.0)
    assert part.oi[-1][0] < t0 + 2 * HOUR_MS
    assert min(part.perp_usd) == t0 + HOUR_MS and max(part.perp_usd) < t0 + 2 * HOUR_MS
