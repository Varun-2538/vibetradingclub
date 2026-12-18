"""
Open interest by price, estimated (design 2026-12-15 §3).

Binance reports one open interest number per 5 minutes, not per price. When it
rises, the new contracts are assumed opened at the prices perp traded at in
those minutes, weighted by each minute's traded dollars. When it falls, which
contracts closed is unknown, so every price's open amount shrinks in the same
proportion. Contracts opened before the window are not modelled; `coverage()`
says how much of today's open interest the model accounts for.

Pure: no I/O.
"""
from __future__ import annotations

import bisect
import math
from typing import Dict, List, Optional, Sequence

import numpy as np

from flow.window import OI_PERIOD_MS, FlowWindow

MIN_OI_COVERAGE = 0.5  # share of the window's 5-minute slots that must have a sample


class OIProfile:
    """
    Every attributed opening as one event (candle, price bucket, coins), and how
    much of it survives later decreases, kept sparse: a long chart over a wide
    price range costs one entry per traded minute, not candles x buckets.

    A decrease scales every open amount by the same factor, so an opening's
    survivor at any later moment is its coins times exp(L_then - L_opened),
    where L is the running sum of log factors. A decrease that closes
    everything starts a new epoch: earlier openings are gone for good.
    """

    def __init__(self, bucket: float, ev_row, ev_col, ev_coins, ev_log, ev_epoch, ev_seq,
                 at_log, at_epoch, at_seq, unattributed_coin: float, last_oi_coin: float):
        self._bucket = bucket
        self._row, self._col, self._coins = ev_row, ev_col, ev_coins
        self._log, self._epoch, self._seq = ev_log, ev_epoch, ev_seq
        self._at_log, self._at_epoch, self._at_seq = at_log, at_epoch, at_seq
        self._price = (ev_col + 0.5) * bucket
        self.unattributed_coin = unattributed_coin
        self._last_oi_coin = last_oi_coin

    def _band(self, low: float, high: float) -> np.ndarray:
        first = math.ceil(low / self._bucket - 0.5) if math.isfinite(low) else -math.inf
        last = math.floor(high / self._bucket - 0.5) if math.isfinite(high) else math.inf
        return (self._col >= first) & (self._col <= last)

    def _surviving(self, at: int) -> np.ndarray:
        """Coins of every opening still open at the end of candle `at` (0 for later or dead ones)."""
        alive = (self._seq < self._at_seq[at]) & (self._epoch == self._at_epoch[at])
        return np.where(alive, self._coins * np.exp(np.minimum(self._at_log[at] - self._log, 0.0)), 0.0)

    def opened_usd(self, start: int, end: int, low: float, high: float) -> float:
        """Contracts opened in the band during candles start..end, in USD at each price."""
        mask = self._band(low, high) & (self._row >= start) & (self._row <= end)
        return float(np.dot(self._coins[mask], self._price[mask]))

    def open_usd(self, at: int, low: float, high: float) -> float:
        """Contracts estimated still open in the band at the end of candle `at`, in USD."""
        mask = self._band(low, high)
        return float(np.dot(self._surviving(at)[mask], self._price[mask]))

    def total_open_usd(self) -> float:
        return float(np.dot(self._surviving(len(self._at_seq) - 1), self._price))

    def coverage(self) -> float:
        if self._last_oi_coin <= 0:
            return 0.0
        return min(1.0, float(self._surviving(len(self._at_seq) - 1).sum()) / self._last_oi_coin)


def oi_profile(candles: Sequence[dict], window: FlowWindow, shift: int) -> Optional[OIProfile]:
    """
    The profile over the candles, or None when the window's OI samples cover less
    than half of its 5-minute slots. `shift` is the perp-minus-spot basis in
    buckets, as for the footprint: perp prices are moved onto the spot grid. A
    minute whose price lies far outside the candles' range (a broken VWAP) is
    left out.
    """
    if not candles:
        return None
    times = [int(c["time"]) for c in candles]
    first, end = times[0], max(window.to_ms, times[-1] + window.step_ms)
    samples = sorted(window.oi)
    slots = max(1, -(-(end - first) // OI_PERIOD_MS))
    if sum(1 for t, _ in samples if first <= t < end) < MIN_OI_COVERAGE * slots or len(samples) < 2:
        return None

    bucket = window.asset.bucket
    low = min(float(c["low"]) for c in candles)
    high = max(float(c["high"]) for c in candles)
    span = max(high - low, bucket)
    minute_col: Dict[int, int] = {}
    for m, t, v in window.vwaps:
        if m != "perp" or v <= 0:
            continue
        col = int(math.floor(v / bucket)) - shift
        if low - span <= (col + 0.5) * bucket <= high + span:
            minute_col[t] = col
    usd = {t: u for t, u in window.perp_usd.items() if u > 0 and t in minute_col}
    minutes: List[int] = sorted(t for t in usd if first <= t < end)

    n = len(times)
    ends = [t + window.step_ms for t in times]
    ev_row: List[int] = []
    ev_col: List[int] = []
    ev_coins: List[float] = []
    ev_log: List[float] = []
    ev_epoch: List[int] = []
    ev_seq: List[int] = []
    at_log, at_epoch, at_seq = np.zeros(n), np.zeros(n, dtype=np.int64), np.zeros(n, dtype=np.int64)
    log_factor, epoch, seq, open_coins, unattributed = 0.0, 0, 0, 0.0, 0.0
    k = 0  # next candle whose end-of-candle state is not recorded yet

    for (t0, c0), (t1, c1) in zip(samples, samples[1:]):
        if t1 <= first or t0 >= end:
            continue
        while k < n and t1 > ends[k]:
            at_log[k], at_epoch[k], at_seq[k] = log_factor, epoch, seq
            k += 1
        delta = c1 - c0
        if delta > 0:
            lo_i, hi_i = bisect.bisect_left(minutes, t0), bisect.bisect_left(minutes, t1)
            inside = minutes[lo_i:hi_i]
            weight = sum(usd[t] for t in inside)
            if weight <= 0:
                unattributed += delta
            else:
                for t in inside:
                    ev_row.append(bisect.bisect_right(times, t) - 1)
                    ev_col.append(minute_col[t])
                    ev_coins.append(delta * usd[t] / weight)
                    ev_log.append(log_factor)
                    ev_epoch.append(epoch)
                    ev_seq.append(seq)
                open_coins += delta
        elif delta < 0 and open_coins > 0:
            factor = 1.0 + delta / open_coins
            if factor <= 0:
                epoch, log_factor, open_coins = epoch + 1, 0.0, 0.0
            else:
                log_factor += math.log(factor)
                open_coins *= factor
        seq += 1
    while k < n:
        at_log[k], at_epoch[k], at_seq[k] = log_factor, epoch, seq
        k += 1
    return OIProfile(bucket, np.array(ev_row, dtype=np.int64), np.array(ev_col, dtype=np.int64),
                     np.array(ev_coins), np.array(ev_log), np.array(ev_epoch, dtype=np.int64),
                     np.array(ev_seq, dtype=np.int64), at_log, at_epoch, at_seq,
                     unattributed, samples[-1][1])
