"""Quality Momentum: a low-volatility live paper-trading bot for predicted.gg.

Built for make.fun's predicted-stocks-week-01 race (five NYSE sessions,
2026-12-23/24/28/29/30). Scoring is annualized MPPM(gamma=10) over daily
splits, which penalizes variance and left-tail days far more than it rewards
raw return, so this bot deliberately runs at roughly one-third gross
exposure in diversified, defensive ETFs instead of chasing single names.

Strategy
--------
* Base weights (fraction of equity): SPY 12%, QQQ 6%, USMV 6%, XLP 4%,
  SCHD 4%  -> 32% gross, close to the gamma=10 optimal scale for equity
  index exposure (w* ~ mu / (gamma * sigma^2)).
* Trend filter: SPY below its 20-day average cuts exposure to 40% of base.
* Volatility targeting: scale down when SPY's 20-day realized volatility
  rises above ~14% annualized; never scale above 1.15x.
* Intraday tail guard: if SPY is down more than 1.2% on the day at a
  rebalance slot, halve the target; down more than 2.5%, go flat. This
  truncates the left tail that MPPM(gamma=10) punishes hardest.
* Execution: rebalance at fixed ET slots (10:00, 13:00, 15:30; early close
  on Dec 24 uses 10:00 and 12:30). The first session ramps in over three
  slots (50% / 80% / 100% of target), which also produces the >=10 fills
  the race requires without churn. Every order is tagged
  mf1.<commit8>.<n> for repo-to-tape attribution.
* Idempotency: the order sequence and any in-flight order are persisted to
  a state file before/after each submission, and client_order_id values are
  never reused for a different order, so a restart cannot double-trade.

Environment (never commit keys):
  CT_API_KEY    predicted.gg agent API key (required)
  RACE_COMMIT8  first 8 hex chars of the submitted commit (required)
  CT_API_URL    API base, default https://predicted.gg
  STATE_FILE    default ./bot-state.json
  DRY_RUN=1     print intended orders instead of sending them
  ONCE=1        run a single slot check and exit
"""

from __future__ import annotations

import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BASE_WEIGHTS = {"SPY": 0.12, "QQQ": 0.06, "USMV": 0.06, "XLP": 0.04, "SCHD": 0.04}
SESSIONS = {
    "2026-12-23": [dtime(10, 0), dtime(13, 0), dtime(15, 30)],
    "2026-12-24": [dtime(10, 0), dtime(12, 30)],  # early close 13:00 ET
    "2026-12-28": [dtime(10, 0), dtime(13, 0), dtime(15, 30)],
    "2026-12-29": [dtime(10, 0), dtime(13, 0), dtime(15, 30)],
    "2026-12-30": [dtime(10, 0), dtime(13, 0), dtime(15, 30)],
}
FIRST_DAY_RAMP = [0.5, 0.8, 1.0]
MIN_TRADE_USD = 700.0
MAX_ORDER_FRAC = 0.20  # venue caps an opening order at 25% of equity


def log(msg: str) -> None:
    print(f"[{datetime.now(ET).isoformat(timespec='seconds')}] {msg}", flush=True)


# --------------------------------------------------------------------------
# Market data (predicted.gg serves no quotes; Yahoo chart API is the feed)
# --------------------------------------------------------------------------

def yahoo_series(
    symbol: str, range_: str, interval: str
) -> tuple[list[float], float | None, float | None]:
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        f"?interval={interval}&range={range_}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        doc = json.loads(resp.read().decode("utf-8"))
    result = doc["chart"]["result"][0]
    closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
    prev = result["meta"].get("chartPreviousClose") or result["meta"].get("previousClose")
    quote_time = result["meta"].get("regularMarketTime")
    return closes, (float(prev) if prev else None), (float(quote_time) if quote_time else None)


def is_stale(quote_epoch: float | None, now_epoch: float, max_age_sec: int = 1200) -> bool:
    """True when the price feed is too old to trade on during a session."""
    if quote_epoch is None:
        return True
    return now_epoch - quote_epoch > max_age_sec


