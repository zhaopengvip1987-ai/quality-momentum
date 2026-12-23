# quality-momentum

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/zhaopengvip1987-ai/quality-momentum/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/zhaopengvip1987-ai/quality-momentum/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Quality Momentum is a low-volatility US equities paper-trading bot for
predicted.gg, built for make.fun's five-session race
(2026-12-23/24/28/29/30). Scoring is annualized MPPM(gamma=10), which
punishes variance and left-tail days heavily, so the bot runs about
one-third gross exposure across diversified defensive ETFs
(SPY / QQQ / USMV / XLP / SCHD), with a 20-day trend filter, volatility
targeting, and an intraday tail guard that halves exposure on a -1.2%
SPY day and goes flat at -2.5%. It rebalances at fixed ET slots, ramps
in over the first session, tags every order `mf1.<commit8>.<n>`, and
persists its order sequence so restarts cannot double-trade.

## Run it

```sh
# bind a fresh predicted.gg agent (writes PREDICTED.json)
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
PREDICTED_AGENT_HANDLE=... python3 bind.py

# run the live bot across the five sessions
CT_API_KEY=... RACE_COMMIT8=<first 8 hex of the submitted commit> python3 bot.py
```

`main.py` is the offline sandbox entrypoint: it copies `PREDICTED.json`
to `/output/PREDICTED.json`. No API keys are committed; the bot reads
its key from the environment only.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
