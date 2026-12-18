"""
Which assets the order-flow collector records, and the fixed grid their prices
are bucketed on.

The bucket size is fixed per asset for the life of the data: footprint rows are
keyed by bucket index, so changing a bucket would split history into two grids
that can't be summed. Reads re-bucket to coarser grids; ingest never changes.

Symbols are keyed by (venue, market) so later phases add Bybit, OKX and the rest
by adding entries, not new fields.
"""
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Asset:
    name: str
    bucket: float
    large_trade_usd: float
    symbols: Dict[Tuple[str, str], str] = field(default_factory=dict, hash=False, compare=False)


def _binance(symbol: str) -> Dict[Tuple[str, str], str]:
    return {("binance", "spot"): symbol, ("binance", "perp"): symbol}


ASSETS: Dict[str, Asset] = {
    "BTC": Asset("BTC", 5.0, 250_000, _binance("BTCUSDT")),
    "ETH": Asset("ETH", 0.25, 100_000, _binance("ETHUSDT")),
    "SOL": Asset("SOL", 0.01, 50_000, _binance("SOLUSDT")),
}

# Upper bounds in USD notional per trade; the last class is open-ended.
SIZE_CLASSES: Tuple[str, ...] = ("s", "m", "l", "xl")
_SIZE_BOUNDS = ((10_000, "s"), (100_000, "m"), (1_000_000, "l"))


def active_assets(names: str) -> List[Asset]:
    """Assets named in a comma list such as settings.flow_assets. Unknown names are a config error."""
    out: List[Asset] = []
    for raw in names.split(","):
        name = raw.strip().upper()
        if not name:
            continue
        if name not in ASSETS:
            raise ValueError(f"Unknown flow asset '{name}'; known: {', '.join(ASSETS)}")
        out.append(ASSETS[name])
    return out


def asset_for_symbol(venue: str, market: str, symbol: str) -> Optional[Asset]:
    for asset in ASSETS.values():
        if asset.symbols.get((venue, market)) == symbol:
            return asset
    return None


def bucket_index(asset: Asset, price: float) -> int:
    # Rounding first absorbs float error: 145.23 / 0.01 is 14522.999..., not 14523.
    return math.floor(round(price / asset.bucket, 6))


def bucket_price(asset: Asset, index: int) -> float:
    """Lower edge of a bucket, rounded to the grid's own precision."""
    places = max(0, -math.floor(math.log10(asset.bucket)) + 2)
    return round(index * asset.bucket, places)


def size_class(usd: float) -> str:
    for bound, name in _SIZE_BOUNDS:
        if usd < bound:
            return name
    return "xl"
