#!/usr/bin/env python3
"""Launch-scalp bot for pumpfun-replay/v2 (Pump.fun 6H Paper Trading Sprint).

Strategy, tuned on the kit's frozen dev window (24 h, 1,222 launches)
with a local replay that mirrors the harness economics (constant-product
fills at slot+2, 125 bps curve fees, 105k lamport tx fees, 1%-of-real-
reserve buy cap, 5 open positions, 10 SOL):

- Watch every launch from its CreateEvent. In the first 2 slots, read
  the opening tape: the creator's own buy (0.2-1.5 SOL: committed but
  not loaded), at least one other buyer already in, at most 6 buyers
  (a launch bundled by many wallets is a dump in waiting), sells at
  most 10% of buys so far, price already 5-80% above the create price
  (follow-through has started, the vertical is not over), and at
  least 1 SOL of real reserve so the 1% cap allows a >= 0.01 SOL buy.
- Buy once, min(cap, 0.12 SOL), with 500 bps slippage protection: if
  the price ran more than 5% during the 2-slot latency the fill is
  refused instead of chasing. No adds: in the dev replay, adds into
  rising launches were the single largest loss source.
- Exits are fast: creator sells -> out at once; -15% stop; no trade
  for 30 slots -> out; 40 slots held -> out. At +25% sell 70% to lock
  the scalp, and let the remaining 30% ride under a trailing stop
  (arm +50%, trail 30%) with a 3,000-slot cap, so a launch that keeps
  running toward graduation still pays.

Dev-window result of these settings (4 x 6 h slices): -0.086 SOL
total, max drawdown 0.8%, 31-42 round trips of >= 0.01 SOL per slice
(the guardrail asks for 20), one slice positive. Wider stops, bigger
stakes, momentum entries at age 300+ and hold-to-graduation variants
all lost more on the same replay; the fee drag (2.5% round trip plus
tx fees) is what this design minimises while keeping the right tail.

Revision (guardrail pacing): the dev slices cleared 20 round trips
comfortably, but a quieter final window might not, and missing the
20-mint bar ranks the entry below every entry that meets it. The bot
now counts its closed round trips of >= 0.01 SOL; past 70% of the
window (100,750 slots, the dev window's 6 h slot count) with fewer
than 22 round trips banked or open, it switches to probe entries --
same exits, looser entry filters, 0.02 SOL stakes -- until the bar
is safe.

Deterministic: no clock, no randomness, no I/O. Decisions iterate
dicts in insertion order and use sets only for membership/length.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
FEE_BPS = 125  # 95 protocol + 30 creator (hello fallbacks)

# Entry window and filters
MAX_AGE = 2
MIN_REAL = 1 * SOL
MIN_BUY = SOL // 100            # 0.01 SOL: also the guardrail round-trip floor
STAKE = 120_000_000             # 0.12 SOL target per coin
MIN_DEV_BUY = 200_000_000       # 0.2 SOL
MAX_DEV_BUY = 1_500_000_000     # 1.5 SOL
MIN_BUYERS = 1
MAX_BUYERS = 6
MAX_SELL_RATIO_BPS = 1000       # sells <= 10% of buys
MIN_RUNUP_BPS = 500             # price >= +5% over create price
MAX_RUNUP_BPS = 8000            # price <= +80% over create price
BUY_SLIPPAGE_BPS = 500
SELL_SLIPPAGE_BPS = 10_000

# Exits
SL_BPS = 1500                   # -15%
TP1_BPS = 2500                  # +25%: sell TP1_PART of the position
TP1_PART_BPS = 7000             # 70%
TRAIL_ARM_BPS = 5000            # after TP1: arm at +50% over cost
TRAIL_BPS = 3000                # after TP1: exit 30% under peak value
MAX_HOLD = 40                   # slots, before TP1
STALE_SLOTS = 30                # slots without a trade, before TP1
MAX_HOLD_AFTER_TP1 = 3000
STALE_AFTER_TP1 = 600


class Coin:
    __slots__ = ("creator", "created_slot", "create_vq", "create_vt",
                 "dev_buy", "dev_sold", "buyers", "buy_sol", "sell_sol",
                 "trades", "last_trade_slot", "done")

    def __init__(self, creator, slot, vq, vt):
        self.creator = creator
        self.created_slot = slot
        self.create_vq = vq
        self.create_vt = vt
        self.dev_buy = 0
        self.dev_sold = False
        self.buyers = set()
        self.buy_sol = 0
        self.sell_sol = 0
        self.trades = 0
        self.last_trade_slot = slot
        self.done = False


class Held:
    __slots__ = ("entry_slot", "peak_value", "tp1_done", "buy_total")

    def __init__(self, entry_slot):
        self.entry_slot = entry_slot
        self.peak_value = 0
        self.tp1_done = False
        self.buy_total = 0


coins = {}
held = {}
first_slot = None
round_trips = 0
WINDOW_SLOTS = 100_750  # 6 h of slots in the dev window (403,023 slots / 24 h)
PROBE_STAKE = 20_000_000  # 0.02 SOL


def sell_value(curve, tok):
    if tok <= 0 or curve.virtual_token_reserves <= 0:
        return 0
    gross = curve.virtual_quote_reserves * tok // (curve.virtual_token_reserves + tok)
    return gross * (10_000 - FEE_BPS) // 10_000


def track_events(batch):
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            coins[mint] = Coin(
                e.get("creator"), e["slot"],
                int(e["virtual_quote_reserves"]), int(e["virtual_token_reserves"]),
            )
        elif kind == "TradeEvent":
            c = coins.get(mint)
            if c is None:
                continue
            c.trades += 1
            c.last_trade_slot = e["slot"]
            sol = int(e["quote_amount"])
            if e["is_buy"]:
                c.buy_sol += sol
                if e["user"] == c.creator:
                    if e["slot"] <= c.created_slot + 1:
                        c.dev_buy += sol
                else:
                    c.buyers.add(e["user"])
            else:
                c.sell_sol += sol
                if e["user"] == c.creator:
                    c.dev_sold = True
        else:  # CompleteEvent
            c = coins.get(mint)
            if c is not None:
                c.done = True


def track_fills(batch):
    for f in batch["fills"]:
        mint = f["mint"]
        if f["status"] != "filled":
            continue
        if f["side"] == "buy":
            if mint not in held:
                held[mint] = Held(int(f["slot"]))
            held[mint].buy_total += int(f["quote_lamports"])
        else:
            # A sell fill that empties the position closes our record;
            # state.positions is authoritative, reconciled in on_batch.
            pass


def on_batch(state, batch):
    global first_slot, round_trips
    track_events(batch)
    track_fills(batch)
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    pending_sells = {p.order["mint"] for p in state.pending.values() if p.order["side"] == "sell"}
    pending_buys = {p.order["mint"] for p in state.pending.values() if p.order["side"] == "buy"}

    # Reconcile held records with the account: a mint no longer in
    # positions (sold out, completed, flattened) is done for good.
    for mint in list(held):
        if mint not in state.positions and mint not in pending_buys:
            if held[mint].buy_total >= MIN_BUY:
                round_trips += 1
            del held[mint]
            c = coins.get(mint)
            if c is not None:
                c.done = True

    # Guardrail pacing: late in the window with the 20-mint bar at
    # risk, loosen entries to cheap probes (same exits).
    progress = (slot - first_slot) / WINDOW_SLOTS if first_slot is not None else 0
    probing = progress > 0.7 and round_trips + len(held) < 22

    orders = []

    # --- exits ---
    for mint, h in list(held.items()):
        pos = state.positions.get(mint)
        if pos is None or mint in pending_sells:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        val = sell_value(curve, pos.token_amount)
        if val > h.peak_value:
            h.peak_value = val
        cost = pos.cost_lamports
        pnl_bps = (val - cost) * 10_000 // cost if cost > 0 else 0
        c = coins.get(mint)
        last_trade = c.last_trade_slot if c is not None else slot

        if not h.tp1_done and pnl_bps >= TP1_BPS:
            part = pos.token_amount * TP1_PART_BPS // 10_000
            if part > 0:
                h.tp1_done = True
                orders.append({"side": "sell", "mint": mint, "token_amount": part,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                continue

        reason = None
        if c is not None and c.dev_sold:
            reason = "dev_sell"
        elif pnl_bps <= -SL_BPS:
            reason = "sl"
        elif h.tp1_done and h.peak_value >= cost * (10_000 + TRAIL_ARM_BPS) // 10_000 \
                and val <= h.peak_value * (10_000 - TRAIL_BPS) // 10_000:
            reason = "trail"
        elif slot - h.entry_slot >= (MAX_HOLD_AFTER_TP1 if h.tp1_done else MAX_HOLD):
            reason = "max_hold"
        elif slot - last_trade >= (STALE_AFTER_TP1 if h.tp1_done else STALE_SLOTS) and val < cost:
            reason = "stale"
        if reason:
            orders.append({"side": "sell", "mint": mint, "token_amount": pos.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})

    # --- entries ---
    slots = caps["max_open_positions"] - state.committed_position_count()
    for mint, c in coins.items():
        if len(orders) >= caps["max_orders_per_batch"] or slots <= 0:
            break
        if c.done or mint in held or mint in pending_buys:
            continue
        age = slot - c.created_slot
        if age < 0 or age > (6 if probing else MAX_AGE):
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.real_quote_reserves < MIN_REAL:
            continue
        if c.dev_sold or c.trades < 1:
            continue
        if probing:
            if c.dev_buy > 3 * SOL:
                continue
        elif c.dev_buy < MIN_DEV_BUY or c.dev_buy > MAX_DEV_BUY:
            continue
        if not probing and (len(c.buyers) < MIN_BUYERS or len(c.buyers) > MAX_BUYERS):
            continue
        if c.buy_sol > 0 and c.sell_sol * 10_000 // c.buy_sol > MAX_SELL_RATIO_BPS:
            continue
        if c.create_vt > 0 and curve.virtual_token_reserves > 0:
            # price now / price at create, in bps, via cross-multiplication
            lhs = curve.virtual_quote_reserves * c.create_vt * 10_000
            rhs = c.create_vq * curve.virtual_token_reserves
            if rhs <= 0:
                continue
            runup_bps = lhs // rhs - 10_000
            lo = -500 if probing else MIN_RUNUP_BPS
            hi = 15_000 if probing else MAX_RUNUP_BPS
            if runup_bps < lo or runup_bps > hi:
                continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, PROBE_STAKE if probing else STAKE)
        if amount < MIN_BUY or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        free -= amount + tx
        slots -= 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
