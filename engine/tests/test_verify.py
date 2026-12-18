"""verify.py gives the validator's answer: 100 for an honest request, 0 for any change."""
import hashlib
import math

import verify
from services.agents.validation import build_request, keccak_hex, run_detector


def candles(n: int = 200, start: int = 1_700_000_000_000, step: int = 3_600_000):
    rows = []
    for i in range(n):
        base = 100 + 8 * math.sin(i / 9) + 3 * math.sin(i / 2.3)
        rows.append({"time": start + i * step, "open": base, "high": base + 1.5,
                     "low": base - 1.5, "close": base + 0.4 * math.sin(i), "volume": 10.0})
    return rows


def fetcher(rows):
    async def fetch(symbol, timeframe, from_ms, to_ms):
        return [r for r in rows if from_ms <= r["time"] <= to_ms]
    return fetch


def honest_request(rows):
    payload, _ = build_request("BTCUSDT", "1h", rows, run_detector(rows), code_version=verify.code_version())
    return payload


async def test_an_honest_request_scores_100():
    rows = candles()
    score, response_hash, detail = await verify.respond(honest_request(rows), fetcher(rows))
    assert score == 100
    assert detail["bars"] == len(rows)
    assert response_hash == keccak_hex({"candles_hash": detail["input_hash"], "output_hash": detail["output_hash"]})


async def test_a_moved_candle_scores_0():
    rows = candles()
    payload = honest_request(rows)
    moved = [dict(r) for r in rows]
    moved[50]["low"] -= 5
    score, _, _ = await verify.respond(payload, fetcher(moved))
    assert score == 0


async def test_an_edited_output_scores_0():
    rows = candles()
    payload = honest_request(rows)
    payload["output_hash"] = keccak_hex([])
    score, _, _ = await verify.respond(payload, fetcher(rows))
    assert score == 0


def test_code_version_is_the_start_of_the_detector_source_hash():
    source = verify.PATTERNS_SOURCE.read_bytes().replace(b"\r\n", b"\n")
    assert verify.code_version() == hashlib.sha256(source).hexdigest()[:16]


def test_decode_status_reads_response_and_response_hash():
    words = ["00" * 12 + "ab" * 20, f"{7:064x}", f"{100:064x}", "cd" * 32, f"{192:064x}", f"{1:064x}"]
    response, response_hash = verify.decode_status("0x" + "".join(words))
    assert response == 100
    assert response_hash == "0x" + "cd" * 32
