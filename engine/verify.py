"""
Check a VibeTrading validation yourself.

Every hour our pattern agent files a validation request on Sepolia, and so does the
backtester for each backtest a rule had to pass before it could trade. A request pins
its input (a closed window of Binance candles, by hash) and its output (what our code
found, by hash). Our validator re-fetches the window, re-runs the code and answers 100
or 0 on chain. This script does the same thing on your machine, with this repository's
code, and tells you whether your answer agrees with the one on chain.

    python verify.py code-version
    python verify.py request 0x<request hash>
    python verify.py request --file request.json

The request hash is in the ValidationRequest events of the AgentValidationRegistry
on Sepolia, and on each agent's page at vibetrading.club/agents.
"""
import argparse
import asyncio
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx
from eth_utils import keccak

from services.agents.backtest_validation import rerun_digest
from services.agents.validation import candles_hash, keccak_hex, request_hash, run_detector
from services.history_service import BINANCE_KLINES, parse_klines

API = "https://api.vibetrading.club"
SEPOLIA_RPC = "https://ethereum-sepolia-rpc.publicnode.com"
REGISTRY = "0xF6d521750a1c695aa5ee9F8CD0475723F0941bdA"  # AgentValidationRegistry on Sepolia
PATTERNS_SOURCE = Path(__file__).resolve().parent / "analysis" / "patterns.py"
PASS, FAIL = 100, 0
PAGE = 1000  # Binance's most candles per call

Fetch = Callable[[str, str, int, int], Awaitable[List[Dict[str, Any]]]]


def code_version(source: Path = PATTERNS_SOURCE) -> str:
    """The code version a request names: the start of the SHA-256 of analysis/patterns.py."""
    return hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]


