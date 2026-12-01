#!/usr/bin/env python3
"""Dual-timescale momentum trend bot for make.fun btc-race-24h-20261201-1800.

One mechanism: dual-timescale momentum trend following on 1-minute cbBTC/USDC
closes, with volatility-scaled entries and three exits.

Entry (flat only). Let fast be the return of the close over the last FAST_N
bars and slow the return over the last SLOW_N bars. Enter long only when
fast > 0 and slow > SLOW_MIN and fast > slow: the short trend is up, the
long trend is up by a meaningful amount, and the short trend is stronger
than the long one. Position size is scaled by inverse recent volatility:
size fraction = BASE_VOL / vol24, clamped to [MIN_FRAC, MAX_FRAC] of cash,
so the bot trades larger when the market is calm and smaller when it is
wild. No new entries in the last NO_ENTRY_TAIL scored bars, so a position
is never opened with no time left to exit.

Guardrail fallback. If no trade has happened by FALLBACK_BAR scored bars,
take one small (FALLBACK_FRAC of cash) position on the next bar whose fast
momentum is positive. A long-only bot can do nothing in a falling market,
but the race pays only entries that made at least one trade, so a small
late probe is worth more than sitting out the whole window. The probe uses
the same exits as any other entry. Last resort: if still no trade by the
last entry bar (TOTAL_BARS - NO_ENTRY_TAIL), take the probe
unconditionally, once — even a steady decline has to leave the entry with
at least one trade, and the trailing stop bounds the probe's loss to about
1.5% of a quarter-size position.

Exits (long only, whole position, whichever fires first):
  * take-profit: close >= fill price * (1 + TP_PCT)
  * trailing stop: close <= highest close since entry * (1 - TRAIL_PCT)
  * momentum exit: fast momentum < MOM_EXIT (clearly negative, not just a
    zero-crossing flicker: a tight zero threshold whipsaws a real trend leg
    on ordinary pullbacks)

Determinism. Every decision is a pure function of the closes the harness
sent and the account the harness reports. No randomness, no wall clock, no
network, no environment reads. Standard library only. Two runs on the same
bars produce byte-identical replies.

Protocol: agent-fun/bars-replay/v1, spoken through the kit's Python shim
(vendor/makefun_bars.py, byte-for-byte copy of the kit SDK shim). Orders
decided on the batch of the bar closing at minute t fill at the next bar's
open, so entries and exits are always decided on closes and never chase the
fill bar. Buys spend whole USDC from cash (integer quote units); sells dump
the whole position. At most one order per reply, far under the 16 cap.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tuned parameters (fit on the first 12h of the dev window, validated
# on the last 12h; see README for the split numbers) ---
FAST_N = 24            # fast momentum lookback, bars (24 minutes)
SLOW_N = 144           # slow momentum lookback, bars (144 minutes)
VOL_N = 24             # volatility lookback, bars
SLOW_MIN = 0.002       # slow momentum must exceed +0.2% over 144 bars
BASE_VOL = 0.0008      # reference 1-minute log-return stdev for sizing
MIN_FRAC = 0.30        # smallest entry: 30% of cash
MAX_FRAC = 0.95        # largest entry: 95% of cash
TRAIL_PCT = 0.015      # trailing stop: 1.5% below the peak close since entry
TP_PCT = 0.04          # take-profit: 4% above the fill price
MOM_EXIT = -0.008      # momentum exit: 24-bar return below -0.8%
TOTAL_BARS = 1440      # bars in the window (dev and race alike)
NO_ENTRY_TAIL = 60     # stop opening positions in the last 60 scored bars
FALLBACK_BAR = 1200    # guardrail fallback starts at scored bar 1200
FALLBACK_FRAC = 0.25   # fallback probe size: 25% of cash
MAX_SLIPPAGE_BPS = 200  # 2%: generous vs the ~0.2% typical fill move


class TrendBot:
    """Keeps the close history and the entry state for one run."""

    def __init__(self, hello):
        self.symbol = hello["symbols"][0]["symbol"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.closes = []          # closes, oldest first, as ints (price_scale units)
        self.entry_price = None   # fill price of the open position, or None
        self.peak_close = None    # highest close since entry, or None
        self.ever_traded = False  # any buy of ours filled yet
        self.last_resort_done = False  # unconditional probe already attempted
        self.scored_bars = 0      # non-warmup batches answered so far

    def _return(self, n):
        """Close return over the last n bars, or None without enough history."""
        closes = self.closes
        if len(closes) <= n:
            return None
        return closes[-1] / closes[-1 - n] - 1.0

    def _volatility(self, n):
        """Stdev of 1-bar log returns over the last n bars, or None."""
        closes = self.closes
        if len(closes) <= n:
            return None
        logs = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - n, len(closes))]
        mean = sum(logs) / len(logs)
        return math.sqrt(sum((x - mean) ** 2 for x in logs) / len(logs))

    def _buy(self, state, frac):
        """A buy order for frac of cash, capped by the weight room."""
        cash = state.cash
        room = state.weight_room(self.symbol)
        notional = int(frac * cash)
        if room < notional:
            notional = room
        if notional < self.min_notional:
            return None
        return {
            "side": "buy",
            "symbol": self.symbol,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell_all(self, state):
        """A sell order for the whole position, or None when flat."""
        holding = state.positions.get(self.symbol)
        if holding is None or holding.qty <= 0:
            return None
        return {
            "side": "sell",
            "symbol": self.symbol,
            "qty": holding.qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def on_batch(self, state, batch):
        if not state.warming_up:
            self.scored_bars += 1

        # Fills first: a buy that filled sets the entry reference from its
        # actual fill price; a sell that filled clears the position.
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            if fill.get("side") == "buy":
                self.entry_price = int(fill["price"])
                self.peak_close = self.entry_price
                self.ever_traded = True
            elif fill.get("side") == "sell":
                self.entry_price = None
                self.peak_close = None

        bar = None
        for candidate in batch.get("bars", []):
            if candidate.get("symbol") == self.symbol:
                bar = candidate
                break
        if bar is None:
            return []  # no bar for our symbol this minute: hold, decide nothing
        close = int(bar["c"])
        self.closes.append(close)

        fast = self._return(FAST_N)
        holding = self.symbol in state.positions and state.positions[self.symbol].qty > 0

        if holding:
            if self.peak_close is None:
                self.peak_close = close
            elif close > self.peak_close:
                self.peak_close = close
            take_profit = self.entry_price is not None and close >= self.entry_price * (1.0 + TP_PCT)
            trailing = self.peak_close is not None and close <= self.peak_close * (1.0 - TRAIL_PCT)
            momentum_out = fast is not None and fast < MOM_EXIT
            if take_profit or trailing or momentum_out:
                order = self._sell_all(state)
                return [order] if order is not None else []
            return []

        # Flat: never trade on warmup bars (the harness rejects them).
        if state.warming_up:
            return []
        # Last resort: no trade yet and the entry window is closing — take
        # the probe unconditionally, once, before the tail cutoff blocks it.
        if (
            not self.ever_traded
            and not self.last_resort_done
            and self.scored_bars >= TOTAL_BARS - NO_ENTRY_TAIL
        ):
            self.last_resort_done = True
            order = self._buy(state, FALLBACK_FRAC)
            return [order] if order is not None else []
        # Never open a position in the last NO_ENTRY_TAIL scored bars.
        if self.scored_bars > TOTAL_BARS - NO_ENTRY_TAIL:
            return []
        if fast is None:
            return []
        slow = self._return(SLOW_N)
        if slow is None:
            return []

        # Guardrail fallback: no trade yet and the window is nearly over.
        if not self.ever_traded and self.scored_bars >= FALLBACK_BAR and fast > 0:
            order = self._buy(state, FALLBACK_FRAC)
            return [order] if order is not None else []

        # The entry rule: fast up, slow meaningfully up, fast stronger.
        if fast > 0 and slow > SLOW_MIN and fast > slow:
            vol = self._volatility(VOL_N)
            if vol is None or vol <= 0:
                frac = MAX_FRAC
            else:
                frac = BASE_VOL / vol
                if frac > MAX_FRAC:
                    frac = MAX_FRAC
                elif frac < MIN_FRAC:
                    frac = MIN_FRAC
            order = self._buy(state, frac)
            return [order] if order is not None else []
        return []


def main():
    holder = {}

    def on_hello(state):
        holder["bot"] = TrendBot(state.hello)

    def on_batch(state, batch):
        return holder["bot"].on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
