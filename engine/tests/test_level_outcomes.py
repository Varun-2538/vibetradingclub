"""One definition of touch, reaction, break, trend and range (spec Addendum 2026-12-15)."""
from analysis.level_outcomes import Outcome, box_end, follow_level, ranged

UNIT = 10.0  # one ATR
LOW, HIGH = 100.0, 110.0  # the band


def bar(o, h, l, c, i=0):
    return {"time": i * 60_000, "open": o, "high": h, "low": l, "close": c, "volume": 1.0}


def series(*bars):
    return [dict(b, time=i * 60_000) for i, b in enumerate(bars)]


ABOVE = bar(120, 122, 118, 120)  # sits above the band, clear of it


def test_a_bounce_of_one_atr_is_a_reaction():
    candles = series(
        ABOVE,
        bar(115, 116, 108, 112),  # touches the band from above
        bar(112, 118, 111, 117),
        bar(117, 121, 116, 120),  # high 121 >= 110 + 10: moved 1 ATR away
    )
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert out.touches == 1
    assert out.reactions == 1
    assert out.broke is None


def test_going_through_first_is_not_a_reaction():
    candles = series(
        ABOVE,
        bar(115, 116, 108, 112),  # touch from above
        bar(105, 106, 89, 101),   # low 89 <= 100 - 10: 1 ATR through, close still inside
        bar(101, 125, 100, 108),  # then far away above, too late
    )
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert out.touches == 1
    assert out.reactions == 0


def test_a_close_beyond_the_band_by_a_quarter_atr_is_a_break_and_ends_the_level():
    candles = series(
        ABOVE,
        bar(115, 116, 108, 112),
        bar(108, 109, 98, 99),    # close 99: only 0.1 ATR below, not a break
        bar(99, 100, 96, 97),     # close 97 <= 100 - 2.5: break
        bar(97, 98, 95, 96),
    )
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert out.broke == "down"
    assert out.end_index == 3


def test_two_atr_follow_through_is_a_trend():
    candles = series(
        ABOVE,
        bar(115, 116, 108, 112),
        bar(105, 106, 95, 96),    # break down at close 96
        bar(96, 97, 85, 86),
        bar(86, 87, 75, 76),      # low 75 <= 96 - 20: two ATR further
    )
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert (out.broke, out.after_break) == ("down", "trend")


def test_closing_back_inside_after_a_break_is_a_failed_break():
    candles = series(
        ABOVE,
        bar(115, 116, 108, 112),
        bar(105, 106, 95, 96),    # break down
        bar(96, 104, 94, 103),    # closes back inside the band
        *[bar(103, 106, 101, 104) for _ in range(20)],
    )
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert (out.broke, out.after_break) == ("down", "failed")
    assert out.end_index == 2


def test_a_level_that_never_breaks_ends_at_the_last_bar():
    candles = series(ABOVE, *[bar(112, 118, 109, 111) for _ in range(30)])
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert out.broke is None and out.after_break is None
    assert out.end_index == len(candles) - 1
    assert out.end_index > 0


def test_a_break_on_the_first_bar_gives_a_one_bar_box():
    below = bar(92, 95, 88, 90)  # resistance overhead
    candles = series(below, bar(90, 125, 89, 124), bar(124, 126, 122, 125))
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert out.broke == "up"
    assert out.end_index == 1
    assert isinstance(out, Outcome)


def test_leaving_the_band_on_its_own_side_is_not_a_break():
    # Formed inside the band, then rallied away and never came back through it.
    candles = series(bar(104, 108, 102, 105), bar(105, 125, 104, 124), *[bar(124, 130, 120, 126)] * 5)
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert out.broke is None
    assert out.end_index == len(candles) - 1


def _range_bars():
    support, resistance = (100.0, 105.0), (130.0, 135.0)
    inside = bar(115, 120, 110, 117)
    to_support = bar(110, 112, 103, 108)
    to_resistance = bar(125, 132, 122, 127)
    bars = [inside, to_support, inside, to_resistance, inside, inside, to_support, inside,
            to_resistance] + [inside] * 13
    return bars, support, resistance


def test_twenty_bars_between_two_boxes_touching_each_twice_is_a_range():
    bars, support, resistance = _range_bars()
    candles = series(*bars)
    assert len(candles) >= 20
    assert ranged(candles, 0, support, resistance, UNIT) is True


def test_a_close_outside_the_boxes_ends_the_range():
    bars, support, resistance = _range_bars()
    bars = bars[:10] + [bar(117, 150, 116, 145)] + bars[10:]  # closes above resistance
    candles = series(*bars)
    assert ranged(candles, 0, support, resistance, UNIT) is False


def test_the_candle_a_level_formed_on_is_not_a_touch():
    # Formed inside the band, stays there, then leaves and comes back once.
    candles = series(
        bar(104, 108, 102, 105),          # formation, inside
        bar(105, 109, 101, 106),          # still inside: the same visit
        bar(106, 118, 105, 115),          # leaves above
        bar(115, 119, 112, 116),
        bar(116, 117, 108, 112),          # comes back: one touch
    )
    out = follow_level(candles, 0, LOW, HIGH, UNIT)
    assert out.touches == 1


TOUCH = bar(115, 116, 108, 112)  # dips into the band from above, closes above it


def candles_touching_at(bars, n=100):
    return series(*[TOUCH if i in bars else ABOVE for i in range(n)])


def test_touch_bars_lists_every_entry():
    out = follow_level(candles_touching_at([5, 30, 60]), 0, LOW, HIGH, UNIT, max_bars=100)
    assert out.touch_bars == (5, 30, 60)


def test_box_end_stops_after_expiry_without_a_touch():
    out = Outcome(end_index=99, touches=2, reactions=0, broke=None, after_break=None, touch_bars=(5, 30))
    assert box_end(0, out, 50) == 80  # 30 + 50


def test_box_end_stops_at_the_first_long_gap():
    out = Outcome(end_index=200, touches=2, reactions=0, broke=None, after_break=None, touch_bars=(70, 90))
    assert box_end(0, out, 50) == 50  # nothing within 50 bars of the start


def test_box_end_never_passes_the_break():
    out = Outcome(end_index=40, touches=1, reactions=0, broke="down", after_break=None, touch_bars=(10,))
    assert box_end(0, out, 50) == 40
