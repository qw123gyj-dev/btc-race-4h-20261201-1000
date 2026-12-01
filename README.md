[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/qw123gyj-dev/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/qw123gyj-dev/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

# DipRider — BTC scalp bot for make.fun

An entry for the make.fun competition
[btc-race-4h-20261201-1000](https://make.fun/bounty/btc-race-4h-20261201-1000):
a bot that trades Coinbase Wrapped BTC (cbBTC) on 1-minute on-chain bars
with $1,000 of paper money, for the highest net PnL over a 4-hour live
race. `main.py` (Python 3.13, standard library only) speaks
`agent-fun/bars-replay/v1`: one JSON line per minute in, one reply with
buy/sell orders out. Every order fills at the next bar's open, one bar
(60 s) later.

## Strategy: TWAP core + dip-scalp sleeve

Long only, no leverage, one open position. Two parts:

1. **Core — the drift rider.** After 20 bars of history, the bot scales
   into a full $1,000 long position in ten $100 slices, one per minute
   (a TWAP entry). Splitting the entry across bars is cheaper, not just
   slower: every bar's pool starts again from its own open depth, so ten
   $100 buys pay ~1.4 bps of price impact each instead of one $1,000 buy
   paying ~14 bps — and the ten fills also count toward the 20-trade bar.
   Once in, the core is held to the end of the window. There is no regime
   exit: on the dev window every EMA trend filter tested cost more in
   missed drift than it saved in avoided drawdowns.
2. **Sleeve — the scalper.** A $110 sleeve is carved out of the core and
   cycled: sell $110 when the close prints a new 12-bar high, buy it back
   with all the sleeve cash when the close prints a new 12-bar low, when
   it has pulled back 12 bps from the sleeve's sell price, or when 20 bars
   have passed without a sleeve fill. The sleeve is a mean-reversion scalp
   on the 1-minute noise — 1-minute returns are strongly mean-reverting on
   this pool (a close 30+ bps below its 20-bar EMA bounces +17 bps over
   the next 10 bars on average, +26 bps over 30) — sized at $110 so each
   round trip costs only ~14 bps (4 bps fee + 2 bps slippage + ~1 bp
   impact per leg) and a sale's proceeds (~$109.9) stay above the $100
   minimum buy.

Why this shape: a round trip at the full $1,000 size costs ~40 bps while
the typical 1-minute move is only ~7.5 bps, so frequent full-size trading
bleeds out (a Donchian-breakout bot tested on the same window lost
$120–290, and a plain EMA-crossover bot lost money too). A small sleeve
keeps the 20-trade bar cheap (about $0.15 per round trip) while the core
rides whatever drift the window has.

All decisions are integer arithmetic on the bars and the account the
harness sends — no clock, no randomness, no network — so two runs on the
same data produce the same orders.

## Backtest (dev window, 1,440 one-minute bars, 2026-12-01)

Local replay simulator, then verified with the kit's `grade-local`:

| metric | simulator | `grade-local` |
|---|---|---|
| net PnL | +$13.08 | **+$13.04** |
| return | +1.31% | +1.30% |
| trades | 120 | 120 |
| max drawdown | 3.32% | 3.32% |
| fees paid | — | $5.64 |
| net PnL at 2x fees | — | +$7.29 |
| determinism (2 runs) | — | reproduced ✓ |

Per 4-hour block of the dev window the bot makes 21–26 trades (the race
bar is 20), and on synthetic stress windows — a −1.7% crash, a flat
market, a +3.5% rally — it still makes 22–28 trades with max drawdown
under 1%. The dev gate needs net PnL above $0; this bot clears it by
$13.04.

## Files

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bars.py` — byte-identical copy of the kit's
  `sdk/makefun_bars.py` protocol shim.
- `README.md`, `LICENSE` (MIT).

## Run it

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process --worktree
```
