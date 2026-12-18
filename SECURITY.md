# Security

## Reporting a vulnerability

Please report privately, not in a public issue: open this repository's **Security** tab
and choose **Report a vulnerability**. Include what you found, how to reproduce it, and
what an attacker could do with it.

Please give us a reasonable time to fix it before you disclose it.

## What matters most

- **The vault contracts** (`contracts/src`). Anything that lets the operator, or anyone
  other than the owner, move funds out of a vault, change a stop, target or deadline
  after a position opens, raise a cap, or swap at a worse price than the oracle allows.
  Anything that blocks the owner from withdrawing or revoking the operator.
- **Validation** (`engine/services/agents`, `engine/verify.py`). Any way to make a
  validation pass for candles or results other than the ones a request pinned.

Reports about the hosted app (vibetrading.club and its API) are welcome through the
same channel, although its code is not in this repository.

## Known limits

The vault is unaudited. Until it is audited, the factory caps every vault at $500, and
this is a constant that cannot be changed for deployed vaults. It trades long only.
