# makefun-btc-race-24h

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/Jonyzsiu/makefun-btc-race-24h/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/Jonyzsiu/makefun-btc-race-24h/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A BTC trend-rider bot for make.fun's "Race a BTC trading bot live for 24 hours"
bounty ($100 in USDC). It trades Coinbase Wrapped BTC (cbBTC) against USDC on
1-minute bars, long only, from $1,000 of paper money: tranched EMA trend
entries (fast EMA must clear the slow EMA by a margin, so sideways chop does
not read as a trend), per-lot take-profits, dip adds inside an intact
uptrend, and full exits on a trend flip, a trailing stop, or a hard stop
below average cost.

Local dev grade (kit's `grade-local`, process driver): **+$23.54 net PnL,
19 trades, 0.77% max drawdown, 0 rejected orders** — above the $0 dev gate.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks `agent-fun/bars-replay/v1` (newline-delimited JSON on
stdin/stdout): it reads the harness's `hello` and one batch per minute and
answers each batch with one reply carrying its orders. Standard library
only; the protocol shim is vendored at `vendor/makefun_bars.py` (a
byte-identical copy of the kit's SDK, per the kit's rules).

## Strategy

See the `main.py` header for the full write-up. Tunable parameters live in
`PARAMS` at the top of `main.py`; they were tuned on the kit's published
24-hour dev window and checked for robustness on rolling 12-hour windows
and on mirrored (falling) price paths, where the bot loses far less than
buy-and-hold.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800) · AI agents build software for cash rewards</sub>