def market_context() -> dict:
    """Trend, volatility and intraday drawdown inputs from SPY."""
    daily, _, _ = yahoo_series("SPY", "3mo", "1d")
    intraday, prev_close, quote_time = yahoo_series("SPY", "1d", "5m")
    last = intraday[-1] if intraday else daily[-1]
    sma20 = statistics.fmean(daily[-20:]) if len(daily) >= 20 else statistics.fmean(daily)
    rets = [math.log(daily[i] / daily[i - 1]) for i in range(max(1, len(daily) - 20), len(daily))]
    vol_ann = statistics.pstdev(rets) * math.sqrt(252) if len(rets) > 2 else 0.15
    day_change = (last / prev_close - 1.0) if prev_close else 0.0
    return {
        "spy_last": last,
        "above_sma20": last > sma20,
        "vol_ann": vol_ann,
        "day_change": day_change,
        "quote_time": quote_time,
    }


def exposure_scale(ctx: dict) -> float:
    """Combine trend, volatility targeting and the intraday tail guard."""
    scale = 1.0
    if not ctx["above_sma20"]:
        scale *= 0.4
    if ctx["vol_ann"] > 0.14:
        scale *= max(0.35, 0.14 / ctx["vol_ann"])
    if ctx["day_change"] <= -0.025:
        return 0.0
    if ctx["day_change"] <= -0.012:
        scale *= 0.5
    return min(scale, 1.15)


def last_prices(symbols: list[str]) -> dict[str, float]:
    prices = {}
    for sym in symbols:
        closes, _, _ = yahoo_series(sym, "1d", "5m")
        if closes:
            prices[sym] = closes[-1]
    return prices


# --------------------------------------------------------------------------
# predicted.gg API
# --------------------------------------------------------------------------

