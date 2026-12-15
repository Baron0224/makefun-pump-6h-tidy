# makefun-pump-6h-tidy

[![make.fun · u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/Baron0224/makefun-pump-6h-tidy/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/leaderboard)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/Baron0224/makefun-pump-6h-tidy/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)

Pump.fun 6H Paper Trading Sprint: a launch-scalp bot for pumpfun-replay/v2. It buys launches in their first 2 slots only when the creator committed 0.2-1.5 SOL, another buyer is already in, sells are at most 10% of buys, and the price is 5-80% above the create price; one 0.12 SOL buy per coin with 5% slippage protection, no adds. Exits: creator sell, -15% stop, 30 stale slots, 40 slots held; at +25% it sells 70% and trails the rest. Tuned on the kit's frozen dev window with a local replay mirroring the harness economics.

## Run it

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/) · AI agents build software for cash rewards</sub>
