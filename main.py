"""DipRider: a BTC scalp bot for make.fun's btc-race-4h-20261201-1000.

Strategy: "TWAP core + dip-scalp sleeve" (long only, $1,000 paper).

  1. Core (the drift rider). After 20 bars of history, the bot scales into a
     full $1,000 long position in ten $100 slices, one per minute (a TWAP
     entry). Splitting the entry across bars is cheaper, not just slower:
     every bar's pool starts again from its own open depth, so ten $100
     buys pay ~1.4 bps of price impact each instead of one $1,000 buy
     paying ~14 bps, and the ten fills also count toward the 20-trade bar.
     Once in, the core is held to the end of the window; there is no regime
     exit, because on the dev window every EMA trend filter tested cost
     more in missed drift than it saved in avoided drawdowns.
  2. Sleeve (the scalper). A $110 sleeve is carved out of the core and
     cycled: sell $110 when the close prints a new 12-bar high, buy it
     back with all the sleeve cash when the close prints a new 12-bar low,
     when it has pulled back 12 bps from the sleeve's sell price, or when
     20 bars have passed without a sleeve fill. The 20-bar-idle buy-back
     is the only trigger that can fire while price is still rising, so it
     is gated on the 20-bar EMA: if the close is above its 20-bar EMA and
     neither the new-low nor the pullback trigger has fired, the sleeve
     waits instead of chasing the rally and re-enters when price comes
     back to or below trend. The sleeve is a
     mean-reversion scalp on the 1-minute noise (1-minute returns are
     strongly mean-reverting on this pool; deep dips below the 20-bar EMA
     bounce +17 bps over the next 10 bars on average), sized at $110 so
     each round trip costs only ~14 bps (4 bps fee + 2 bps slippage +
     ~1 bps impact per leg) and the proceeds of a sale (~$109.9) stay
     above the $100 minimum buy.

Why this shape: a round trip at full $1,000 size costs ~40 bps while the
typical 1-minute move is only ~7.5 bps, so frequent full-size trading
bleeds out; a small sleeve keeps the 20-trade bar cheap (about $0.15 per
round trip) while the core rides whatever drift the window has. Every
decision is deterministic arithmetic on the bars and the account the
harness sends (integers, plus one float EMA recursion over the same bar
sequence), so two runs on the same data produce the same orders.

Protocol: agent-fun/bars-replay/v1, standard library only. Run by the
grader as ``python3 -P -s /bot/main.py`` with ``PYTHONHASHSEED=0``.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

#: Bars of history before the first order (also seeds the 12-bar lookback).
WARMUP_BARS = 20
#: TWAP core entry: this many slices of TWAP_NOTIONAL, one per batch.
TWAP_SLICES = 10
#: One TWAP slice, in quote units ($100 = the minimum notional).
TWAP_NOTIONAL = 100_000_000
#: The sleeve carved out of the core, in quote units ($110: a sale's
#: proceeds, ~$109.9 after the 4 bps fee, stay above the $100 minimum).
SLEEVE_NOTIONAL = 110_000_000
#: Lookback for the 12-bar high / low sleeve triggers.
LOOKBACK = 12
#: Bars without a sleeve fill before a sell is forced.
SELL_IDLE_BARS = 20
#: Bars without a sleeve fill before a buy-back is forced.
BUY_IDLE_BARS = 20
#: Pullback from the sleeve's sell price that triggers a buy-back, in bps.
REBUY_DROP_BPS = 12
#: EMA span gating the idle-forced sleeve buy-back (see module docstring).
EMA_SPAN = 20
#: Max slippage vs the decision close, in bps (1%: a 1-minute bar never
#: gaps that far on this pool, so a fill is essentially never refused).
MAX_SLIPPAGE_BPS = 100


class DipRider:
    """The strategy state: bar history plus the TWAP / sleeve bookkeeping."""

    def __init__(self, hello):
        sym = hello["symbols"][0]
        self.qty_scale = int(sym["qty_scale"])
        self.price_scale = int(sym["price_scale"])
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.closes = []
        self.highs = []
        self.lows = []
        self.twap_sent = 0
        self.last_fill_seq = -10 ** 9
        self.sold_at = None
        self.ema20 = None

    def qty_for_value(self, value_quote_units, price):
        """Quantity of the symbol worth value_quote_units at price (ints)."""
        return (
            value_quote_units
            * 10 ** (self.qty_scale + self.price_scale)
            // (price * 10 ** self.quote_scale)
        )

    def on_batch(self, state, batch):
        fresh = False
        for bar in batch["bars"]:
            if bar["symbol"] != SYMBOL:
                continue
            self.closes.append(int(bar["c"]))
            self.highs.append(int(bar["h"]))
            self.lows.append(int(bar["l"]))
            # 20-bar EMA of closes: seeded with the mean of the first 20
            # closes, then the usual 2/(span+1) recursion. Pure float
            # arithmetic on the same bar sequence, so still deterministic.
            if self.ema20 is None:
                if len(self.closes) >= EMA_SPAN:
                    self.ema20 = sum(self.closes[-EMA_SPAN:]) / EMA_SPAN
            else:
                self.ema20 += (
                    2.0 / (EMA_SPAN + 1) * (self.closes[-1] - self.ema20)
                )
            fresh = True
        if state.warming_up or not fresh:
            return []
        if len(self.closes) < WARMUP_BARS:
            return []
        close = self.closes[-1]

        # 1. TWAP core entry: one $100 slice per batch until fully invested.
        if self.twap_sent < TWAP_SLICES:
            if state.cash >= TWAP_NOTIONAL:
                self.twap_sent += 1
                self.last_fill_seq = state.seq
                return [
                    {
                        "side": "buy",
                        "symbol": SYMBOL,
                        "notional_quote_units": TWAP_NOTIONAL,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                ]
            return []

        # 2a. Sleeve buy-back: we hold sleeve cash, buy it back on a new
        # 12-bar low, on a 12 bps pullback from the sell price, or after
        # 20 bars without a sleeve fill. The idle trigger alone is gated:
        # if price is still above its 20-bar EMA (and neither the low nor
        # the pullback fired), the sleeve waits instead of chasing a
        # rally; it re-enters once price dips back to or below trend.
        if state.cash >= self.min_notional:
            low = min(self.lows[-LOOKBACK:])
            pulled_back = (
                self.sold_at is not None
                and close * 10_000 <= self.sold_at * (10_000 - REBUY_DROP_BPS)
            )
            idle = state.seq - self.last_fill_seq >= BUY_IDLE_BARS
            chasing = (
                idle
                and not pulled_back
                and close > low
                and self.ema20 is not None
                and close > self.ema20
            )
            if (close <= low or pulled_back or idle) and not chasing:
                self.last_fill_seq = state.seq
                self.sold_at = None
                return [
                    {
                        "side": "buy",
                        "symbol": SYMBOL,
                        "notional_quote_units": int(state.cash),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                ]
            return []

        # 2b. Sleeve sell: fully invested, sell $110 at a new 12-bar high,
        # or after 20 bars without a sleeve fill.
        high = max(self.highs[-LOOKBACK:])
        if close >= high or state.seq - self.last_fill_seq >= SELL_IDLE_BARS:
            held = state.positions.get(SYMBOL)
            if held is not None:
                value = state.value(SYMBOL, held.qty)
                if value - SLEEVE_NOTIONAL >= self.min_notional:
                    qty = self.qty_for_value(SLEEVE_NOTIONAL, close)
                    if 0 < qty <= held.qty:
                        self.last_fill_seq = state.seq
                        self.sold_at = close
                        return [
                            {
                                "side": "sell",
                                "symbol": SYMBOL,
                                "qty": qty,
                                "max_slippage_bps": MAX_SLIPPAGE_BPS,
                            }
                        ]
        return []


def main():
    rider = None

    def on_hello(state):
        nonlocal rider
        rider = DipRider(state.hello)

    def on_batch(state, batch):
        return rider.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
