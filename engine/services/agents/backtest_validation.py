"""
Validating a backtest by running it again.

A backtest is what a rule must pass before it may trade money, so it is the result
most worth checking. The engine is deterministic - replay, tuning, trade maths and
even the bootstrap (seeded) - so a request pins the exact candle window the job read
(warm-up included) and the results it reported, and a validator re-fetches that window
from the exchange and re-runs the whole job with the same code.
"""
from typing import Any, Dict, List, Sequence, Tuple

from backtest import runner
from services.agents.validation import candles_hash, keccak_hex, request_hash
from services.history_service import TIMEFRAME_MS

DETECTOR = "backtest.runner.run_job"


def job_window(report: Dict[str, Any]) -> Tuple[int, int, int]:
    """First bar, last bar and bar count of everything the job read."""
    meta = report["meta"]
    step = TIMEFRAME_MS[meta["timeframe"]]
    warmup = int(meta["warmup_bars"])
    return int(meta["from"]) - warmup * step, int(meta["to"]), warmup + int(meta["bars"])


SCHEMA = 2  # 2: the request carries the published results, compared field by field

_MISSING = "<missing from the re-run>"


def results_of(report: Dict[str, Any]) -> Dict[str, Any]:
    """What a backtest is judged on: signals, the study, trades and the settings used."""
    meta = report["meta"]
    return {"signals": report["signals"], "study": report["study"], "trades": report["trades"],
            "params": meta["params"], "exit": meta["exit"]}


def project(new: Any, like: Any) -> Any:
    """
    `new`, reduced to the shape of `like`. A field the re-run adds that the original
    never published contradicts nothing and is dropped; a published field the re-run
    lacks is kept as a marker, so it fails the comparison.
    """
    if isinstance(like, dict):
        return {k: project(new[k], v) if isinstance(new, dict) and k in new else _MISSING for k, v in like.items()}
    if isinstance(like, list) and isinstance(new, list) and len(new) == len(like):
        return [project(n, l) for n, l in zip(new, like)]
    return new


def report_digest(report: Dict[str, Any]) -> str:
    return keccak_hex(results_of(report))


def build_backtest_request(
    job: Dict[str, Any], candles: Sequence[Dict[str, Any]], *, code_version: str
) -> Tuple[Dict[str, Any], str]:
    report = job["report"]
    from_ms, to_ms, bars = job_window(report)
    payload = {
        "agent": "backtester",
        "kind": "backtest",
        "schema": SCHEMA,
        "results": results_of(report),
        "detector": DETECTOR,
        "code_version": code_version,
        "job_id": str(job["id"]),
        "request": job["request"],
        "symbol": report["meta"]["symbol"],
        "timeframe": report["meta"]["timeframe"],
        "from_ms": from_ms,
        "to_ms": to_ms,
        "bars": bars,
        "candles_hash": candles_hash(candles),
        "output_hash": report_digest(report),
    }
    return payload, request_hash(payload)


class _Window:
    """The re-fetched candles, standing in for the history table."""

    def __init__(self, candles: List[Dict[str, Any]]):
        self.candles = candles

    async def load(self, symbol: str, timeframe: str, start_ms: int = 0, end_ms: Any = None) -> List[Dict[str, Any]]:
        return self.candles


class _NoStore:
    """No tape cache and nothing written: the re-run starts from the candles alone."""

    report: Dict[str, Any] = {}

    async def status_of(self, job_id: str) -> str:
        return "running"

    async def set_progress(self, job_id: str, status: str, progress: float) -> None:
        return None

    async def get_tape(self, key: str) -> None:
        return None

    async def put_tape(self, key: str, bars: int, rows: List[Any]) -> None:
        return None

    async def finish(self, job_id: str, report: Dict[str, Any]) -> None:
        self.report = report

    async def fail(self, job_id: str, error: str) -> None:
        raise RuntimeError(f"re-run failed: {error}")


async def rerun_digest(payload: Dict[str, Any], candles: List[Dict[str, Any]]) -> str:
    """
    The digest of the re-run's results, on exactly the fields the request published.
    Results that do not hash to the pinned output give "0x": they are not what was pinned.
    """
    published = payload["results"]
    if keccak_hex(published) != payload["output_hash"]:
        return "0x"
    report = await runner.run_job({"id": payload["job_id"], "request": payload["request"]},
                                  jobs=_NoStore(), history=_Window(candles))
    return keccak_hex(project(results_of(report), published))