async def binance_window(symbol: str, timeframe: str, from_ms: int, to_ms: int,
                         client: Optional[httpx.AsyncClient] = None) -> List[Dict[str, Any]]:
    """Closed candles opening within [from_ms, to_ms], straight from Binance, paged."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=20.0)
    rows: List[List[Any]] = []
    start = from_ms
    try:
        while start <= to_ms:
            params = {"symbol": symbol, "interval": timeframe, "startTime": start, "endTime": to_ms, "limit": PAGE}
            response = await client.get(BINANCE_KLINES, params=params)
            response.raise_for_status()
            page = response.json()
            rows.extend(page)
            if len(page) < PAGE:
                break
            start = int(page[-1][0]) + 1
    finally:
        if own:
            await client.aclose()
    candles = parse_klines(rows, int(time.time() * 1000))
    return [c for c in candles if from_ms <= c["time"] <= to_ms]


async def respond(payload: Dict[str, Any], fetch: Fetch) -> Tuple[int, str, Dict[str, Any]]:
    """
    The validator's answer, computed the way ours computes it (services/agents/validator.py
    in the app, which is not public because it shares an import with the app's cache).
    Returns the score, the response hash filed on chain, and what was compared.
    """
    candles = await fetch(payload["symbol"], payload["timeframe"], payload["from_ms"], payload["to_ms"])
    input_hash = candles_hash(candles) if candles else "0x"
    if payload.get("kind") == "backtest":
        # Re-running is only meaningful on exactly the bars the job read.
        same = input_hash == payload["candles_hash"] and len(candles) == payload["bars"]
        output_hash = await rerun_digest(payload, candles) if same else "0x"
    else:
        output_hash = keccak_hex(run_detector(candles)) if candles else "0x"
    ok = input_hash == payload["candles_hash"] and output_hash == payload["output_hash"]
    detail = {"bars": len(candles), "input_hash": input_hash, "output_hash": output_hash}
    return (PASS if ok else FAIL), keccak_hex({"candles_hash": input_hash, "output_hash": output_hash}), detail


def load_request(hash_: Optional[str], file: Optional[str], api: str) -> Dict[str, Any]:
    """The request as filed: from a file you saved, or from our API by its hash."""
    if file:
        body = json.loads(Path(file).read_text(encoding="utf-8"))
    else:
        response = httpx.get(f"{api.rstrip('/')}/api/agents/validations/{hash_}", timeout=20.0)
        response.raise_for_status()
        body = response.json()
    return body["payload"] if "payload" in body and isinstance(body["payload"], dict) else body


def decode_status(result: str) -> Tuple[int, str]:
    """Response and response hash from getValidationStatus's return data."""
    words = [result[2 + i * 64: 2 + (i + 1) * 64] for i in range((len(result) - 2) // 64)]
    return int(words[2], 16), "0x" + words[3]


def onchain_status(hash_: str, rpc: str, registry: str) -> Optional[Tuple[int, str]]:
    """The answer recorded on Sepolia, or None if the request is unknown or unanswered."""
    selector = keccak(text="getValidationStatus(bytes32)")[:4].hex()
    call = {"to": registry, "data": "0x" + selector + hash_[2:].rjust(64, "0")}
    body = {"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [call, "latest"]}
    reply = httpx.post(rpc, json=body, timeout=20.0).json()
    if "error" in reply or not reply.get("result") or reply["result"] == "0x":
        return None
    response, response_hash = decode_status(reply["result"])
    if response_hash == "0x" + "0" * 64:
        return None  # filed, not answered yet
    return response, response_hash


def utc(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def check(args: argparse.Namespace) -> int:
    payload = load_request(args.hash, args.file, args.api)
    computed = request_hash(payload)
    hash_ = (args.hash or computed).lower()
    line = lambda label, text: print(f"{label:<14}{text}")

    line("Request", hash_)
    line("", "the request hashes to it" if computed == hash_ else f"MISMATCH: the request hashes to {computed}")
    line("Agent", f"{payload.get('agent')} ({payload.get('kind', 'patterns')})")
    line("Window", f"{payload['symbol']} {payload['timeframe']}, {payload['bars']} bars, "
                   f"{utc(payload['from_ms'])} to {utc(payload['to_ms'])}")
    mine = code_version()
    same_code = payload.get("code_version") == mine
    line("Code version", f"request {payload.get('code_version')}, this checkout {mine}"
                         + ("" if same_code else " - DIFFERENT: check out the release whose MANIFEST.json names it"))

    score, response_hash, detail = asyncio.run(respond(payload, binance_window))
    line("Candles", f"{detail['bars']} re-fetched from Binance, input hash "
                    + ("matches" if detail["input_hash"] == payload["candles_hash"] else "DOES NOT match"))
    line("Output", "re-run output hash " + ("matches" if detail["output_hash"] == payload["output_hash"] else "DOES NOT match"))
    line("Your answer", f"{score}  (response hash {response_hash})")

    if computed != hash_:
        return 1
    chain = None if args.offline else onchain_status(hash_, args.rpc, args.registry)
    if chain is None:
        line("On chain", "not checked" if args.offline else "no answer recorded yet")
        return 0 if score == PASS else 1
    agrees = chain == (score, response_hash)
    line("On chain", f"{chain[0]}  (response hash {chain[1]})")
    line("", "your answer agrees with the one on chain" if agrees else "your answer DIFFERS from the one on chain")
    return 0 if agrees else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Check a VibeTrading validation yourself.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("code-version", help="print the detector code version of this checkout")
    req = sub.add_parser("request", help="re-run one validation request and compare with the chain")
    req.add_argument("hash", nargs="?", help="the request hash, 0x...")
    req.add_argument("--file", help="a saved request (JSON) instead of fetching it from the API")
    req.add_argument("--api", default=API, help=f"where requests are served (default {API})")
    req.add_argument("--rpc", default=SEPOLIA_RPC, help="a Sepolia JSON-RPC endpoint")
    req.add_argument("--registry", default=REGISTRY, help="the AgentValidationRegistry address")
    req.add_argument("--offline", action="store_true", help="skip the on-chain comparison")
    args = parser.parse_args(argv)

    if args.command == "code-version":
        print(code_version())
        return 0
    if not args.hash and not args.file:
        parser.error("give a request hash or --file")
    return check(args)


if __name__ == "__main__":
    sys.exit(main())
