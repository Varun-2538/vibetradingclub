"""
What a price level did after it formed: one definition, used both for the
status written on a level box and for the level study (spec, Addendum
2026-12-15, "Outcome of a level").

All distances are in units of ATR (`unit`). A level is a band [low, high].

- Touch: a bar trading into the band (high >= low edge and low <= high edge).
  A run of consecutive touching bars is one touch: price sitting in a band for
  ten bars has visited it once, not ten times.
- Reaction: after a touch, price moves >= 1 ATR away from the band before it
  moves >= 1 ATR through it, within 20 bars (the §10 primary metric).
- Break: a close >= 0.25 ATR beyond the band on the far side from where price
  held, i.e. through it. Price leaving a band on its own side (a bounce, or a
  node price rallied away from) is not a break. The first break ends the level.
- After a break: "trend" when price travels >= 2 ATR further than the break
  close in the break direction within 20 bars, without first closing back
  inside the band; "failed" otherwise. None while fewer than 20 bars have
  followed and neither has happened yet.
- Range: >= 20 consecutive bars closing between a support and a resistance
  box, touching each at least twice.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

REACTION_ATR = 1.0
HORIZON_BARS = 20
BREAK_CLEAR_ATR = 0.25  # analysis.structure.BREAKOUT_CLEAR_ATR
TREND_ATR = 2.0
RANGE_MIN_BARS = 20
RANGE_MIN_TOUCHES = 2


@dataclass
class Outcome:
    end_index: int
    touches: int
    reactions: int
    broke: Optional[str]  # "up" | "down" | None
    after_break: Optional[str]  # "trend" | "failed" | None
    touch_bars: Tuple[int, ...] = ()  # the bar of every counted touch, in order


def _touching(c, low: float, high: float) -> bool:
    return float(c["high"]) >= low and float(c["low"]) <= high


def _reacted(candles: Sequence[dict], j: int, low: float, high: float, unit: float, from_above: bool) -> bool:
    """Did the touch at bar j bounce 1 ATR away before going 1 ATR through, within the horizon?"""
    away, through = REACTION_ATR * unit, REACTION_ATR * unit
    for c in candles[j + 1: j + 1 + HORIZON_BARS]:
        hi, lo = float(c["high"]), float(c["low"])
        # Through is checked first: a bar that did both is not a clean bounce.
        if from_above:
            if lo <= low - through:
                return False
            if hi >= high + away:
                return True
        else:
            if hi >= high + through:
                return False
            if lo <= low - away:
                return True
    return False


def _after_break(candles: Sequence[dict], b: int, low: float, high: float, unit: float,
                 direction: str) -> Optional[str]:
    ref = float(candles[b]["close"])
    following = candles[b + 1: b + 1 + HORIZON_BARS]
    for c in following:
        if direction == "up":
            if float(c["high"]) >= ref + TREND_ATR * unit:
                return "trend"
            if float(c["close"]) <= high:
                return "failed"
        else:
            if float(c["low"]) <= ref - TREND_ATR * unit:
                return "trend"
            if float(c["close"]) >= low:
                return "failed"
    return "failed" if len(following) >= HORIZON_BARS else None


def _side(close: float, low: float, high: float, side: Optional[str]) -> Optional[str]:
    """Which side of the band a close is on; inside it, the answer given. Once set, a side only ends with a break."""
    if close > high:
        return "above"
    if close < low:
        return "below"
    return side


def follow_level(candles: Sequence[dict], start: int, low: float, high: float, unit: float,
                 *, max_bars: int = 100) -> Outcome:
    """Walk bars start+1 .. start+max_bars until the first break."""
    last = min(start + max_bars, len(candles) - 1)
    clear = BREAK_CLEAR_ATR * unit
    touches = reactions = 0
    touch_bars: List[int] = []
    # The bar the level is followed from is where it formed (or where the study
    # stands): already being in the band there is not a visit.
    was_touching = _touching(candles[start], low, high)
    side = _side(float(candles[start]["close"]), low, high, None)
    for i in range(start + 1, last + 1):
        c = candles[i]
        close = float(c["close"])
        direction = None
        if side == "above" and close <= low - clear:
            direction = "down"
        elif side == "below" and close >= high + clear:
            direction = "up"
        if direction:
            return Outcome(i, touches, reactions, direction,
                           _after_break(candles, i, low, high, unit, direction), tuple(touch_bars))
        side = side or _side(close, low, high, None)
        touching = _touching(c, low, high)
        if touching and not was_touching:
            touches += 1
            touch_bars.append(i)
            prev_close = float(candles[i - 1]["close"])
            if _reacted(candles, i, low, high, unit, from_above=prev_close >= (low + high) / 2):
                reactions += 1
        was_touching = touching
    return Outcome(max(start, last), touches, reactions, None, None, tuple(touch_bars))


def box_end(start: int, outcome: Outcome, expiry_bars: int) -> int:
    """
    The last bar a level's box is drawn to: its break (or the end of the follow),
    unless price stayed away for more than `expiry_bars` bars first - then the
    box ends `expiry_bars` after the start or the last touch before that gap.
    """
    anchor = start
    for touch in outcome.touch_bars:
        if touch - anchor > expiry_bars:
            break
        anchor = touch
    return min(anchor + expiry_bars, outcome.end_index)


def ranged(candles: Sequence[dict], start: int, support: Tuple[float, float],
           resistance: Tuple[float, float], unit: float, *, max_bars: int = 100) -> bool:
    """
    From `start`, is there a stretch of >= 20 bars, every close inside
    [support low, resistance high], touching each box at least twice?
    `unit` is accepted for a uniform signature; the definition has no ATR term.
    """
    floor, ceiling = support[0], resistance[1]
    end = min(start + max_bars, len(candles) - 1)
    run_len = sup_touches = res_touches = 0
    sup_was = res_was = False
    for i in range(start, end + 1):
        c = candles[i]
        if not floor <= float(c["close"]) <= ceiling:
            run_len = sup_touches = res_touches = 0
            sup_was = res_was = False
            continue
        run_len += 1
        sup = _touching(c, *support)
        res = _touching(c, *resistance)
        sup_touches += sup and not sup_was
        res_touches += res and not res_was
        sup_was, res_was = sup, res
        if run_len >= RANGE_MIN_BARS and sup_touches >= RANGE_MIN_TOUCHES and res_touches >= RANGE_MIN_TOUCHES:
            return True
    return False
