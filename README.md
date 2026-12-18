# VibeTrading core

The parts of [VibeTrading](https://vibetrading.club) you are asked to trust, published
so you don't have to.

VibeTrading reads crypto and stock charts, lets you write trading rules in plain words,
makes every rule pass a backtest, and can then trade it from a vault you own. This
repository holds the code behind each of those promises:

| Folder | What it is | The promise it backs |
|---|---|---|
| [`contracts/`](contracts/) | `TradingVault`, `VaultFactory`, `AgentValidationRegistry` and their tests | We can open and close a position in your vault, and nothing else. We can never withdraw |
| [`engine/analysis/`](engine/analysis/) | The detectors: levels, double bottoms and tops, candle shapes, indicators, order-flow levels | Every mark on the chart comes from these rules, not from a language model |
| [`engine/backtest/`](engine/backtest/) | Replay, signal study, trade model, tuning | A rule trades only after passing a backtest on data it never saw |
| [`engine/services/agents/`](engine/services/agents/) | How validation requests are built | Anyone can re-run what our agents published |
| [`engine/verify.py`](engine/verify.py) | A command that re-runs one validation and compares it with the chain | You can check us yourself |
| [`analytics/dune/`](analytics/dune/) | Queries behind the public Dune dashboard | Every vault, deposit and trade, from raw chain logs |
| [`research/`](research/) | The order-flow level study, including the result that the boxes do not yet beat random prices | We publish what did not work too |

The rest of the app (website, API, trading bot, chat assistant, Strategy Lab) is not
here. Nothing in this repository needs it.

## Check a validation yourself

Every hour our pattern agent files a validation request on Sepolia, and the backtester
files one for backtests that rules had to pass. A request pins the exact Binance candles
it read and a hash of what our code found. `verify.py` re-fetches those candles,
re-runs this repository's code and compares its answer with the one on chain.

```bash
cd engine
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python verify.py request 0x36d37d44243fb773dfa0fd832a522342537a9bc5dbc9e4a59a84c192ce273357
```

```
Request       0x36d37d44...3357
              the request hashes to it
Agent         patterns (patterns)
Window        ETHUSDT 1h, 200 bars, 2026-12-09 22:00 UTC to 2026-12-18 05:00 UTC
Code version  request ca00d15dca3ee9c6, this checkout ca00d15dca3ee9c6
Candles       200 re-fetched from Binance, input hash matches
Output        re-run output hash matches
Your answer   100  (response hash 0x38956b09...77b0)
On chain      100  (response hash 0x38956b09...77b0)
              your answer agrees with the one on chain
```

Request hashes are in the `ValidationRequest` events of the
[AgentValidationRegistry on Sepolia](https://sepolia.etherscan.io/address/0xF6d521750a1c695aa5ee9F8CD0475723F0941bdA)
and on each agent's page at [vibetrading.club/agents](https://vibetrading.club/agents).
The script fetches the request body from our API by its hash and refuses it unless it
hashes to exactly that value; `--file` takes a saved copy instead, and `--offline`
skips the chain.

**Which code ran.** Each request names a code version: the first 16 hex digits of the
SHA-256 of `engine/analysis/patterns.py`. `python verify.py code-version` prints it for
your checkout, and `MANIFEST.json` records it for each release. The code version
identifies the pattern detector only, so if a backtest from an older release does not
reproduce, check out that release's tag and run it again.

## Run the tests

```bash
cd engine && pytest            # the detectors, the backtest engine and verify.py
cd contracts && forge test --no-match-path test/Fork.t.sol
```

The fork tests (`test/Fork.t.sol`) run a full round trip on every market against both
mainnets and need RPC URLs; see [`contracts/README.md`](contracts/README.md).

## Deployed contracts

| | Address |
|---|---|
| VaultFactory on Robinhood Chain (4663) | [`0x04C96936670c38982D1e7eF23caDd84d6891c818`](https://robinhoodchain.blockscout.com/address/0x04C96936670c38982D1e7eF23caDd84d6891c818) |
| VaultFactory on Arbitrum One (42161) | [`0x04C96936670c38982D1e7eF23caDd84d6891c818`](https://arbitrum.blockscout.com/address/0x04c96936670c38982d1e7ef23cadd84d6891c818) |
| AgentValidationRegistry on Sepolia | [`0xF6d521750a1c695aa5ee9F8CD0475723F0941bdA`](https://sepolia.etherscan.io/address/0xF6d521750a1c695aa5ee9F8CD0475723F0941bdA) |

The vault is **unaudited** and capped at $500 per vault in the factory until it is.

## How this repository is kept current

The code is developed in VibeTrading's private repository and copied here file for file
on each release. Nothing is edited on the way: `engine/analysis/patterns.py` here is the
same file that runs in production, which is what makes the code version above mean
anything. `MANIFEST.json` lists every file with its SHA-256 and the source commit.
Folder names under `engine/` (`models/`, `services/`) follow the app's layout, which is
why a few packages hold only one or two files.

Issues and pull requests are welcome. Accepted changes are made in the private
repository and arrive here with the next release.

## License

[MIT](LICENSE). Security reports: see [SECURITY.md](SECURITY.md).
