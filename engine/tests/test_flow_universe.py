"""Instrument universe: which assets we collect, their fixed price grid, and trade size classes."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flow.universe import (
    ASSETS,
    SIZE_CLASSES,
    active_assets,
    asset_for_symbol,
    bucket_index,
    bucket_price,
    size_class,
)


def test_v1_assets_and_their_fixed_buckets():
    assert {a.name: a.bucket for a in active_assets("BTC,ETH,SOL")} == {"BTC": 5.0, "ETH": 0.25, "SOL": 0.01}
    assert ASSETS["BTC"].large_trade_usd == 250_000
    assert ASSETS["ETH"].large_trade_usd == 100_000
    assert ASSETS["SOL"].large_trade_usd == 50_000


def test_active_assets_tolerates_spacing_and_refuses_unknown_names():
    assert [a.name for a in active_assets(" btc , Eth ")] == ["BTC", "ETH"]
    with pytest.raises(ValueError):
        active_assets("BTC,DOGE")


def test_symbol_lookup_both_markets():
    assert asset_for_symbol("binance", "spot", "ETHUSDT").name == "ETH"
    assert asset_for_symbol("binance", "perp", "SOLUSDT").name == "SOL"
    assert asset_for_symbol("binance", "perp", "XRPUSDT") is None


def test_bucket_index_survives_float_error_on_small_ticks():
    assert bucket_index(ASSETS["SOL"], 145.23) == 14523
    assert bucket_index(ASSETS["BTC"], 96424.99) == 19284
    assert bucket_price(ASSETS["ETH"], bucket_index(ASSETS["ETH"], 3401.30)) == 3401.25


def test_size_class_edges():
    assert SIZE_CLASSES == ("s", "m", "l", "xl")
    assert [size_class(x) for x in (9_999.99, 10_000, 99_999, 100_000, 999_999, 1_000_000)] == [
        "s", "m", "m", "l", "l", "xl",
    ]
