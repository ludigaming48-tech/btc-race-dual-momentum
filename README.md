# btc-race-dual-momentum

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/ludigaming48-tech/btc-race-dual-momentum/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/ludigaming48-tech/btc-race-dual-momentum/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

Deterministic dual-timescale momentum trend bot for the make.fun competition
`btc-race-24h-20261201-1800`: trade cbBTC/USDC minute by minute on 1-minute
on-chain bars, long only, $1,000 paper, protocol `agent-fun/bars-replay/v1`.

## Mechanism (one)

Dual-timescale momentum trend following on 1-minute closes:

- **Entry** (flat only): fast momentum (24-bar close return) > 0 **and** slow
  momentum (144-bar close return) > +0.2% **and** fast > slow. The short
  trend is up, the long trend is up by a meaningful amount, and the short
  trend is stronger than the long one — trend confirmation, not a single
  noisy bar.
- **Size**: inverse recent volatility. Entry fraction = 0.0008 / (24-bar
  log-return stdev), clamped to [30%, 95%] of cash. Calm market → larger
  size; wild market → smaller size. Hard cap 95% of cash per trade, one
  open position, at most one order per reply.
- **Exits** (whole position, whichever fires first): take-profit +4% above
  the fill price; trailing stop 1.5% below the highest close since entry;
  momentum exit when the 24-bar return falls below −0.8% (a clear-negative
  band, not a zero crossing: a zero threshold whipsaws a real trend leg on
  ordinary pullbacks — verified on the dev window).
- **No-entry tail**: no new positions in the last 60 scored bars.
- **Guardrail fallback**: if no trade has happened by scored bar 1200, take
  one small (25% of cash) position on the next fast > 0 bar, with the same
  exits. Last resort: if still no trade by the last entry bar (1380), take
  the probe unconditionally, once. The race pays only entries that made ≥1
  trade, so a small late probe beats sitting out a flat/falling window;
  the trailing stop bounds the probe's loss to ~1.5% of a quarter-size
  position.

## Why this shape

- The dev window is two regimes in one: a +2.75% uptrend (first 12h) then
  flat chop (+0.11%, second 12h). A tight trailing stop / tight momentum
  exit churns the trend leg to death; a loose one bleeds in chop. The
  tuned numbers ride the trend leg (one entry, take-profit exit) and stay
  flat in chop (the +0.2% slow-momentum floor filters chop entries).
- No overfitting to the dev top: the parameters sit on flat plateaus, not
  spikes (trailing 1.0–3.0% and momentum exit −0.6% to −1.2% all give the
  same full-window result; take-profit 4% is the round middle of the
  3.5–4.5% band, not the spike at 4.5%).

## Tuned parameters

| Parameter | Value |
|---|---|
| FAST_N / SLOW_N / VOL_N | 24 / 144 / 24 bars |
| SLOW_MIN | +0.2% over 144 bars |
| BASE_VOL / MIN_FRAC / MAX_FRAC | 0.0008 / 30% / 95% |
| TRAIL_PCT / TP_PCT / MOM_EXIT | 1.5% / 4% / −0.8% |
| NO_ENTRY_TAIL / FALLBACK_BAR / FALLBACK_FRAC | 60 / 1200 / 25% |
| MAX_SLIPPAGE_BPS | 200 (2%) |

## Local verification (offline simulator, same fill model as the kit)

| Split | Net PnL | Max DD | Orders |
|---|---:|---:|---|
| Full dev window (1440 bars) | +$37.22 | 0.77% | 2 (1 round trip) |
| First 12h (fit) | +$26.33 | — | 1 buy (flattened at split end) |
| Last 12h (validate) | −$2.66 | — | 2 (1 round trip) |

Reference points on the same window: buy-and-hold +$25.26; the kit's own
`ema-cross` baseline −$107.37. Dev gate needs net PnL > $0; this bot clears
it with margin on both halves taken together and stays well inside the 15%
drawdown bound (0.77%).

## Verified with the kit harness (`grade-local --driver process`)

Graded 4× on the dev window (v1, the revised bot twice, and the final
commit — all four runs score identically, and all four action logs are
byte-identical, proving the revisions after v1 are dev-inert: they only
add the never-triggered-on-dev last-resort probe and touch the README):

| | Net PnL | Return | Max DD | Trades | Fees | Rejected |
|---|---:|---:|---:|---:|---:|---:|
| `grade-local` dev | +$37.221499 | +3.72% | 0.77% | 2 | $0.78 | 0 |

Guardrails compliant (`trades_ok`, `drawdown_ok`); net PnL at 2x fees
+$36.43. Determinism: `action_log_sha256`
`88283a2c8afa1e4b4d6dcc3f4c8791bcb9ea33f65cab2bd67252ebdb312e4c1f` on all
four runs. `result_sha256` also covers the repo snapshot, so it moves when
a commit touches any file (including this README); the action log — what
determinism is judged on — does not. Note: a local process-run
`result_sha256` also differs from the server's because the local Node
version differs (see the grade output's `mismatches`); the action log —
and the score — do not depend on that.

## Determinism

Pure function of the closes and the account the harness reports. No
randomness, no wall clock, no network, no environment reads. Standard
library only. Two `grade-local` runs must print the same `result_sha256`.

## Layout

- `main.py` — the bot (entrypoint, Python 3.13, stdlib only)
- `vendor/makefun_bars.py` — byte-for-byte copy of the kit's Python SDK shim
- `LICENSE` — MIT
- `.makefun/owner.json` — claim file for the make.fun account's wallet

## Grade locally

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot <this-repo> --driver process
```
