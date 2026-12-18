"""
Price levels from trades that actually executed, as boxes over their own candles
(spec §5a and the Addendum of 2026-12-15).

Three kinds, all from Binance spot and USD-M perp aggTrades in a FlowWindow:

- poc / node: the busiest prices of a volume profile over the window. A node's
  box is its price +- half a bandwidth, from the first candle that traded there
  in earnest to the candle that broke it (or the last candle).
- absorption: a candle whose taker delta was extreme while its body barely
  moved; the side that hit the price was absorbed. Its box is the wick zone the
  absorbed side pushed into.

Every number here is executed volume. Nothing says who traded or why.

Pure: no I/O. Point in time as far as its input is: it only reads the candles
and the window it is given.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

from analysis.level_outcomes import box_end, follow_level
from analysis.oi_levels import oi_profile
from analysis.patterns import atr
from flow.window import FlowWindow



@dataclass(frozen=True)
class FlowParams:
    """
    Every knob of the detector, in one place: the chat, the level study and the
    tuner (flow.research.level_tuning) all pass one of these. The defaults are
    what the chat uses; they change only by a commit, never by a tuning run.
    """

    bandwidth_atr: float = 0.25  # box height and peak spacing, in ATRs
    node_start_share: float = 0.20  # a node's box starts at the first candle with this share of its busiest
    absorb_sigma: float = 2.0  # |delta| this many standard deviations out is extreme
    absorb_max_move_atr: float = 0.3  # ...while the body moved at most this far its way
    max_nodes: int = 5
    max_absorption: int = 3
    oi_min_share: float = 0.0  # keep a box only with this share of the window's open OI (0 = off)
    expiry_bars: int = 50  # a drawn box ends this long after its last touch


MIN_BANDWIDTH_BUCKETS = 2
MIN_COVERAGE = 0.5
MIN_BOX_BANDWIDTH = 0.25
# Candles needed before a delta can be called extreme against the others.
MIN_DELTA_SAMPLES = 5
# A Gaussian kernel reaches this many sigmas each side.
KERNEL_SIGMAS = 3

def _basis_buckets(window: FlowWindow) -> int:
    """Perp minus spot, the median per-minute VWAP gap, in whole buckets; 0 without overlap."""
    spot = {t: v for m, t, v in window.vwaps if m == "spot"}
    gaps = [v - spot[t] for m, t, v in window.vwaps if m == "perp" and t in spot]
    if not gaps:
        return 0
    return int(round(median(gaps) / window.asset.bucket))


class _Cells:
    """
    Dollars bought and sold per candle and bucket, both markets on the spot grid,
    as sorted bucket indexes with running sums: a band's dollars in a candle are
    two binary searches, not a walk over every bucket.
    """

    def __init__(self, candles: Sequence[dict], window: FlowWindow, shift: int):
        self.bucket = window.asset.bucket
        self.keys: List[np.ndarray] = []
        self.cum_buy: List[np.ndarray] = []
        self.cum_sell: List[np.ndarray] = []
        for c in candles:
            agg: Dict[int, List[float]] = {}
            for market, buckets in window.footprint.get(int(c["time"]), {}).items():
                offset = shift if market == "perp" else 0
                for bucket, (buy, sell) in buckets.items():
                    cell = agg.setdefault(int(bucket) - offset, [0.0, 0.0])
                    cell[0] += buy
                    cell[1] += sell
            keys = np.array(sorted(agg), dtype=np.int64)
            price = (keys + 0.5) * self.bucket
            buy = np.array([agg[k][0] for k in keys.tolist()], dtype=float) * price
            sell = np.array([agg[k][1] for k in keys.tolist()], dtype=float) * price
            self.keys.append(keys)
            self.cum_buy.append(np.concatenate(([0.0], np.cumsum(buy))))
            self.cum_sell.append(np.concatenate(([0.0], np.cumsum(sell))))

    def __len__(self) -> int:
        return len(self.keys)

    def traded(self, i: int) -> bool:
        return len(self.keys[i]) > 0

    def delta(self, i: int) -> float:
        return float(self.cum_buy[i][-1] - self.cum_sell[i][-1])

    def band(self, i: int, low: float, high: float) -> Tuple[float, float]:
        """(buy usd, sell usd) in candle i for buckets whose middle is in [low, high]."""
        lo = math.ceil(low / self.bucket - 0.5 - 1e-9)
        hi = math.floor(high / self.bucket - 0.5 + 1e-9)
        keys = self.keys[i]
        a = int(np.searchsorted(keys, lo, side="left"))
        z = int(np.searchsorted(keys, hi, side="right"))
        if z <= a:
            return 0.0, 0.0
        return (float(self.cum_buy[i][z] - self.cum_buy[i][a]),
                float(self.cum_sell[i][z] - self.cum_sell[i][a]))

    def profile(self) -> Tuple[np.ndarray, np.ndarray]:
        """(bucket, usd) summed over every candle."""
        if not any(len(k) for k in self.keys):
            return np.array([], dtype=np.int64), np.array([])
        keys = np.concatenate(self.keys)
        usd = np.concatenate([np.diff(b) + np.diff(s) for b, s in zip(self.cum_buy, self.cum_sell)])
        uniq, inverse = np.unique(keys, return_inverse=True)
        return uniq, np.bincount(inverse, weights=usd)


def _mid(bucket: float, index: int) -> float:
    return (index + 0.5) * bucket


def _peaks(cells: _Cells, window: FlowWindow, bandwidth: float, max_nodes: int) -> List[float]:
    """The busiest prices of the smoothed profile, at least a bandwidth apart, busiest first."""
    keys, usd = cells.profile()
    if len(keys) == 0:
        return []
    lo, hi = int(keys[0]), int(keys[-1])
    bucket = window.asset.bucket
    sigma = max(bandwidth / bucket, 1.0)
    radius = int(math.ceil(KERNEL_SIGMAS * sigma))
    raw = np.zeros(hi - lo + 1 + 2 * radius)
    raw[keys - lo + radius] = usd
    x = np.arange(-radius, radius + 1)
    kernel = np.exp(-0.5 * (x / sigma) ** 2)
    smooth = np.convolve(raw, kernel, mode="same")

    left = np.concatenate(([-np.inf], smooth[:-1]))
    right = np.concatenate((smooth[1:], [-np.inf]))
    candidates = np.nonzero((smooth > 0) & (smooth >= left) & (smooth > right))[0]
    candidates = candidates[np.argsort(-smooth[candidates], kind="stable")]
    kept: List[float] = []
    for i in candidates.tolist():
        price = _mid(bucket, i - radius + lo)
        if all(abs(price - k) >= bandwidth for k in kept):
            kept.append(price)
        if len(kept) == max_nodes:
            break
    return kept


def _side(low: float, high: float, last_close: float) -> str:
    return "support" if (low + high) / 2 < last_close else "resistance"


def _box(candles, cells, window, shift, kind, held, low, high, start, unit, last_close,
         expiry_bars: int) -> Dict[str, Any]:
    # A box that holds runs to the last candle on screen while price keeps visiting it.
    out = follow_level(candles, start, low, high, unit, max_bars=len(candles))
    end = box_end(start, out, expiry_bars)
    buy = sell = 0.0
    for i in range(start, end + 1):
        bu, se = cells.band(i, low, high)
        buy += bu
        sell += se
    t_from = int(candles[start]["time"])
    t_to = int(candles[end]["time"])
    bucket = window.asset.bucket
    prints = 0
    for market, t, b, n in window.large:
        index = b - shift if market == "perp" else b
        if t_from <= t <= t_to and low <= _mid(bucket, index) <= high:
            prints += n
    return {
        "kind": kind,
        "held": held,
        "low": float(low),
        "high": float(high),
        "from": t_from,
        "to": t_to,
        "side": _side(low, high, last_close),
        "usd": buy + sell,
        "buy_usd": buy,
        "sell_usd": sell,
        "large_prints": prints,
        "touches": out.touches,
        "reactions": out.reactions,
        "broke": out.broke,
        "after_break": out.after_break,
    }


def _nodes(candles, cells, window, shift, bandwidth, unit, last_close, params: FlowParams) -> List[Dict[str, Any]]:
    boxes = []
    if params.max_nodes <= 0:
        return boxes
    for rank, price in enumerate(_peaks(cells, window, bandwidth, params.max_nodes)):
        low, high = price - bandwidth / 2, price + bandwidth / 2
        per_candle = [sum(cells.band(i, low, high)) for i in range(len(candles))]
        busiest = max(per_candle) if per_candle else 0.0
        if busiest <= 0:
            continue
        start = next(i for i, v in enumerate(per_candle) if v >= params.node_start_share * busiest)
        kind = "poc" if rank == 0 else "node"
        boxes.append(_box(candles, cells, window, shift, kind, None, low, high, start, unit, last_close,
                          params.expiry_bars))
    return boxes


def _absorption(candles, cells, window, shift, bandwidth, unit, last_close,
                params: FlowParams) -> List[Dict[str, Any]]:
    deltas = [cells.delta(i) for i in range(len(cells))]
    traded = [d for i, d in enumerate(deltas) if cells.traded(i)]
    if len(traded) < MIN_DELTA_SAMPLES:
        return []
    sigma = float(np.std(traded))
    if sigma <= 0:
        return []
    found = []
    for i, (c, d) in enumerate(zip(candles, deltas)):
        if abs(d) < params.absorb_sigma * sigma:
            continue
        o, cl = float(c["open"]), float(c["close"])
        if (cl - o) * math.copysign(1.0, d) > params.absorb_max_move_atr * unit:
            continue
        min_height = MIN_BOX_BANDWIDTH * bandwidth
        if d < 0:  # selling hit the price and was absorbed: the lower wick
            held, low = "selling", float(c["low"])
            high = max(min(o, cl), low + min_height)
        else:  # buying absorbed: the upper wick
            held, high = "buying", float(c["high"])
            low = min(max(o, cl), high - min_height)
        found.append((abs(d), i, held, low, high))
    found.sort(reverse=True)
    chosen = sorted(found[:max(params.max_absorption, 0)], key=lambda f: f[1])
    return [
        _box(candles, cells, window, shift, "absorption", held, low, high, i, unit, last_close,
             params.expiry_bars)
        for _, i, held, low, high in chosen
    ]


def detect_flow_levels(candles: Sequence[dict], window: FlowWindow,
                       params: FlowParams = FlowParams()) -> Dict[str, Any]:
    """
    {"coverage", "from", "levels": [box]}. Nodes first (POC, then by size), then
    absorption boxes by time. Under MIN_COVERAGE of the candles' flow, no levels.
    """
    if not candles:
        return {"coverage": 0.0, "from": window.from_ms, "levels": []}
    first = int(candles[0]["time"])
    last = int(candles[-1]["time"])
    coverage = window.coverage_between(first, last + window.step_ms)
    result: Dict[str, Any] = {"coverage": coverage, "from": window.from_ms, "levels": []}
    if coverage < MIN_COVERAGE:
        return result

    unit = atr(candles)
    bandwidth = max(params.bandwidth_atr * unit, MIN_BANDWIDTH_BUCKETS * window.asset.bucket)
    if unit <= 0:
        unit = bandwidth
    last_close = float(candles[-1]["close"])
    shift = _basis_buckets(window)
    cells = _Cells(candles, window, shift)
    levels = (
        _nodes(candles, cells, window, shift, bandwidth, unit, last_close, params)
        + _absorption(candles, cells, window, shift, bandwidth, unit, last_close, params)
    )
    profile = oi_profile(candles, window, shift) if levels else None
    if profile is not None:
        index = {int(c["time"]): i for i, c in enumerate(candles)}
        for box in levels:
            start, end = index[box["from"]], index[box["to"]]
            box["oi_opened_usd"] = profile.opened_usd(start, end, box["low"], box["high"])
            box["oi_open_usd"] = profile.open_usd(end, box["low"], box["high"])
        result["oi_coverage"] = profile.coverage()
        if params.oi_min_share > 0:
            floor = params.oi_min_share * profile.total_open_usd()
            levels = [b for b in levels if b["oi_open_usd"] >= floor]
    result["levels"] = levels
    return result