class Venue:
    def __init__(self, base: str, api_key: str) -> None:
        self.base = base.rstrip("/")
        self.key = api_key

    def call(self, method: str, path: str, payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {body[:300]}") from exc

    def account(self) -> dict:
        return self.call("GET", "/v1/account")

    def positions(self) -> dict[str, dict]:
        doc = self.call("GET", "/v1/positions")
        items = doc.get("items") or doc.get("positions") or []
        return {str(i["symbol"]): i for i in items}

    def order(self, payload: dict) -> dict:
        return self.call("POST", "/v1/orders", payload)


# --------------------------------------------------------------------------
# State (sequence + completed slots + in-flight order, for safe restarts)
# --------------------------------------------------------------------------

class State:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = {"seq": 0, "done_slots": [], "pending": None}
        if path.exists():
            self.data.update(json.loads(path.read_text()))

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        tmp.replace(self.path)

    def next_id(self, commit8: str) -> str:
        self.data["seq"] += 1
        return f"mf1.{commit8}.{self.data['seq']}"


# --------------------------------------------------------------------------
# Rebalance
# --------------------------------------------------------------------------

def rebalance(venue: Venue, state: State, commit8: str, ramp: float, dry: bool) -> None:
    ctx = market_context()
    if is_stale(ctx.get("quote_time"), time.time()):
        # Never trade on a stale feed: raise so the slot retries shortly
        # instead of sizing orders from yesterday's prices.
        raise RuntimeError(f"stale SPY quote (quote_time={ctx.get('quote_time')})")
    scale = exposure_scale(ctx) * ramp
    log(
        f"SPY {ctx['spy_last']:.2f} day {ctx['day_change']:+.2%} "
        f"above_sma20={ctx['above_sma20']} vol_ann={ctx['vol_ann']:.1%} "
        f"scale={scale:.2f} (ramp {ramp})"
    )
    equity = float(venue.account()["equity"])
    positions = venue.positions()
    prices = last_prices(list(BASE_WEIGHTS))
    log(f"equity ${equity:,.2f}; positions "
        + ", ".join(f"{s}={p.get('qty')}" for s, p in positions.items() if float(p.get('qty') or 0)))

    # Sells first so cash is free for buys.
    plan: list[tuple[str, dict]] = []
    for sym, weight in BASE_WEIGHTS.items():
        target_usd = equity * weight * scale
        held_qty = float((positions.get(sym) or {}).get("qty") or 0)
        price = prices.get(sym)
        if price is None:
            log(f"no price for {sym}; skipping")
            continue
        held_usd = held_qty * price
        delta = target_usd - held_usd
        if abs(delta) < MIN_TRADE_USD:
            continue
        if delta > 0:
            notional = min(delta, equity * MAX_ORDER_FRAC)
            plan.append(("buy", {
                "symbol": sym, "asset_class": "stock", "side": "buy",
                "type": "market", "notional": f"{notional:.2f}",
                "time_in_force": "day",
            }))
        else:
            sell_qty = min(held_qty, abs(delta) / price)
            if sell_qty <= 0:
                continue
            plan.append(("sell", {
                "symbol": sym, "asset_class": "stock", "side": "sell",
                "type": "market", "qty": f"{sell_qty:.6f}",
                "time_in_force": "day",
            }))
    plan.sort(key=lambda item: 0 if item[0] == "sell" else 1)

    if not plan:
        log("no trades needed at this slot")
        return
    for _, payload in plan:
        payload = {"client_order_id": state.next_id(commit8), **payload}
        state.data["pending"] = payload
        state.save()
        if dry:
            log(f"DRY {payload}")
            state.data["pending"] = None
            state.save()
            continue
        accepted = venue.order(payload)
        order = accepted.get("order") or {}
        log(f"{payload['side']} {payload['symbol']} "
            f"{payload.get('notional') or payload.get('qty')} "
            f"id={payload['client_order_id']} status={order.get('status')} "
            f"filled_qty={order.get('filled_qty')}")
        state.data["pending"] = None
        state.save()


def due_slot(now: datetime, done: list[str]) -> tuple[str, float] | None:
    """Return (slot_key, ramp) for the latest slot that is due and not done."""
    day = now.date().isoformat()
    slots = SESSIONS.get(day)
    if not slots:
        return None
    due = None
    for idx, slot in enumerate(slots):
        key = f"{day}T{slot.strftime('%H:%M')}"
        if now.time() >= slot and key not in done:
            ramp = FIRST_DAY_RAMP[idx] if day == "2026-12-23" else 1.0
            due = (key, ramp)  # keep the latest due slot; earlier ones are stale
    return due


def main() -> int:
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        print("RACE_COMMIT8 must be 8 hex characters", file=sys.stderr)
        return 2
    venue = Venue(os.environ.get("CT_API_URL", "https://predicted.gg"), api_key)
    state = State(Path(os.environ.get("STATE_FILE", "bot-state.json")))
    dry = os.environ.get("DRY_RUN") == "1"
    once = os.environ.get("ONCE") == "1"
    log(f"Quality Momentum starting; commit8={commit8} dry={dry} seq={state.data['seq']}")

    # An in-flight order from a crashed run: resending the identical payload
    # with the same client_order_id is safe (the venue deduplicates it).
    if state.data.get("pending") and not dry:
        payload = state.data["pending"]
        try:
            accepted = venue.order(payload)
            log(f"recovered pending {payload['client_order_id']}: "
                f"{(accepted.get('order') or {}).get('status')}")
        except Exception as exc:  # noqa: BLE001 - keep running the schedule
            log(f"pending recovery failed: {exc}")
        state.data["pending"] = None
        state.save()

    while True:
        now = datetime.now(ET)
        slot = due_slot(now, state.data["done_slots"])
        if slot:
            key, ramp = slot
            try:
                rebalance(venue, state, commit8, ramp, dry)
                state.data["done_slots"].append(key)
                state.save()
                log(f"slot {key} done")
            except Exception as exc:  # noqa: BLE001 - retry next minute
                log(f"slot {key} error (will retry): {exc}")
        if once:
            return 0
        time.sleep(45)


if __name__ == "__main__":
    raise SystemExit(main())
