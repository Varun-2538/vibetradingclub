"""
A window of stored order flow, read once and grouped by the chart's candles.

Level detection and the level study both work on candles, so the footprint is
summed per candle in SQL and handed over as candle -> market -> bucket ->
(buy volume, sell volume). Everything is in unix milliseconds, and candle keys
keep the phase of the window's first candle: a candle's key is its open time.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple

from flow.universe import Asset

DAY_MS = 86_400_000
OI_PERIOD_MS = 300_000

Footprint = Dict[int, Dict[str, Dict[int, Tuple[float, float]]]]


@dataclass
class FlowWindow:
    asset: Asset
    step_ms: int
    from_ms: int
    to_ms: int
    footprint: Footprint = field(default_factory=dict)
    vwaps: List[Tuple[str, int, float]] = field(default_factory=list)
    # (market, candle_ms, bucket, count) of large trades
    large: List[Tuple[str, int, int, int]] = field(default_factory=list)
    coverage: Dict[int, float] = field(default_factory=dict)
    # (time_ms, oi_coin) Binance USD-M open interest, 5-minute samples, from one before from_ms
    oi: List[Tuple[int, float]] = field(default_factory=list)
    # perp minute -> traded notional in USD
    perp_usd: Dict[int, float] = field(default_factory=dict)

    def coverage_between(self, a_ms: int, b_ms: int) -> float:
        """Mean coverage of the candles opening in [a_ms, b_ms); a missing candle counts as 0."""
        if b_ms <= a_ms:
            return 0.0
        count = -(-(b_ms - a_ms) // self.step_ms)
        total = sum(v for t, v in self.coverage.items() if a_ms <= t < b_ms)
        return total / count

    def slice(self, a_ms: int, b_ms: int) -> "FlowWindow":
        """The candles opening in [a_ms, b_ms), with the minutes and trades in that range."""
        return FlowWindow(
            asset=self.asset,
            step_ms=self.step_ms,
            from_ms=a_ms,
            to_ms=b_ms,
            footprint={t: v for t, v in self.footprint.items() if a_ms <= t < b_ms},
            vwaps=[r for r in self.vwaps if a_ms <= r[1] < b_ms],
            large=[r for r in self.large if a_ms <= r[1] < b_ms],
            coverage={t: v for t, v in self.coverage.items() if a_ms <= t < b_ms},
            oi=[r for r in self.oi if a_ms - OI_PERIOD_MS <= r[0] < b_ms],
            perp_usd={t: v for t, v in self.perp_usd.items() if a_ms <= t < b_ms},
        )


async def load_flow_window(repo, asset: Asset, from_ms: int, to_ms: int, step_ms: int,
                           now_ms: int, retention_days: int, min_coverage: float = 0.0) -> FlowWindow:
    """
    Read [from_ms, to_ms) for one asset. The start is clipped up to the retention
    horizon, on a candle boundary, since nothing older is kept; a window that is
    entirely older makes no queries at all.

    Coverage is read first. When the requested candles have less than
    `min_coverage` of their flow (a 1d chart reaching back years), only the
    coverage is returned and the footprint is never scanned.
    """
    requested_from = int(from_ms)
    cutoff = now_ms - retention_days * DAY_MS
    start = int(from_ms)
    if start < cutoff:
        start += -(-(cutoff - start) // step_ms) * step_ms
    end = int(to_ms)
    window = FlowWindow(asset=asset, step_ms=step_ms, from_ms=start, to_ms=end)
    if end <= start:
        return window

    window.coverage = {
        int(t): float(v)
        for t, v in (await repo.window_coverage_by_candle(asset.name, start, end, step_ms)).items()
    }
    if min_coverage > 0 and window.coverage_between(requested_from, end) < min_coverage:
        return window

    for market, candle, bucket, buy, sell in await repo.window_footprint(asset.name, start, end, step_ms):
        cell = window.footprint.setdefault(int(candle), {}).setdefault(market, {})
        cell[int(bucket)] = (float(buy), float(sell))
    minutes = await repo.window_vwaps(asset.name, start, end)
    window.vwaps = [(m, int(t), float(v)) for m, t, v, _ in minutes]
    window.perp_usd = {int(t): float(usd) for m, t, _, usd in minutes if m == "perp"}
    window.oi = [(int(t), float(c)) for t, c in await repo.window_oi(asset.name, start, end)]
    window.large = [
        (m, int(t), int(b), int(n))
        for m, t, b, n in await repo.window_large_trades(asset.name, start, end, step_ms, asset.bucket)
    ]
    return window
