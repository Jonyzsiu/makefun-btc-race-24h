"""BTC trend rider for make.fun btc-race-24h-20261201-1800.

Trades CBBTC (Coinbase Wrapped BTC) against USDC, one-minute bars, long only,
starting from 1,000 USDC of paper money. Standard library only; speaks
agent-fun/bars-replay/v1 through the vendored kit shim (vendor/makefun_bars.py).

Idea
----
Ride the trend in tranches and bank gains along the way, instead of betting
the whole stack on one entry:

* Trend filter: a fast EMA of the 1-minute closes above a slow EMA, with the
  latest close above the slow EMA, means "uptrend". The fast EMA must also
  clear the slow one by a margin (MIN_SEP_BPS), so sideways chop does not
  read as a trend. We only buy in an uptrend, so in a falling market the
  bot mostly sits in cash.
* Tranched entries: each buy is one fixed-size tranche (default $150). At
  most one buy per batch and at least BUY_GAP bars between buys, so entries
  spread out along the trend instead of piling in at one price. Total
  exposure is capped at MAX_INVEST_BPS of equity.
* Profit taking per lot: every filled buy becomes a lot with its own fill
  price. When a lot is up TP1 bps we sell half of it; when it is up TP2 bps
  we sell the rest. Winners are banked while the trend runs, and the freed
  cash funds the next tranche.
* Dip add: a sharp short dip (DIP_BARS-bar return below -DIP_BPS) inside an
  otherwise intact uptrend buys one smaller tranche, catching the bounce.
* Exits: the whole position is sold when the fast EMA crosses back below the
  slow EMA, when the close falls TRAIL_BPS below the highest close seen
  while holding, or when the close falls HARD_STOP_BPS below the position's
  average cost. No new buys are started once BUY_CUTOFF bars have passed,
  so the bot is not left holding a fresh tranche at the window's end.

Determinism: no clock, no environment, no randomness, no network, no files.
All state comes from the bars the harness sends; EMAs are plain floats
updated in bar order, so two runs on the same data decide the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
USDC = 1_000_000  # quote units per USDC

# Tunable strategy parameters (see the module docstring for what each does).
PARAMS = {
    "fast_len": 36,        # fast EMA length, in bars
    "slow_len": 144,       # slow EMA length, in bars
    "tranche_usd": 200,    # one buy tranche, in USDC
    "dip_usd": 100,        # one dip-add tranche, in USDC
    "max_invest_bps": 9500,  # cap on position value, in bps of equity
    "buy_gap_bars": 12,    # minimum bars between two buys
    "tp1_bps": 300,        # first take-profit, bps above the lot's fill price
    "tp1_frac_bps": 5000,  # share of the lot sold at TP1 (bps of the lot)
    "tp2_bps": 600,        # second take-profit, bps above the lot's fill price
    "trail_bps": 300,      # trailing stop, bps below the peak close while holding
    "hard_stop_bps": 400,  # hard stop, bps below the position's average cost
    "dip_bars": 12,        # lookback for the dip measurement, in bars
    "dip_bps": -60,        # dip threshold, bps of return over dip_bars
    "buy_cutoff_bar": 1380,  # stop opening new buys after this many bars seen
    "slip_bps": 500,       # max_slippage_bps on every order
    "min_sep_bps": 25,     # fast EMA must clear the slow EMA by this much to buy
    "exit_sep_bps": 0,     # exit once the fast EMA falls back to slow*(1+this)
}


class Lot:
    """One filled buy tranche, tracked until fully sold."""

    __slots__ = ("qty", "price", "tp1_done")

    def __init__(self, qty, price):
        self.qty = qty          # remaining quantity, in qty units
        self.price = price      # fill price, in price units
        self.tp1_done = False   # first take-profit already taken


class Bot:
    def __init__(self, params):
        self.p = params
        self.closes = []        # closes seen, in price units
        self.ema_fast = None
        self.ema_slow = None
        self.lots = []          # open lots, oldest first
        self.last_buy_seq = -10 ** 9
        self.peak = 0           # highest close seen while holding
        self.bars_seen = 0

    # -- indicators -----------------------------------------------------
    def _update_indicators(self, close):
        p = self.p
        self.closes.append(close)
        if self.ema_fast is None:
            self.ema_fast = float(close)
            self.ema_slow = float(close)
        else:
            af = 2.0 / (p["fast_len"] + 1)
            aslow = 2.0 / (p["slow_len"] + 1)
            self.ema_fast += af * (close - self.ema_fast)
            self.ema_slow += aslow * (close - self.ema_slow)

    def _uptrend(self, close):
        # A real trend, not noise: the fast EMA must clear the slow one by a
        # margin, and the latest close must sit above the slow EMA.
        return (
            self.ema_fast is not None
            and self.ema_fast * 10000 > self.ema_slow * (10000 + self.p["min_sep_bps"])
            and close > self.ema_slow
        )

    # -- fills ----------------------------------------------------------
    def _apply_fills(self, batch):
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL or fill.get("status") != "filled":
                continue
            qty = int(fill["qty"])
            price = int(fill["price"])
            if qty <= 0:
                continue
            if fill["side"] == "buy":
                self.lots.append(Lot(qty, price))
            else:  # sell: consume lots oldest first
                left = qty
                while left > 0 and self.lots:
                    lot = self.lots[0]
                    take = lot.qty if lot.qty < left else left
                    lot.qty -= take
                    left -= take
                    if lot.qty == 0:
                        self.lots.pop(0)

    # -- helpers --------------------------------------------------------
    def _held_qty(self, state):
        holding = state.positions.get(SYMBOL)
        return holding.qty if holding else 0

    def _avg_cost_price(self, state):
        holding = state.positions.get(SYMBOL)
        if not holding or holding.qty == 0:
            return 0
        # value(qty, price) = qty * price * 10**quote_scale // 10**(qty_scale + price_scale);
        # invert it: price = cost * 10**(qty_scale + price_scale) // (qty * 10**quote_scale).
        sym = state.symbols[SYMBOL]
        return (
            holding.cost * 10 ** (sym["qty_scale"] + sym["price_scale"])
            // (holding.qty * 10 ** state.hello["capital"]["quote_scale"])
        )

    def _sell_all(self, state, orders):
        qty = self._held_qty(state)
        if qty > 0:
            orders.append(
                {
                    "side": "sell",
                    "symbol": SYMBOL,
                    "qty": qty,
                    "max_slippage_bps": self.p["slip_bps"],
                }
            )
        return orders

    # -- decision -------------------------------------------------------
    def on_batch(self, state, batch):
        p = self.p
        self.bars_seen += 1
        self._apply_fills(batch)
        bar = state.latest.get(SYMBOL)
        if bar is None:
            return []
        close = int(bar["c"])
        self._update_indicators(close)
        if state.warming_up or len(self.closes) < p["slow_len"]:
            return []

        orders = []
        held_qty = self._held_qty(state)
        holding = held_qty > 0
        if holding and close > self.peak:
            self.peak = close

        # 1. Full exits: trend flip, trailing stop, hard stop.
        exit_now = False
        if holding:
            if self.ema_fast * 10000 < self.ema_slow * (10000 + p["exit_sep_bps"]):
                exit_now = True
            elif self.peak and close * 10000 < self.peak * (10000 - p["trail_bps"]):
                exit_now = True
            else:
                avg = self._avg_cost_price(state)
                if avg and close * 10000 < avg * (10000 - p["hard_stop_bps"]):
                    exit_now = True
        if exit_now:
            self.peak = 0
            return self._sell_all(state, orders)

        # 2. Take profits, lot by lot. Sells are sized from the lots the bot
        #    itself tracked; the total never exceeds the held quantity.
        if holding:
            sold_qty = 0
            for lot in list(self.lots):
                if lot.qty == 0:
                    continue
                if not lot.tp1_done and close * 10000 >= lot.price * (10000 + p["tp1_bps"]):
                    qty = lot.qty * p["tp1_frac_bps"] // 10000
                    if qty > 0 and state.value(SYMBOL, qty, close) >= USDC:
                        orders.append(
                            {
                                "side": "sell",
                                "symbol": SYMBOL,
                                "qty": qty,
                                "max_slippage_bps": p["slip_bps"],
                            }
                        )
                        sold_qty += qty
                        lot.qty -= qty
                        lot.tp1_done = True
                elif lot.tp1_done and close * 10000 >= lot.price * (10000 + p["tp2_bps"]):
                    qty = lot.qty
                    if qty > 0 and (
                        state.value(SYMBOL, qty, close) >= USDC
                        or qty + sold_qty >= held_qty
                    ):
                        orders.append(
                            {
                                "side": "sell",
                                "symbol": SYMBOL,
                                "qty": qty,
                                "max_slippage_bps": p["slip_bps"],
                            }
                        )
                        sold_qty += qty
                        lot.qty = 0
            self.lots = [lot for lot in self.lots if lot.qty > 0]
            held_qty -= sold_qty
            if held_qty <= 0:
                self.peak = 0

        # 3. Entries: one tranche per batch, paced, only in an uptrend and
        #    only while the window still has room to trade out of it.
        if self.bars_seen <= p["buy_cutoff_bar"] and self._uptrend(close):
            invested = state.value(SYMBOL, held_qty)
            room = p["max_invest_bps"] * state.equity // 10000 - invested
            gap_ok = state.seq - self.last_buy_seq >= p["buy_gap_bars"]
            if room > 0 and gap_ok and state.cash >= USDC:
                size_usd = p["tranche_usd"]
                if len(self.closes) > p["dip_bars"]:
                    dip_ret_bps = (close - self.closes[-1 - p["dip_bars"]]) * 10000 // self.closes[-1 - p["dip_bars"]]
                    if dip_ret_bps <= p["dip_bps"]:
                        size_usd = p["dip_usd"]
                size = min(size_usd * USDC, room, state.cash)
                if size >= USDC:
                    orders.append(
                        {
                            "side": "buy",
                            "symbol": SYMBOL,
                            "notional_quote_units": size,
                            "max_slippage_bps": p["slip_bps"],
                        }
                    )
                    self.last_buy_seq = state.seq

        return orders


def main():
    bot = Bot(PARAMS)
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
