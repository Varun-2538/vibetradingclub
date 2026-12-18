"""
What the pattern agent asks to have validated.

The detector is deterministic: the same candles always give the same findings. So a
request pins the input (a closed candle window, by hash) and the output (the findings,
by hash), and anyone can re-fetch that window and re-run the same code. The request
hash recorded on chain is the keccak of the request itself, which our API serves by
that hash.

Volume is left out of the input hash: the detector does not read it, and providers
revise it after the fact, which would fail an honest check.
"""
import json
from typing import Any, Dict, List, Sequence, Tuple

from eth_utils import keccak

from analysis.patterns import detect_double_patterns

DETECTOR = "analysis.patterns.detect_double_patterns"
DETECTOR_PARAMS = {"strictness": "balanced", "source": "wick"}
OHLC = ("time", "open", "high", "low", "close")


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


def keccak_hex(value: Any) -> str:
    return "0x" + keccak(canonical(value)).hex()


def candles_hash(candles: Sequence[Dict[str, Any]]) -> str:
    return keccak_hex([[float(c[k]) if k != "time" else int(c[k]) for k in OHLC] for c in candles])


def run_detector(candles: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return detect_double_patterns(list(candles), **DETECTOR_PARAMS)


def request_hash(payload: Dict[str, Any]) -> str:
    return keccak_hex(payload)


def build_request(
    symbol: str,
    timeframe: str,
    candles: Sequence[Dict[str, Any]],
    findings: Sequence[Dict[str, Any]],
    *,
    code_version: str,
) -> Tuple[Dict[str, Any], str]:
    payload = {
        "agent": "patterns",
        "detector": DETECTOR,
        "params": DETECTOR_PARAMS,
        "code_version": code_version,
        "symbol": symbol,
        "timeframe": timeframe,
        "from_ms": int(candles[0]["time"]),
        "to_ms": int(candles[-1]["time"]),
        "bars": len(candles),
        "candles_hash": candles_hash(candles),
        "output_hash": keccak_hex(list(findings)),
        "findings": len(findings),
    }
    return payload, request_hash(payload)
