"""
Stock-futures paper book: NIFTY 50, long-only Donchian breakout with volume expansion
=====================================================================================
Separate from paper_trader.py (the BANKNIFTY Kronos book): own state, own logs, own cron.
Runs once a day near the close (15:25 IST) and paper-trades one lot of the stock's future.
Since Jan 1 2027 every futures position holds a REAL contract (futures_contracts.py): signals, stops and trails are judged on the
underlying equity, while P&L, margin and costs use the contract's price; it rolls ROLL_DAYS before expiry and pays for it.
Trades closed before then were priced on the equity and are left as they were. The cash ledger is shares and has no expiry.

Why this rule, and why it is a paper experiment
  Edge here means net expectancy above break-even: win% x avg win > loss% x avg loss after costs.
  Replay over 3 years of daily bars (NIFTY 50 names, 0.10% round-trip cost deducted, rules fixed
  in advance, nothing tuned) for LONG breakouts with volume: 569 trades, 43% win, avg win +8.3%,
  avg loss -4.3% (payoff 1.9, break-even win rate 34%), expectancy +1.07% per trade (~Rs7.5k per
  lot), positive in every calendar year (2023 +5.0%, 2024 +0.6%, 2025 +0.1%, 2026 +0.4%).
  The short side loses in every variant and year, so the book is long-only.
  Known weaknesses, tracked rather than assumed away: the result leans on a few big winners
  (expectancy is ~0 once the best 20 of 569 trades are removed), it fades after 2023, the
  universe is today's NIFTY 50 (survivorship), and it ran in a rising market. Kronos was tested
  as an entry filter on ~2,400 breakout days and did NOT separate better trades from worse ones,
  so it is only logged here (kronos_dir / kronos_conf on each ENTRY), never gating.

Market beta and regime (research/stk_beta_regime.py, added after "long-only is just a bull-market bet")
  Hedged against NIFTY over each holding period the long edge is about half the raw number (+0.58% vs
  +1.07% per trade, t=1.7) and it vanishes with NIFTY below its 200-day average (+0.09% raw, -0.64% hedged,
  n=147, vs +1.41% / +1.01% above it, n=422). So the capital book only opens positions while NIFTY is above
  its 200-day average (REGIME_FILTER; it is a post-hoc filter from one look, so it is one constant to revert).
  The signal book stays unfiltered so the regime split keeps accumulating forward. Every ENTRY/EXIT carries
  the NIFTY level and the beta-hedged return. The mirror trade does not rescue the short side: breakdown
  shorts lose in every year and every regime, even hedged (-1.31% raw, -0.58% hedged, 389 trades), so shorts
  run only as a SHORT SHADOW ledger (mirrored rules, no capital, no Kronos) to collect forward evidence.

Rules (research/stk_triggers.py, stk_expectancy.py; same definitions)
  Entry : price > highest high of the prior 20 completed sessions AND today's volume >= 1.5x the
          prior-20-session average. Today's volume is partial at 15:25, so it is scaled by
          LIVE_VOLUME_ADJ (approximation; the raw ratio is logged as well).
  ATR   : Wilder ATR14 including today's true range (day high/low from the quote), measured at entry.
  Exit (LONGS, since Nov 26 2026, tag kronos-fut-v1.6-trail-exit; rollback = tag kronos-fut-v1.5-risk-book):
          STOP_LOSS price <= entry - 2 x ATR14 (ATR at entry) | TRAIL_EXIT price < (highest close since entry) - 4 x ATR14
          (current ATR, today's range included) | TIME_EXIT after 365 calendar days (housekeeping backstop, not a rule).
          Why: futures_v2/research/stock_exit_lab.py and stock_exit_lab2.py (H23/H24), 14.9 years, identical entries: the old
          10-day-low channel exit closed trades at about break-even mid-trend and the 30-session cap cut winners that kept
          running (31% of trades hit it, mean +11%); the 4-ATR trail lifted a 5-slot portfolio from CAGR 12.8% / Sharpe 0.85 /
          max drawdown -34% to 18.8% / 1.07 / -27%. Volume- and profit-based exit rules added nothing on top of it.
          Caveats: today's constituents (survivorship) flatter ride-the-runner exits; the edge sits in a few large winners.
  STALE ROTATION (CAPITAL and RISK ledgers only; since Nov 26 2026, tag kronos-fut-v1.7-stale-rotation; rollback = ROTATE_STALE = False or tag kronos-fut-v1.6-trail-exit):
          when a new signal finds the capital ledger (3 slots) or the risk ledger (5 positions / gross cap) full, the weakest STALE holder is closed in THAT ledger at the
          day's price and the slot goes to the new signal. Stale = held >= 15 sessions and peak gain since entry < 1.5 entry-ATRs (never a big winner); weakest = lowest
          return since entry. The position stays open in the SIGNAL ledger and keeps running under the trail, so the signal ledger is the unrotated control and nothing is
          double counted. Why: futures_v2/research/stock_rotation_lab.py (H28): 14.9 years, 3 and 5 slots, swapping stale holders for fresh signals lifted CAGR / Sharpe
          (15.8% / 0.83 -> 19.3% / 0.95 and 18.2% / 1.03 -> 20.6% / 1.15) and the replacement beat the dropped stock over the next 20 sessions in both halves; the LOSER and
          LAGGARD variants did not pass. Caveats: survivorship, drawdown ~3 points worse, whole-life forward yield of stale holders equals a fresh signal's (Part 1).
  MARGIN-AWARE CAPITAL ACCOUNT (since Nov 30 2026, tag kronos-fut-v1.8-margin-cash): the capital ledger is run as a real Rs3.5L account. Equity = Rs3.5L + its realised
          and open P&L; margin = MARGIN_RATE (18%, SPAN + exposure: the Upstox calculator gave 17.3-22.5% on Nov 30) x notional. A new capital slot is only granted if total margin
          after it stays <= 80% of equity (MARGIN_MAX_FRAC); a stale rotation also frees margin. Nothing is force-closed: a day with equity below margin is flagged as a margin SHORTFALL
          (a real broker would square off) and counted. Why: futures_v2 H35 -- the three live capital positions needed Rs457k of margin (131% of Rs3.5L) and 12-month replays of a
          Rs3.5L account had a 10th-percentile result of about -60% even with a margin test. Positions already holding a slot are grandfathered.
  BROKER MARGIN CALL (since Dec 2 2026, BROKER_SQUAREOFF): when the capital account's equity falls below the margin required (marks at the 15:25 run), the account is squared off, largest
          margin first, until margin used <= 90% of equity. Booked in the capital ledger only; the position stays open in the signal ledger (the unrotated control). Daily-run granularity,
          no square-off fee or slippage modelled. Set BROKER_SQUAREOFF = False to go back to flagging the shortfall only.
  CASH BOOK (unleveraged): CASH_SLOTS (5) positions of CASH_WEIGHT (20%) of current equity in the CASH stock (shares, not lots), delivery costs CASH_COST_PCT (0.25% round trip),
          same signal, same stop / trail exits, stale rotation applies, no regime filter, strongest volume first. This is the form the 14-year 5 x 20% portfolio test (CAGR 19.2%, maxDD
          -33%, flattered by survivorship) actually simulated and the one a Rs3.5L account can carry without margin; --seed-cash backfills it once from the open positions.
  BASE-EXIT SHADOW: every long also carries the OLD exits (channel 10 / 30 sessions) as a no-capital paper outcome on the same
          entry, so each closed trade has a paired "what the old rules would have paid" (base_exit_* / paired_gain_pct on EXIT).
  Short shadow: the mirror, with the OLD exits (price below the prior-20-session low on 1.5x volume; stop +2 ATR; exit above
          the prior-10-session high; 30 sessions). The trail was only tested on longs, so shorts are unchanged.
  No re-entry in a stock on the day it exits. No entry when the quote is stale (holiday).

Four ledgers from one engine
  signal book  : every long signal, one lot each, uncapped, any regime. Roughly 45 signals a quarter, which
                 is what the statistics need. Reported as Rs per lot.
  capital book : the subset that fit while fewer than MAX_SLOTS (3) capital-book positions were open AND
                 NIFTY was above its 200-day average (strongest volume first). What Rs3.5L could carry.
  short shadow : the mirrored short signals, uncapped, no capital.
  risk book    : Rs30L paper capital, positions sized for equal risk (the 2-ATR stop loses RISK_PCT = 1% of capital: lots = round(1% x capital / (2 ATR x lot)), at least 1),
                 at most 5 open and gross notional <= 1.3x capital, no regime filter. Added Nov 2026 after the portfolio lab (futures_v2/research/portfolio_lab*.py): equal-risk sizing
                 was the one overlay that helped (Sharpe 0.85 -> 0.99, alpha t 1.9 -> 2.5 over 13.6 years); ranking, the 200-DMA filter and a beta-1 hedge did not. One stock-future
                 lot is ~Rs7L, so holding one lot per position at 1% risk takes ~Rs30L of capital; the Rs3.5L capital book risks ~9% of capital per position.

Usage
  python stock_book.py                    daily run (cron, 15:25 IST)
  python stock_book.py --status           positions + both ledgers (no network)
  python stock_book.py --dry-run          fetch live data, print what would happen, write nothing
  python stock_book.py --refresh-universe rebuild stock_universe.json (NIFTY 50 list + Upstox keys/lots)
  python stock_book.py --no-kronos        skip the Kronos A/B read on new entries

Roll back: delete the cron line; the BANKNIFTY book does not depend on this module.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import logging
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(__file__))
import futures_contracts as fc

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("stock_book")

IST = timezone(timedelta(hours=5, minutes=30))
HERE = Path(__file__).parent
UNIVERSE_FILE = HERE / "stock_universe.json"
STATE_FILE    = HERE / "stock_state.json"
TRADES_LOG    = HERE / "stock_trades.jsonl"
SIGNALS_LOG   = HERE / "stock_signals.jsonl"
ACCOUNT_LOG   = HERE / "stock_account.jsonl"
BOOKS         = ("signal", "capital", "short_shadow", "risk", "base_shadow", "cash", "short_account")

# Retired by the user on 1 Jan 2027: the cash and risk ledgers take no NEW positions (their history stays). The tests switch them back on.
CASH_ON = RISK_ON = False
# Later that day the short side came back as an account with money behind it, run like the capital account: own cash, slots, margin limit, square-off.
SHORTS_ON     = True
SHORT_CAPITAL = 350_000
SHORT_SLOTS   = 3
CHANNEL_IN, CHANNEL_OUT = 20, 10      # Donchian entry window; exit window of the OLD (base / short-shadow) rules (completed sessions)
VOL_AVG, VOL_MULT       = 20, 1.5     # volume expansion vs prior-20-session average
ATR_N, STOP_ATR         = 14, 2.0     # initial stop = 2 ATR from entry
MAX_HOLD                = 30          # sessions: OLD (base / short-shadow) time exit
TRAIL_ATR               = 4.0         # LONG exit: price < highest close since entry - 4 x current ATR14
BACKSTOP_DAYS           = 365         # LONG housekeeping backstop (calendar days since entry); never expected to fire
ROTATE_STALE            = True        # when a new signal finds the capital (3) or risk (5) ledger full, free a slot from the weakest STALE holder. Revert: False
STALE_MIN_HELD          = 15          # sessions held (incl. today) before a position can be called stale
STALE_PEAK_ATR          = 1.5         # stale = peak gain since entry still below this many entry-ATRs
CAPITAL_ACCOUNT         = 350_000     # the capital ledger run as a REAL account: equity = this + its realised + open P&L (Nov 30 2026)
MARGIN_RATE             = 0.18        # FALLBACK only: each run now asks the broker's margin calculator per name (load_margin_rates); Nov 30 rates were 17.3-22.5%
MARGIN_MAX_FRAC         = 0.80        # a new capital-ledger position only if total margin after it <= 80% of the account's equity
BROKER_SQUAREOFF        = True        # behave like a real broker (Dec 2 2026): equity below the margin required = margin call, positions are squared off until margin <= SQUAREOFF_TARGET x equity. Revert: False
SQUAREOFF_TARGET        = 0.90        # largest-margin position first (fewest closures); the position stays open in the signal ledger, like a rotation
CASH_CAPITAL            = 350_000     # the unleveraged cash-equity ledger (what the 14-year 5 x 20% portfolio test actually modelled)
CASH_SLOTS              = 5
CASH_WEIGHT             = 0.20        # of current equity per position
CASH_COST_PCT           = 0.0025      # delivery round trip: STT 0.1% each way, stamp duty, exchange and DP charges (approximation)
COST_PCT                = 0.0010      # round trip, deducted at exit
MAX_SLOTS               = 3           # capital-book concurrency (Rs3.5L of margin)
LIVE_VOLUME_ADJ         = 1.03        # 15:25 volume is ~97% of the day: approximation
REGIME_FILTER           = True        # capital slots only while NIFTY > its 200-day average
HEDGE_COST_PCT          = 0.0003      # NIFTY-futures hedge round trip, for the hedged-return column
RISK_CAPITAL            = 3_000_000   # Rs30L paper capital for the risk book
RISK_PCT                = 0.01        # capital lost if the 2-ATR stop is hit
RISK_MAX_POS            = 5
RISK_MAX_GROSS          = 1.30        # of RISK_CAPITAL
CONTEXT_BARS            = 150
_BASE                   = "https://api.upstox.com/v2"


@dataclass
class StockPos:
    symbol: str
    entry_date: str
    entry_price: float
    atr: float
    lot: int
    slot: bool                         # True = also in the capital book
    volx: float = 0.0
    kronos_dir: Optional[str] = None
    kronos_conf: Optional[float] = None
    side: int = 1                      # +1 long, -1 short shadow
    nifty_entry: Optional[float] = None
    regime_above200: Optional[bool] = None
    risk_lots: int = 0                 # > 0 = also in the risk book, this many lots
    hwm: Optional[float] = None        # highest close / last price since entry (longs; the trail anchors on it)
    base_exit_date: Optional[str] = None     # when the OLD exits (channel 10 / 30 sessions / stop) first fired on this position
    base_exit_price: Optional[float] = None
    base_exit_reason: Optional[str] = None
    capital_rotated_date: Optional[str] = None   # stale rotation: when this position left the CAPITAL ledger (it stays in the signal ledger)
    risk_rotated_date: Optional[str] = None      # ... and the RISK ledger
    cash_shares: int = 0                         # > 0 = also in the unleveraged CASH ledger, this many shares (priced on the cash stock)
    cash_rotated_date: Optional[str] = None      # ... and when it left the CASH ledger through stale rotation
    contract: Optional[dict] = None              # the futures contract held: {key, symbol, expiry, lot} (None: priced on the cash stock)
    fut_entry: Optional[float] = None            # entry price of the CURRENT contract leg
    fut_last: Optional[float] = None             # last seen price of that contract
    carry_gross: float = 0.0                     # one lot: P&L of legs already closed by rolls (and the cash move before a contract was assigned)
    carry_cost: float = 0.0                      # one lot: their round-trip costs
    entry_notional: Optional[float] = None       # notional at entry, the base for % returns
    rolls: int = 0
    base_exit_net: Optional[float] = None        # one lot: the trade's net P&L when the OLD exits first fired


def _empty_stats() -> dict:
    return {"n": 0, "wins": 0, "pnl_inr": 0.0, "cost_inr": 0.0, "sum_ret_pct": 0.0, "sum_hedged_pct": 0.0, "rotated": 0}


def _load_state() -> dict:
    st = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    st.setdefault("positions", {})
    st.setdefault("shorts", {})
    st.setdefault("capital_own", {})
    st.setdefault("stats", {})
    for k in BOOKS:
        st["stats"].setdefault(k, _empty_stats())
        for f, v in _empty_stats().items():
            st["stats"][k].setdefault(f, v)
    return st


def _save_state(st: dict):
    STATE_FILE.write_text(json.dumps(st, indent=2))


def _append(path: Path, record: dict):
    with open(path, "a") as f:
        f.write(json.dumps(record) + "\n")


def _load_universe() -> list[dict]:
    return json.loads(UNIVERSE_FILE.read_text())


# ── Pure rule functions (no network; the replay and the tests call these) ─────

def _atr(d: pd.DataFrame) -> float:
    h, l, c = d["high"], d["low"], d["close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return float(tr.ewm(alpha=1 / ATR_N, adjust=False).mean().iloc[-1])


def evaluate_entry(df: pd.DataFrame, px: float, vol_today: float, vol_adj: float = LIVE_VOLUME_ADJ,
                   day_high: Optional[float] = None, day_low: Optional[float] = None, side: int = 1) -> dict:
    """df = complete daily bars through the last closed session (columns datetime/open/high/low/close/volume).
    day_high / day_low (today's range so far) put today's true range into the ATR, as the research did."""
    d = df.tail(CONTEXT_BARS)
    hi_in = float(d["high"].tail(CHANNEL_IN).max())
    lo_in = float(d["low"].tail(CHANNEL_IN).min())
    avg_vol = float(d["volume"].tail(VOL_AVG).mean())
    volx_raw = (vol_today / avg_vol) if avg_vol > 0 else 0.0
    volx = volx_raw * vol_adj
    broke = (px > hi_in) if side == 1 else (px < lo_in)
    sig = bool(broke and volx >= VOL_MULT and len(d) >= CHANNEL_IN)
    atr = None
    if sig:
        if day_high is not None and day_low is not None:
            today_bar = pd.DataFrame([{"datetime": pd.NaT, "open": px, "high": max(day_high, px), "low": min(day_low, px),
                                       "close": px, "volume": vol_today}])
            atr = _atr(pd.concat([d, today_bar], ignore_index=True))
        else:
            atr = _atr(d)
    return {"signal": sig, "hi_in": hi_in, "lo_in": lo_in, "volx": volx, "volx_raw": volx_raw, "atr": atr}


def check_exit_base(pos: StockPos, df: pd.DataFrame, px: float) -> Optional[str]:
    """The OLD exits (until Nov 26 2026 for longs; still the rule for the short shadow): stop, 10-session channel, 30 sessions."""
    d = df.tail(CONTEXT_BARS)
    if pos.side * (px - pos.entry_price) <= -STOP_ATR * pos.atr:
        return "STOP_LOSS"
    if pos.side == 1 and px < float(d["low"].tail(CHANNEL_OUT).min()):
        return "CHANNEL_EXIT"
    if pos.side == -1 and px > float(d["high"].tail(CHANNEL_OUT).max()):
        return "CHANNEL_EXIT"
    held = int((df["datetime"].dt.normalize() > pd.Timestamp(pos.entry_date)).sum()) + 1   # sessions incl. today
    if held >= MAX_HOLD:
        return "TIME_EXIT"
    return None


def _atr_now(df: pd.DataFrame, px: float, day_high: Optional[float] = None, day_low: Optional[float] = None) -> float:
    """Current ATR14, with today's range (quote high / low) included when available, as at entry."""
    d = df.tail(CONTEXT_BARS)
    if day_high is not None and day_low is not None:
        today_bar = pd.DataFrame([{"datetime": pd.NaT, "open": px, "high": max(day_high, px), "low": min(day_low, px), "close": px, "volume": 0.0}])
        return _atr(pd.concat([d, today_bar], ignore_index=True))
    return _atr(d)


def _hwm(pos: StockPos, df: pd.DataFrame, px: float) -> float:
    """Highest close since entry: the stored high-water mark, the entry price, every completed close after the entry date, and today's price."""
    h = max(pos.hwm if pos.hwm is not None else pos.entry_price, pos.entry_price, px)
    after = df[df["datetime"].dt.normalize() > pd.Timestamp(pos.entry_date)]
    if len(after):
        h = max(h, float(after["close"].max()))
    return float(h)


def check_exit(pos: StockPos, df: pd.DataFrame, px: float, day_high: Optional[float] = None, day_low: Optional[float] = None) -> Optional[str]:
    """Longs: stop at 2 ATR (entry ATR), then the 4-ATR trail below the highest close since entry, then the 365-day backstop.
    The short shadow keeps the old mirrored rules (the trail was only tested on longs)."""
    if pos.side != 1:
        return check_exit_base(pos, df, px)
    if px - pos.entry_price <= -STOP_ATR * pos.atr:
        return "STOP_LOSS"
    if px < _hwm(pos, df, px) - TRAIL_ATR * _atr_now(df, px, day_high, day_low):
        return "TRAIL_EXIT"
    today = datetime.now(IST).date() if df.empty else df["datetime"].iloc[-1].date() + timedelta(days=1)
    if (today - pd.Timestamp(pos.entry_date).date()).days >= BACKSTOP_DAYS:
        return "TIME_EXIT"
    return None


def _stale_victim(positions: dict, data: dict, today: str, ledger: str) -> Optional[str]:
    """The weakest STALE long in `ledger` ('capital' or 'risk'), or None.  Stale = held >= STALE_MIN_HELD sessions and the peak gain since entry
    still below STALE_PEAK_ATR entry-ATRs (never a big winner).  Weakest = lowest return since entry.  Positions opened today, or without a quote today, never qualify."""
    best = None
    for sym, p in positions.items():
        if ledger == "capital" and not p.get("slot"):
            continue
        if ledger == "risk" and p.get("risk_lots", 0) <= 0:
            continue
        if ledger == "cash" and p.get("cash_shares", 0) <= 0:
            continue
        d = data.get(sym)
        if d is None or p["entry_date"] == today or p.get("side", 1) != 1:
            continue
        held = int((d["df"]["datetime"].dt.normalize() > pd.Timestamp(p["entry_date"])).sum()) + 1
        if held < STALE_MIN_HELD:
            continue
        if (p.get("hwm") or p["entry_price"]) - p["entry_price"] >= STALE_PEAK_ATR * p["atr"]:
            continue
        ret = d["px"] / p["entry_price"] - 1
        if best is None or ret < best[0]:
            best = (ret, sym)
    return best[1] if best else None


def _rotate_out(st: dict, sym: str, ledger: str, px: float, today: str, nifty_now: Optional[float], replaced_by: str,
                write_logs: bool, events: list, event: str = "ROTATE_OUT", prices: Optional[dict] = None) -> None:
    """Close the position in ONE ledger ('capital' or 'risk') at today's price to free its slot for `replaced_by`.  The position stays open in the signal ledger
    (the unrotated control) and keeps running under the trail; the ledger's P&L is booked here, so its later exit must not book it again (slot / risk_lots are cleared)."""
    own = st.get("capital_own") or {}
    mine = ledger == "capital" and sym in own                # the capital account's own record (the signal ledger held the name already)
    p = own[sym] if mine else st["positions"][sym]; pos = StockPos(**p)
    if ledger == "cash":                                     # cash ledger: shares of the cash stock, delivery costs
        qty, mult, cpct = pos.cash_shares, 1, CASH_COST_PCT
    else:                                                    # futures ledgers: one lot (x risk lots for the risk ledger)
        qty, mult, cpct = pos.lot, (pos.risk_lots if ledger == "risk" else 1), COST_PCT
    fut_px = None
    if ledger == "cash":
        gross = (px - pos.entry_price) * qty; cost = cpct * pos.entry_price * qty; net = gross - cost
        ret_pct = ((px - pos.entry_price) / pos.entry_price - cpct) * 100
    else:                                                    # futures ledgers are priced on the contract held; one lot here, `mult` scales it
        fut_px = fc.price_of(p, prices, px)
        gross, cost, net = fc.close_out(p, fut_px, 1, cpct * fc.leg_entry(p) * pos.lot)
        ret_pct = net / fc.notional(p) * 100
    nret = ((nifty_now / pos.nifty_entry - 1) * 100) if (nifty_now and pos.nifty_entry) else None
    hedged = (ret_pct - nret - HEDGE_COST_PCT * 100) if nret is not None else None
    s_ = st["stats"][ledger]
    s_["n"] += 1; s_["wins"] += 1 if net > 0 else 0
    s_["pnl_inr"] += net * mult; s_["cost_inr"] += cost * mult; s_["sum_ret_pct"] += ret_pct
    s_["sum_hedged_pct"] += hedged if hedged is not None else 0.0
    if event == "ROTATE_OUT":
        s_["rotated"] = s_.get("rotated", 0) + 1
    elif event == "USER_CLOSE":
        s_["user_closed"] = s_.get("user_closed", 0) + 1
    else:
        s_["squared_off"] = s_.get("squared_off", 0) + 1
    if mine:
        del own[sym]                                         # nothing else holds this record
    elif ledger == "capital":
        p["slot"] = False; p["capital_rotated_date"] = today
    elif ledger == "cash":
        p["cash_shares"] = 0; p["cash_rotated_date"] = today
    else:
        p["risk_lots"] = 0; p["risk_rotated_date"] = today
    held = int(max(0, (pd.Timestamp(today) - pd.Timestamp(pos.entry_date)).days))
    rec = {"event": event, "book": ledger, "symbol": sym, "direction": "LONG", "entry_date": pos.entry_date, "entry_price": pos.entry_price,
           "rotate_date": today, "rotate_price": px, "fut_price": fut_px, "contract": (pos.contract or {}).get("symbol"), "replaced_by": replaced_by, "calendar_days_held": held, "ret_pct": ret_pct, "pnl_inr": net,
           "pnl_ledger_inr": net * mult, "lots": mult, "qty": qty, "hedged_ret_pct": hedged, "peak_ret_pct": ((p.get("hwm") or pos.entry_price) / pos.entry_price - 1) * 100,
           "still_open_in_signal_ledger": sym in st["positions"]}
    events.append(rec)
    if write_logs:
        _append(TRADES_LOG, rec)
    log.info("[%s] %s of the %s ledger @ %.2f (%+.2f%%, %d calendar days) -- %s; stays in the signal ledger", sym,
             {"ROTATE_OUT": "ROTATE OUT", "USER_CLOSE": "CLOSED BY THE USER"}.get(event, "MARGIN SQUARE-OFF"), ledger, px, ret_pct, held, replaced_by)


def _mrate(data: dict, sym: str) -> float:
    """The broker's margin as a share of notional for this name today (Upstox calculator, fetched each run), MARGIN_RATE when unavailable."""
    d = data.get(sym)
    r = d.get("margin_rate") if d else None
    return float(r) if r else MARGIN_RATE


def _mark(data: dict, sym: str, p: dict) -> float:
    d = data.get(sym)
    return d["px"] if d is not None else p["entry_price"]


def _fut(data: dict, sym: str, p: dict) -> float:
    """Today's mark of a futures position: its contract's price (the cash price for a position with no contract)."""
    d = data.get(sym)
    return fc.price_of(p, d.get("fut") if d else None, d["px"] if d else None)


def _contract_event(event: str, sym: str, book: str, p: dict, today: str, write_logs: bool, events: list, **extra) -> None:
    rec = {"event": event, "book": book, "symbol": sym, "date": today, "contract": p["contract"]["symbol"], "expiry": p["contract"]["expiry"],
           "fut_price": p["fut_entry"], "lot": p["lot"], "carry_gross_inr": p.get("carry_gross", 0.0), "carry_cost_inr": p.get("carry_cost", 0.0), **extra}
    events.append(rec)
    if write_logs:
        _append(TRADES_LOG, rec)


def _assign_contract(p: dict, d: dict, side: int, today: str, sym: str, book: str, write_logs: bool, events: list) -> None:
    """A position opened before contracts were simulated is moved onto one at today's price."""
    c = d.get("new")
    fpx = (d.get("fut") or {}).get(c["key"]) if c else None
    if p.get("contract") or not fpx:
        return
    fc.assign(p, c, fpx, d["px"], side)
    _contract_event("CONTRACT_ASSIGNED", sym, book, p, today, write_logs, events, cash_price=d["px"])
    log.info("[%s] CONTRACT %s assigned @ %.2f (cash %.2f, carried INR %+.0f)", sym, c["symbol"], fpx, d["px"], p["carry_gross"])


def _roll_if_due(p: dict, d: dict, side: int, today: str, sym: str, book: str, write_logs: bool, events: list) -> None:
    c = p.get("contract")
    if not c or not fc.due_to_roll(c, today):
        return
    nxt = d.get("new"); prices = d.get("fut") or {}
    new_px = prices.get(nxt["key"]) if nxt else None
    old_px = prices.get(c["key"]) or p.get("fut_last")
    if not new_px or not old_px or nxt["key"] == c["key"]:
        log.warning("[%s] ROLL DUE (%s expires %s) but no price for the next contract -- will retry next run", sym, c["symbol"], c["expiry"])
        return
    leg_cost = COST_PCT * fc.leg_entry(p) * p["lot"]
    leg_net = fc.roll(p, old_px, nxt, new_px, side, leg_cost)
    _contract_event("ROLL", sym, book, p, today, write_logs, events, from_contract=c["symbol"], from_price=old_px, leg_net_inr=leg_net)
    log.info("[%s] ROLL %s @ %.2f -> %s @ %.2f (closed leg INR %+.0f net of cost)", sym, c["symbol"], old_px, nxt["symbol"], new_px, leg_net)


def _capital_holdings(st: dict) -> dict:
    """{symbol: position} the capital account holds: the signal-ledger records it shares (slot=True: both made the identical trade) plus its own
    records, for names the signal ledger already held when the capital account bought them."""
    out = {s: p for s, p in st["positions"].items() if p.get("slot")}
    out.update(st.get("capital_own") or {})
    return out


def _capital_account(st: dict, data: dict) -> tuple:
    """(equity, margin used) of the capital ledger run as a real CAPITAL_ACCOUNT: equity = account + realised ledger P&L + open P&L marked at today's price;
    margin = MARGIN_RATE x the notional of the positions holding a capital slot."""
    eq = CAPITAL_ACCOUNT + st["stats"]["capital"]["pnl_inr"]; margin = 0.0
    for sym, p in _capital_holdings(st).items():
        px = _fut(data, sym, p); eq += fc.open_gross(p, px); margin += _mrate(data, sym) * px * p["lot"]
    return eq, margin


def _short_account(st: dict, data: dict) -> tuple:
    """(equity, margin used) of the short account: SHORT_CAPITAL + realised + open P&L; every position in st["shorts"] belongs to it."""
    eq = SHORT_CAPITAL + st["stats"]["short_account"]["pnl_inr"]; margin = 0.0
    for sym, p in st["shorts"].items():
        px = _fut(data, sym, p); eq += fc.open_gross(p, px, -1); margin += _mrate(data, sym) * px * p["lot"]
    return eq, margin


def _square_off_short(st: dict, sym: str, d: dict, today: str, nifty_now: Optional[float], write_logs: bool, events: list) -> None:
    """A margin call closes a short: booked in the short account like any other exit."""
    p = st["shorts"][sym]; pos = StockPos(**p)
    fut_px = fc.price_of(p, d.get("fut"), d["px"])
    gross, cost, net = fc.close_out(p, fut_px, -1, COST_PCT * fc.leg_entry(p) * pos.lot)
    ret_pct = net / fc.notional(p) * 100
    nret = ((nifty_now / pos.nifty_entry - 1) * 100) if (nifty_now and pos.nifty_entry) else None
    hedged = (ret_pct + nret - HEDGE_COST_PCT * 100) if nret is not None else None
    s_ = st["stats"]["short_account"]
    s_["n"] += 1; s_["wins"] += 1 if net > 0 else 0
    s_["pnl_inr"] += net; s_["cost_inr"] += cost; s_["sum_ret_pct"] += ret_pct; s_["sum_hedged_pct"] += hedged if hedged is not None else 0.0
    s_["squared_off"] = s_.get("squared_off", 0) + 1
    rec = {"event": "EXIT", "book": "short_account", "symbol": sym, "direction": "SHORT", "entry_date": pos.entry_date, "entry_price": pos.entry_price,
           "exit_date": today, "exit_price": d["px"], "exit_reason": "MARGIN_SQUAREOFF", "lot": pos.lot, "slot": True, "pnl_gross_inr": gross, "cost_inr": cost,
           "pnl_inr": net, "ret_pct": ret_pct, "nifty_entry": pos.nifty_entry, "nifty_exit": nifty_now, "nifty_ret_pct": nret, "hedged_ret_pct": hedged,
           "contract": (pos.contract or {}).get("symbol"), "fut_entry": pos.fut_entry, "fut_exit": fut_px if pos.contract else None, "rolls": pos.rolls}
    events.append(rec)
    if write_logs:
        _append(TRADES_LOG, rec)
    del st["shorts"][sym]
    log.warning("[%s] SHORT squared off by a margin call @ %.2f, net INR %+.0f", sym, fut_px, net)


def _risk_account(st: dict, data: dict) -> tuple:
    eq = RISK_CAPITAL + st["stats"]["risk"]["pnl_inr"]; margin = 0.0
    for sym, p in st["positions"].items():
        if p.get("risk_lots", 0) > 0:
            px = _fut(data, sym, p); q = p["risk_lots"] * p["lot"]; eq += fc.open_gross(p, px) * p["risk_lots"]; margin += _mrate(data, sym) * px * q
    return eq, margin


def _cash_account(st: dict, data: dict) -> dict:
    """The unleveraged cash ledger: equity (cash + shares at today's price), cost basis invested, free cash and the number of positions."""
    held = [(s, p) for s, p in st["positions"].items() if p.get("cash_shares", 0) > 0]
    realised = st["stats"]["cash"]["pnl_inr"]
    invested = sum(p["cash_shares"] * p["entry_price"] for s, p in held)
    unreal = sum(p["cash_shares"] * (_mark(data, s, p) - p["entry_price"]) for s, p in held)
    return {"n": len(held), "equity": CASH_CAPITAL + realised + unreal, "invested": invested, "free": CASH_CAPITAL + realised - invested}


def _cash_shares_for(acct: dict, px: float) -> int:
    """Shares to buy: CASH_WEIGHT of equity, never more than the free cash."""
    return int(min(CASH_WEIGHT * acct["equity"], acct["free"]) // px) if px > 0 else 0


def seed_cash_ledger(st: dict, entries: list) -> int:
    """One-time backfill of the cash ledger from the ENTRY records of positions that are still open (nothing has closed yet): each entry date's signals are taken
    strongest volume first at 20% of the account, up to CASH_SLOTS, at their recorded entry prices (equity approximated by CASH_CAPITAL, no marks).  Returns the number seeded, -1 if trades have closed."""
    if st["stats"]["signal"]["n"] > 0 or st["stats"]["cash"]["n"] > 0:
        return -1
    by_date = {}
    for e in entries:
        p = st["positions"].get(e.get("symbol"))
        if e.get("event") == "ENTRY" and e.get("book") == "long" and p is not None and p["entry_date"] == e["entry_date"]:
            by_date.setdefault(e["entry_date"], []).append(e)
    n = 0
    for dte in sorted(by_date):
        for e in sorted(by_date[dte], key=lambda r: -float(r.get("volx", 0))):
            p = st["positions"][e["symbol"]]
            if p.get("cash_shares", 0) > 0:
                continue
            held = [q for q in st["positions"].values() if q.get("cash_shares", 0) > 0]
            equity = CASH_CAPITAL + st["stats"]["cash"]["pnl_inr"]; free = equity - sum(q["cash_shares"] * q["entry_price"] for q in held)
            shares = int(min(CASH_WEIGHT * equity, free) // p["entry_price"])
            if len(held) < CASH_SLOTS and shares >= 1:
                p["cash_shares"] = shares; n += 1
    return n


def run_day(st: dict, universe: list[dict], data: dict, today: str, vol_adj: float = LIVE_VOLUME_ADJ,
            kronos_fn=None, write_logs: bool = True, regime: Optional[dict] = None) -> list[dict]:
    """One daily run on already-fetched data: data[symbol] = {"df", "px", "vol", "high", "low"}.
    regime = {"nifty": level, "sma200": avg, "above200": bool} or None (unknown: capital slots not filtered).
    Mutates `st`; returns the events."""
    events: list[dict] = []
    lots = {u["symbol"]: u["lot"] for u in universe}
    nifty_now = regime["nifty"] if regime else None
    above200 = regime["above200"] if regime else None
    st.setdefault("capital_own", {})
    sides = ((1, st["positions"], "long"), (1, st["capital_own"], "capital"), (-1, st["shorts"], "short_account"))

    # PASS 1: exits (signal ledger, the capital account's own records, the short account)
    exited = {"long": set(), "capital": set(), "short_account": set()}
    for side, book, bname in sides:
        for sym in list(book.keys()):
            d = data.get(sym)
            if d is None:
                continue
            if book[sym]["entry_date"] != today:
                _assign_contract(book[sym], d, side, today, sym, bname, write_logs, events)
            pos = StockPos(**book[sym])
            if pos.entry_date == today:
                continue
            if pos.contract and (d.get("fut") or {}).get(pos.contract["key"]):
                book[sym]["fut_last"] = pos.fut_last = d["fut"][pos.contract["key"]]
            reason = check_exit(pos, d["df"], d["px"], d.get("high"), d.get("low"))
            base_reason = None
            if side == 1:
                book[sym]["hwm"] = _hwm(pos, d["df"], d["px"])                      # persist the high-water mark every run
                if pos.base_exit_date is None and bname == "long":
                    base_reason = check_exit_base(pos, d["df"], d["px"])           # what the OLD exits would do on this position
                    if base_reason and not reason:                                  # old rules would be out, the trail holds: record the paper exit
                        bn = fc.close_out(book[sym], _fut(data, sym, book[sym]), 1, COST_PCT * fc.leg_entry(book[sym]) * pos.lot)[2]
                        book[sym].update(base_exit_date=today, base_exit_price=d["px"], base_exit_reason=base_reason, base_exit_net=bn)
                        brec = {"event": "BASE_SHADOW", "book": "base_shadow", "symbol": sym, "direction": "LONG", "entry_date": pos.entry_date,
                                "entry_price": pos.entry_price, "base_exit_date": today, "base_exit_price": d["px"], "base_exit_reason": base_reason,
                                "base_ret_pct": bn / fc.notional(book[sym]) * 100, "base_pnl_inr": bn,
                                "live_exit_rule_still_holding": True}
                        events.append(brec)
                        if write_logs:
                            _append(TRADES_LOG, brec)
                        log.info("[%s] BASE SHADOW: old exits would close LONG @ %.2f (%s, %+.2f%%); the 4-ATR trail still holds", sym, d["px"], base_reason, brec["base_ret_pct"])
            if not reason:
                _roll_if_due(book[sym], d, side, today, sym, bname, write_logs, events)
                continue
            fut_px = _fut(data, sym, book[sym])
            if pos.contract and pos.contract["key"] not in (d.get("fut") or {}):
                log.warning("[%s] no quote for %s today: exit booked at its last seen price %.2f", sym, pos.contract["symbol"], fut_px)
            gross, cost, net = fc.close_out(book[sym], fut_px, side, COST_PCT * fc.leg_entry(book[sym]) * pos.lot)
            base_notional = fc.notional(book[sym])
            ret_pct = net / base_notional * 100
            nret = ((nifty_now / pos.nifty_entry - 1) * 100) if (nifty_now and pos.nifty_entry) else None
            hedged = (ret_pct - side * nret - HEDGE_COST_PCT * 100) if nret is not None else None
            base = None
            if bname == "long":                                                     # paired outcome of the OLD exits on this same entry
                if pos.base_exit_date is not None:
                    bdate, bpx, breason = pos.base_exit_date, pos.base_exit_price, pos.base_exit_reason
                elif base_reason:
                    bdate, bpx, breason = today, d["px"], base_reason                  # old and new rules both fire today
                else:
                    bdate, bpx, breason = today, d["px"], "LIVE_FIRST"                 # old rules were still holding: same exit
                if pos.base_exit_date is None:
                    bnet = net                                                          # both exits are today's
                elif pos.base_exit_net is not None:
                    bnet = pos.base_exit_net
                else:                                                                   # recorded before contracts: priced on the cash stock
                    bnet = (bpx - pos.entry_price) * pos.lot - COST_PCT * pos.entry_price * pos.lot
                bret = bnet / base_notional * 100
                bs = st["stats"]["base_shadow"]
                bs["n"] += 1; bs["wins"] += 1 if bnet > 0 else 0
                bs["pnl_inr"] += bnet; bs["cost_inr"] += cost; bs["sum_ret_pct"] += bret
                base = {"base_exit_date": bdate, "base_exit_price": bpx, "base_exit_reason": breason, "base_ret_pct": bret,
                        "base_pnl_inr": bnet, "paired_gain_pct": ret_pct - bret, "paired_gain_inr": net - bnet,
                        "hwm": book[sym]["hwm"], "peak_ret_pct": (book[sym]["hwm"] / pos.entry_price - 1) * 100}
            for bk in (("signal",) + (("capital",) if pos.slot else ())) if bname == "long" else (bname,):
                s_ = st["stats"][bk]
                s_["n"] += 1; s_["wins"] += 1 if net > 0 else 0
                s_["pnl_inr"] += net; s_["cost_inr"] += cost; s_["sum_ret_pct"] += ret_pct
                s_["sum_hedged_pct"] += hedged if hedged is not None else 0.0
            if side == 1 and pos.risk_lots > 0:
                s_ = st["stats"]["risk"]
                s_["n"] += 1; s_["wins"] += 1 if net > 0 else 0
                s_["pnl_inr"] += net * pos.risk_lots; s_["cost_inr"] += cost * pos.risk_lots; s_["sum_ret_pct"] += ret_pct
                s_["sum_hedged_pct"] += hedged if hedged is not None else 0.0
            cash_net = 0.0
            if side == 1 and pos.cash_shares > 0:                                   # unleveraged cash ledger: shares of the cash stock, delivery costs
                cash_net = (d["px"] - pos.entry_price) * pos.cash_shares - CASH_COST_PCT * pos.entry_price * pos.cash_shares
                cret = ((d["px"] - pos.entry_price) / pos.entry_price - CASH_COST_PCT) * 100
                s_ = st["stats"]["cash"]
                s_["n"] += 1; s_["wins"] += 1 if cash_net > 0 else 0
                s_["pnl_inr"] += cash_net; s_["cost_inr"] += CASH_COST_PCT * pos.entry_price * pos.cash_shares; s_["sum_ret_pct"] += cret
                s_["sum_hedged_pct"] += (cret - nret - HEDGE_COST_PCT * 100) if nret is not None else 0.0
            rec = {"event": "EXIT", "book": bname, "symbol": sym, "direction": "LONG" if side == 1 else "SHORT",
                   "entry_date": pos.entry_date, "entry_price": pos.entry_price, "exit_date": today, "exit_price": d["px"],
                   "exit_reason": reason, "lot": pos.lot, "slot": pos.slot, "pnl_gross_inr": gross, "cost_inr": cost,
                   "pnl_inr": net, "ret_pct": ret_pct, "nifty_entry": pos.nifty_entry, "nifty_exit": nifty_now,
                   "nifty_ret_pct": nret, "hedged_ret_pct": hedged, "regime_above200": pos.regime_above200,
                   "volx": pos.volx, "kronos_dir": pos.kronos_dir, "kronos_conf": pos.kronos_conf,
                   "contract": (pos.contract or {}).get("symbol"), "fut_entry": pos.fut_entry, "fut_exit": fut_px if pos.contract else None,
                   "rolls": pos.rolls, "carry_gross_inr": pos.carry_gross, "carry_cost_inr": pos.carry_cost,
                   "risk_lots": pos.risk_lots, "pnl_risk_inr": net * pos.risk_lots,
                   "capital_rotated_date": pos.capital_rotated_date, "risk_rotated_date": pos.risk_rotated_date,
                   "cash_shares": pos.cash_shares, "pnl_cash_inr": cash_net, "cash_rotated_date": pos.cash_rotated_date}
            if base:
                rec.update(base)
            events.append(rec)
            if write_logs:
                _append(TRADES_LOG, rec)
            log.info("[%s] %sEXIT %s @ %.2f  %s  net INR %+.0f (%+.2f%%, hedged %s)  slot=%s  [held from %s]",
                     sym, {"capital": "CAPITAL ", "short_account": "SHORT "}.get(bname, ""), rec["direction"], d["px"], reason, net, ret_pct,
                     f"{hedged:+.2f}%" if hedged is not None else "n/a", pos.slot, pos.entry_date)
            del book[sym]
            exited[bname].add(sym)
            if bname == "long" and pos.slot:
                exited["capital"].add(sym)

    # MARGIN CALL (behave like a real broker): the Rs3.5L capital account is marked at today's prices; equity below the margin required = square off,
    # largest margin first, until margin used <= SQUAREOFF_TARGET x equity.  The position leaves the CAPITAL ledger only (it stays in the signal ledger).
    if BROKER_SQUAREOFF:
        ceq, cmg = _capital_account(st, data)
        if ceq < cmg:
            cs = st["stats"]["capital"]
            if cs.get("last_call_date") != today:
                cs["margin_calls"] = cs.get("margin_calls", 0) + 1; cs["last_call_date"] = today
            log.warning("MARGIN CALL: capital account equity Rs%.0f < margin required Rs%.0f -- squaring off", ceq, cmg)
            order = sorted(((_mrate(data, s) * _fut(data, s, p) * p["lot"], s) for s, p in _capital_holdings(st).items() if s in data), reverse=True)
            for _, s_sym in order:
                if cmg <= SQUAREOFF_TARGET * ceq:
                    break
                _rotate_out(st, s_sym, "capital", data[s_sym]["px"], today, nifty_now, "MARGIN CALL", write_logs, events, event="MARGIN_SQUAREOFF",
                            prices=data[s_sym].get("fut"))
                ceq, cmg = _capital_account(st, data)
        seq, smg = _short_account(st, data)
        if seq < smg:
            cs = st["stats"]["short_account"]
            if cs.get("last_call_date") != today:
                cs["margin_calls"] = cs.get("margin_calls", 0) + 1; cs["last_call_date"] = today
            log.warning("MARGIN CALL: short account equity Rs%.0f < margin required Rs%.0f -- squaring off", seq, smg)
            order = sorted(((_mrate(data, s) * _fut(data, s, p) * p["lot"], s) for s, p in st["shorts"].items() if s in data), reverse=True)
            for _, s_sym in order:
                if smg <= SQUAREOFF_TARGET * seq:
                    break
                _square_off_short(st, s_sym, data[s_sym], today, nifty_now, write_logs, events)
                exited["short_account"].add(s_sym)
                seq, smg = _short_account(st, data)

    # PASS 2: entries
    cands = {1: [], -1: []}
    for u in universe:
        sym = u["symbol"]
        d = data.get(sym)
        if d is None:
            continue
        evs = {}
        held_by_capital = sym in _capital_holdings(st)
        wanted = {1: (sym not in st["positions"] and sym not in exited["long"]) or (not held_by_capital and sym not in exited["capital"]),
                  -1: SHORTS_ON and sym not in st["shorts"] and sym not in exited["short_account"]}
        for side in (1, -1):
            if not wanted[side]:
                continue
            ev = evaluate_entry(d["df"], d["px"], d["vol"], vol_adj, d.get("high"), d.get("low"), side=side)
            evs[side] = ev
            if ev["signal"]:
                cands[side].append((ev["volx"], sym, ev))
        if write_logs and evs:
            e1 = evs.get(1) or evs.get(-1)
            _append(SIGNALS_LOG, {"date": today, "symbol": sym, "price": d["px"], "hi20": e1["hi_in"], "lo20": e1["lo_in"],
                                  "volx": round(e1["volx"], 3), "volx_raw": round(e1["volx_raw"], 3),
                                  "long_signal": bool(evs.get(1) and evs[1]["signal"]), "short_signal": bool(evs.get(-1) and evs[-1]["signal"])})
    open_slots = len(_capital_holdings(st))
    regime_ok = not (REGIME_FILTER and above200 is False)
    for side in (1, -1):
        for volx, sym, ev in sorted(cands[side], reverse=True):            # strongest volume first
            d = data[sym]
            contract = d.get("new")
            fpx = (d.get("fut") or {}).get(contract["key"]) if contract else None
            if not fpx:
                if "new" in d:
                    log.warning("[%s] no futures price today: entered on the cash price, a contract is assigned on a later run", sym)
                contract, fpx = None, None
            lot = contract["lot"] if contract else lots[sym]
            trade_px = fpx or d["px"]
            slot = False
            cap_victim = risk_victim = cash_victim = None
            to_signal = side == 1 and sym not in st["positions"] and sym not in exited["long"]
            capital_may = side == 1 and sym not in _capital_holdings(st) and sym not in exited["capital"]
            if capital_may:
                holdings = _capital_holdings(st)
                cap_eq, cap_margin = _capital_account(st, data)
                new_margin = _mrate(data, sym) * trade_px * lot
                margin_ok = cap_margin + new_margin <= MARGIN_MAX_FRAC * cap_eq   # the Rs3.5L account must be able to carry it
                slot = regime_ok and open_slots < MAX_SLOTS and margin_ok
                if slot:
                    open_slots += 1
                elif regime_ok and ROTATE_STALE:                           # no slot or no margin room: free one from the weakest stale holder
                    cap_victim = _stale_victim(holdings, data, today, "capital")
                    if cap_victim:
                        vp_ = holdings[cap_victim]
                        vm = _mrate(data, cap_victim) * _fut(data, cap_victim, vp_) * vp_["lot"]
                        if cap_margin - vm + new_margin <= MARGIN_MAX_FRAC * cap_eq:
                            _rotate_out(st, cap_victim, "capital", data[cap_victim]["px"], today, nifty_now, sym, write_logs, events,
                                        prices=data[cap_victim].get("fut"))
                            slot = True                                     # one out, one in: open_slots is unchanged
                        else:
                            cap_victim = None                               # freeing it would not make the margin fit
            if side == 1 and not to_signal and not slot:
                if capital_may:
                    log.info("[%s] capital account: long signal not taken (volx %.2f): %s", sym, volx,
                             "NIFTY below its 200-DMA" if not regime_ok else "no free slot or not enough margin room")
                continue                                                    # the signal ledger already holds the name
            if side == -1:                                                  # the short account: slots and margin as for the capital account
                sh_eq, sh_margin = _short_account(st, data)
                need = _mrate(data, sym) * trade_px * lot
                why = ("all %d slots are full" % SHORT_SLOTS if len(st["shorts"]) >= SHORT_SLOTS else
                       "margin Rs%.0f does not fit" % need if sh_margin + need > MARGIN_MAX_FRAC * sh_eq else None)
                if why:
                    log.info("[%s] short account: signal not taken (volx %.2f): %s", sym, volx, why)
                    continue
                slot = True
            kd = kc = None
            if to_signal and kronos_fn is not None:
                try:
                    kd, kc = kronos_fn(d["df"])
                except Exception as e:
                    log.warning("[%s] Kronos read failed (logging only): %s", sym, e)
            risk_lots = 0
            if to_signal and RISK_ON:                                         # risk book: equal risk at the 2-ATR stop, capped by count and gross notional
                want = max(1, int(round(RISK_PCT * RISK_CAPITAL / (STOP_ATR * ev["atr"] * lot))))
                open_risk = [p for p in st["positions"].values() if p.get("risk_lots", 0) > 0]
                gross_now = sum(p["risk_lots"] * p["lot"] * p["entry_price"] for p in open_risk)
                new_gross = want * lot * d["px"]
                fits = len(open_risk) < RISK_MAX_POS and gross_now + new_gross <= RISK_MAX_GROSS * RISK_CAPITAL
                if not fits and ROTATE_STALE:                               # a cap blocks the new position: try freeing room from the weakest stale risk holder
                    risk_victim = _stale_victim(st["positions"], data, today, "risk")
                    if risk_victim:
                        vp = st["positions"][risk_victim]; vg = vp["risk_lots"] * vp["lot"] * vp["entry_price"]
                        if len(open_risk) - 1 < RISK_MAX_POS and gross_now - vg + new_gross <= RISK_MAX_GROSS * RISK_CAPITAL:
                            _rotate_out(st, risk_victim, "risk", data[risk_victim]["px"], today, nifty_now, sym, write_logs, events,
                                        prices=data[risk_victim].get("fut"))
                            fits = True
                        else:
                            risk_victim = None
                if fits:
                    risk_lots = want
            cash_shares = 0
            if to_signal and CASH_ON:                                         # cash ledger: unleveraged, 5 x 20% of equity, priced on the cash stock
                ca = _cash_account(st, data); shares = _cash_shares_for(ca, d["px"])
                if (ca["n"] >= CASH_SLOTS or shares < 1) and ROTATE_STALE:  # full or short of cash: free room from the weakest stale cash holder, but only if it then fits
                    cash_victim = _stale_victim(st["positions"], data, today, "cash")
                    if cash_victim:
                        vp = st["positions"][cash_victim]; vpx = data[cash_victim]["px"]
                        after = {"equity": ca["equity"], "free": ca["free"] + vp["cash_shares"] * (vpx - CASH_COST_PCT * vp["entry_price"])}   # proceeds less the round-trip cost
                        if _cash_shares_for(after, d["px"]) >= 1:
                            _rotate_out(st, cash_victim, "cash", vpx, today, nifty_now, sym, write_logs, events)
                            ca = _cash_account(st, data); shares = _cash_shares_for(ca, d["px"])
                        else:
                            cash_victim = None
                if ca["n"] < CASH_SLOTS and shares >= 1:
                    cash_shares = shares
            pos = StockPos(symbol=sym, entry_date=today, entry_price=d["px"], atr=ev["atr"], lot=lot, slot=slot,
                           volx=round(volx, 3), kronos_dir=kd, kronos_conf=(round(kc, 3) if kc is not None else None),
                           side=side, nifty_entry=nifty_now, regime_above200=above200, risk_lots=risk_lots, hwm=d["px"], cash_shares=cash_shares,
                           contract=dict(contract) if contract else None, fut_entry=fpx, fut_last=fpx, entry_notional=(fpx * lot) if contract else None)
            book, bname = ((st["shorts"], "short_account") if side == -1 else
                           (st["positions"], "long") if to_signal else (st["capital_own"], "capital"))
            book[sym] = asdict(pos)
            rec = {"event": "ENTRY", "book": bname, "symbol": sym, "direction": "LONG" if side == 1 else "SHORT",
                   "entry_date": today, "entry_price": d["px"], "atr": ev["atr"], "stop": d["px"] - side * STOP_ATR * ev["atr"],
                   "lot": pos.lot, "slot": slot, "volx": pos.volx, "volx_raw": round(ev["volx_raw"], 3),
                   "hi20": ev["hi_in"], "lo20": ev["lo_in"], "nifty": nifty_now, "regime_above200": above200,
                   "capital_blocked_by_regime": (side == 1 and not regime_ok), "risk_lots": risk_lots,
                   "exit_rule": "trail4" if side == 1 else "channel10_30d",
                   "rotated_out_for_capital": cap_victim, "rotated_out_for_risk": risk_victim, "rotated_out_for_cash": cash_victim,
                   "cash_shares": cash_shares, "cash_notional": cash_shares * d["px"],
                   "contract": contract["symbol"] if contract else None, "expiry": contract["expiry"] if contract else None, "fut_entry": fpx,
                   "capital_margin_est": _mrate(data, sym) * trade_px * lot, "margin_rate": _mrate(data, sym),
                   "kronos_dir": kd, "kronos_conf": pos.kronos_conf,
                   "kronos_agrees": (kd == "LONG") if kd is not None else None}
            events.append(rec)
            if write_logs:
                _append(TRADES_LOG, rec)
            log.info("[%s] %sENTRY %s @ %.2f  volx=%.2f  stop=%.2f  lot=%d  slot=%s  risk_lots=%d%s  kronos=%s/%s",
                     sym, {"capital": "CAPITAL ", "short_account": "SHORT "}.get(bname, ""), rec["direction"], d["px"], volx, rec["stop"], pos.lot, slot, risk_lots,
                     " (regime below 200-DMA: signal book only)" if rec["capital_blocked_by_regime"] else "", kd, pos.kronos_conf)
    # end-of-run account snapshot: equity, margin used and any shortfall for the capital account, the unleveraged cash ledger and the risk ledger
    ceq, cmg = _capital_account(st, data); ca = _cash_account(st, data); req, rmg = _risk_account(st, data); seq, smg = _short_account(st, data)
    snap = {"date": today,
            "capital": {"equity": ceq, "margin_used": cmg, "margin_pct_of_equity": (cmg / ceq * 100) if ceq > 0 else None, "shortfall": ceq < cmg,
                        "positions": len(_capital_holdings(st))},
            "short": {"equity": seq, "margin_used": smg, "margin_pct_of_equity": (smg / seq * 100) if seq > 0 else None, "shortfall": seq < smg, "positions": len(st["shorts"])},
            "cash": {"equity": ca["equity"], "invested": ca["invested"], "free": ca["free"], "positions": ca["n"]},
            "risk": {"equity": req, "margin_used": rmg, "margin_pct_of_equity": (rmg / req * 100) if req > 0 else None}}
    st["account"] = snap
    if ceq < cmg:
        cs = st["stats"]["capital"]
        if cs.get("last_shortfall_date") != today:
            cs["shortfall_days"] = cs.get("shortfall_days", 0) + 1; cs["last_shortfall_date"] = today
        log.warning("CAPITAL ACCOUNT MARGIN SHORTFALL: equity Rs%.0f < margin Rs%.0f (a real broker would be squaring positions off)", ceq, cmg)
    if write_logs:
        _append(ACCOUNT_LOG, snap)
    return events


# ── Data access (Upstox) ──────────────────────────────────────────────────────

def _headers() -> dict:
    from brokers.upstox_data import _headers as h
    return h()


def load_daily(key: str, bars: int = CONTEXT_BARS) -> pd.DataFrame:
    """Complete daily bars through the last closed session; weekend-dated special sessions dropped."""
    now = datetime.now(IST)
    frm = (now - timedelta(days=int(bars * 1.6) + 10)).strftime("%Y-%m-%d")
    to = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    r = requests.get(f"{_BASE}/historical-candle/{quote(key, safe='')}/day/{to}/{frm}", headers=_headers(), timeout=20)
    r.raise_for_status()
    candles = r.json()["data"]["candles"]
    df = pd.DataFrame(candles, columns=["datetime", "open", "high", "low", "close", "volume", "oi"]).drop(columns=["oi"])
    df["datetime"] = pd.to_datetime(df["datetime"]).dt.tz_localize(None)
    df = df.sort_values("datetime").reset_index(drop=True)
    df = df[df["datetime"].dt.normalize() < pd.Timestamp(now.date())]
    df = df[df["datetime"].dt.dayofweek < 5].tail(bars).reset_index(drop=True)      # e.g. the Sunday Diwali Muhurat bar
    return df


def load_quotes(keys: list[str]) -> dict:
    """{instrument_key: {"px", "vol", "fresh_date"}} for up to ~500 keys in one call."""
    out = {}
    for i in range(0, len(keys), 100):
        chunk = keys[i:i + 100]
        r = requests.get(f"{_BASE}/market-quote/quotes?instrument_key=" + ",".join(quote(k, safe="") for k in chunk),
                         headers=_headers(), timeout=30)
        r.raise_for_status()
        for v in r.json()["data"].values():
            ts = datetime.fromtimestamp(int(v["last_trade_time"]) / 1000, IST).date().isoformat()
            oh = v.get("ohlc") or {}
            out[v["instrument_token"]] = {"px": float(v["last_price"]), "vol": float(v.get("volume") or 0.0), "fresh_date": ts,
                                          "high": oh.get("high"), "low": oh.get("low")}
    return out


def load_regime() -> Optional[dict]:
    """NIFTY live level vs its 200-session average (complete sessions through yesterday)."""
    try:
        from brokers.upstox_data import load_daily_ohlcv, get_ltp
        d = load_daily_ohlcv("NIFTY", bars=215)
        d = d[d["datetime"].dt.dayofweek < 5]
        sma = float(d["close"].tail(200).mean())
        px = float(get_ltp("NIFTY"))
        return {"nifty": px, "sma200": sma, "above200": px > sma, "bars": int(min(len(d), 200))}
    except Exception as e:
        log.error("regime fetch failed (%s) -- capital slots will not be regime-filtered this run", e)
        return None


def _kronos_read(df: pd.DataFrame):
    from backtest import get_signal
    d, c, *_ = get_signal(df.tail(CONTEXT_BARS).reset_index(drop=True), False)
    return d, float(c)


def refresh_universe():
    """NIFTY 50 constituents (NSE) joined to Upstox NSE_EQ keys and the nearest-expiry futures lot."""
    r = requests.get("https://archives.nseindia.com/content/indices/ind_nifty50list.csv",
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    syms = pd.read_csv(io.StringIO(r.text))["Symbol"].str.strip().tolist()
    m = json.loads(gzip.decompress(requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=90).content))
    now = datetime.now(IST).timestamp()
    eq = {x["trading_symbol"]: x for x in m if x.get("segment") == "NSE_EQ" and x.get("instrument_type") == "EQ"}
    fut = {}
    for x in m:
        if x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT" and x["expiry"] / 1000 > now:
            s = x.get("underlying_symbol")
            if s and (s not in fut or x["expiry"] < fut[s]["expiry"]):
                fut[s] = x
    rows = [{"symbol": s, "key": eq[s]["instrument_key"], "lot": int(fut[s]["lot_size"])} for s in syms if s in eq and s in fut]
    missing = [s for s in syms if s not in eq or s not in fut]
    UNIVERSE_FILE.write_text(json.dumps(rows, indent=1))
    log.info("universe: %d of %d NIFTY 50 names written (%s); missing %s", len(rows), len(syms), UNIVERSE_FILE.name, missing)


# ── Commands ──────────────────────────────────────────────────────────────────

def load_margin_rates(data: dict) -> dict:
    """{symbol: broker margin / notional} from the Upstox margin calculator: the contract a new position would take, one lot, product D (carry-forward). Names it fails for keep MARGIN_RATE."""
    out = {}
    try:
        for s_, d_ in data.items():
            c = d_.get("new")
            if not c:
                continue
            key, lot = c["key"], c["lot"]
            try:
                r = requests.post(f"{_BASE}/charges/margin", headers={**_headers(), "Content-Type": "application/json"}, timeout=15,
                                  json={"instruments": [{"instrument_key": key, "quantity": lot, "transaction_type": "BUY", "product": "D"}]})
                j = (r.json().get("data") or {}) if r.status_code == 200 else {}
                req = j.get("required_margin") or j.get("final_margin")
                rate = float(req) / ((d_.get("fut") or {}).get(key, d_["px"]) * lot) if req else None
                if rate and 0.05 <= rate <= 0.60:
                    out[s_] = rate
            except Exception:
                pass
            time.sleep(0.05)
    except Exception as e:
        log.error("broker margin rates unavailable (%s): using %.0f%% for every name", e, MARGIN_RATE * 100)
    return out


def cmd_daily_run(dry: bool, use_kronos: bool):
    st = _load_state()
    universe = _load_universe()
    today = datetime.now(IST).date().isoformat()
    quotes = load_quotes([u["key"] for u in universe])
    data, stale, failed = {}, [], []
    for u in universe:
        q = quotes.get(u["key"])
        if q is None:
            failed.append(u["symbol"]); continue
        if q["fresh_date"] != today:
            stale.append(u["symbol"]); continue
        try:
            data[u["symbol"]] = {"df": load_daily(u["key"]), "px": q["px"], "vol": q["vol"], "high": q["high"], "low": q["low"]}
        except Exception as e:
            log.error("[%s] history fetch failed: %s", u["symbol"], e)
            failed.append(u["symbol"])
    if len(stale) > len(universe) // 2:
        log.info("%d of %d quotes are not from today -- market closed / holiday; nothing to do", len(stale), len(universe))
        return
    log.info("data ok for %d stocks; stale %s; failed %s", len(data), stale, failed)
    held = [p["contract"]["key"] for p in list(st["positions"].values()) + list(st["shorts"].values()) + list(st["capital_own"].values()) if p.get("contract")]
    new_contracts, fut_prices = fc.market(list(data), held, today)
    for s_, d_ in data.items():
        d_["new"] = new_contracts.get(s_); d_["fut"] = fut_prices
    log.info("contracts: %d of %d names have a tradable future with a price today",
             sum(1 for d_ in data.values() if d_["new"] and d_["new"]["key"] in fut_prices), len(data))
    rates = load_margin_rates(data)
    for s_, r_ in rates.items():
        data[s_]["margin_rate"] = r_
    if rates:
        log.info("broker margin rates for %d of %d names (median %.1f%%, range %.1f-%.1f%%); the rest use %.0f%%", len(rates), len(data),
                 sorted(rates.values())[len(rates) // 2] * 100, min(rates.values()) * 100, max(rates.values()) * 100, MARGIN_RATE * 100)
    regime = load_regime()
    if regime:
        log.info("regime: NIFTY %.1f vs 200-DMA %.1f -> %s", regime["nifty"], regime["sma200"],
                 "ABOVE (capital slots open)" if regime["above200"] else "BELOW (capital slots closed; signal book only)")
    work = json.loads(json.dumps(st)) if dry else st
    events = run_day(work, universe, data, today, kronos_fn=(_kronos_read if use_kronos and not dry else None),
                     write_logs=not dry, regime=regime)
    if dry:
        print(f"\nDRY RUN {today}: {len(events)} events (nothing written)")
        for e in events:
            print("  ", {k: e[k] for k in e if k in ("event", "book", "symbol", "entry_price", "exit_price", "exit_reason", "volx", "slot", "pnl_inr", "stop")})
        return
    _save_state(st)
    print_status(st)


def print_status(st: dict):
    sep = "=" * 70
    print(f"{chr(10)}{sep}{chr(10)}  STOCK BOOK (NIFTY 50, breakout + volume)  |  paper, 1 lot each{chr(10)}{sep}")
    for name, key in (("SIGNAL BOOK  long, uncapped, any regime", "signal"),
                      (f"CAPITAL BOOK long, max {MAX_SLOTS} open, NIFTY > 200-DMA", "capital"),
                      (f"SHORT ACCOUNT futures, max {SHORT_SLOTS} open, Rs{SHORT_CAPITAL/1e5:.1f}L", "short_account"),
                      (f"RISK BOOK equal-risk sizing, max {RISK_MAX_POS}, Rs{RISK_CAPITAL/1e5:.0f}L", "risk"),
                      ("BASE-EXIT SHADOW same entries, OLD exits (paired with the signal book)", "base_shadow"),
                      (f"CASH BOOK unleveraged, {CASH_SLOTS} x {CASH_WEIGHT:.0%} of Rs{CASH_CAPITAL/1e5:.1f}L, cash prices", "cash")):
        s = st["stats"][key]
        if key == "risk" and s["n"]:
            print(f"  {name}: {s['n']} closed, win {s['wins']/s['n']*100:.0f}%, net INR {s['pnl_inr']:+,.0f} = {s['pnl_inr']/RISK_CAPITAL*100:+.2f}% of capital; "
                  f"{s['sum_ret_pct']/s['n']:+.2f}%/trade" + (f"; {s['rotated']} closed by stale rotation" if s.get("rotated") else ""))
        elif s["n"]:
            print(f"  {name}: {s['n']} closed, win {s['wins']/s['n']*100:.0f}%, net INR {s['pnl_inr']:+,.0f} "
                  f"(avg {s['pnl_inr']/s['n']:+,.0f}/trade); {s['sum_ret_pct']/s['n']:+.2f}%/trade, "
                  f"beta-hedged {s['sum_hedged_pct']/s['n']:+.2f}%/trade" + (f"; {s['rotated']} closed by stale rotation" if s.get("rotated") else "")
                  + (f"; {s['squared_off']} squared off by margin calls ({s.get('margin_calls', 0)} call days)" if s.get("squared_off") else ""))
        else:
            print(f"  {name}: no closed trades yet")
    a = st.get("account")
    if a:
        c, k, r = a["capital"], a["cash"], a["risk"]
        print(f"  ACCOUNTS as of {a['date']}:")
        print(f"    capital account Rs{CAPITAL_ACCOUNT/1e5:.1f}L: equity Rs{c['equity']:,.0f}, margin used Rs{c['margin_used']:,.0f} ({(c['margin_pct_of_equity'] or 0):.0f}% of equity, entry limit {MARGIN_MAX_FRAC:.0%}), "
              f"{c['positions']} positions" + ("  ** MARGIN SHORTFALL: equity below margin **" if c["shortfall"] else "")
              + (f"; shortfall days so far {st['stats']['capital'].get('shortfall_days', 0)}" if st["stats"]["capital"].get("shortfall_days") else ""))
        h = a.get("short")
        if h:
            print(f"    short account   Rs{SHORT_CAPITAL/1e5:.1f}L: equity Rs{h['equity']:,.0f}, margin used Rs{h['margin_used']:,.0f} ({(h['margin_pct_of_equity'] or 0):.0f}% of equity, "
                  f"entry limit {MARGIN_MAX_FRAC:.0%}), {h['positions']} positions" + ("  ** MARGIN SHORTFALL **" if h["shortfall"] else ""))
        print(f"    cash account    Rs{CASH_CAPITAL/1e5:.1f}L: equity Rs{k['equity']:,.0f} ({(k['equity'] / CASH_CAPITAL - 1) * 100:+.1f}%), invested Rs{k['invested']:,.0f} ({k['invested'] / max(k['equity'], 1) * 100:.0f}%), free cash Rs{k['free']:,.0f}, {k['positions']} of {CASH_SLOTS} positions")
        print(f"    risk account    Rs{RISK_CAPITAL/1e5:.0f}L: equity Rs{r['equity']:,.0f}, margin used Rs{r['margin_used']:,.0f} ({(r['margin_pct_of_equity'] or 0):.0f}% of equity)")
    for title, book in (("OPEN (long)", st["positions"]), ("OPEN (capital account, names the signal ledger already held)", st.get("capital_own") or {}),
                        ("OPEN (short account)", st["shorts"])):
        if book:
            print(f"  {title}:")
            for sym, p in sorted(book.items()):
                sd = p.get("side", 1)
                print(f"    {sym:<12} entry {p['entry_date']} @ {p['entry_price']:.2f}  stop {p['entry_price'] - sd * STOP_ATR * p['atr']:.2f}  "
                      f"lot {p['lot']}  {'SHORT-ACCT' if sd == -1 else 'CAPITAL' if p['slot'] else 'signal-only'}{'+RISK x' + str(p['risk_lots']) if p.get('risk_lots', 0) else ''}{'+CASH x' + str(p['cash_shares']) + ' sh' if p.get('cash_shares', 0) else ''}  volx {p['volx']:.2f}  "
                      f"NIFTY>200DMA {p.get('regime_above200')}  kronos {p['kronos_dir']}/{p['kronos_conf']}"
                      + (f"  {p['contract']['symbol']} from {p['fut_entry']:.2f}" + (f" ({p['rolls']} roll)" if p.get("rolls") else "") if p.get("contract") else "")
                      + (f"  hwm {p['hwm']:.2f}" if p.get("hwm") and sd == 1 else "")
                      + (f"  [old exits would have closed {p['base_exit_date']} @ {p['base_exit_price']:.2f} ({p['base_exit_reason']})]" if p.get("base_exit_date") else "")
                      + (f"  [rotated out of CAPITAL {p['capital_rotated_date']}]" if p.get("capital_rotated_date") else "")
                      + (f"  [rotated out of RISK {p['risk_rotated_date']}]" if p.get("risk_rotated_date") else "")
                      + (f"  [rotated out of CASH {p['cash_rotated_date']}]" if p.get("cash_rotated_date") else ""))
    if not st["positions"] and not st["shorts"] and not st.get("capital_own"):
        print("  No open positions.")
    print(sep)


def main():
    ap = argparse.ArgumentParser(description="NIFTY 50 stock-futures paper book (breakout + volume; long capital books, short shadow)")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--refresh-universe", action="store_true")
    ap.add_argument("--no-kronos", action="store_true")
    ap.add_argument("--seed-cash", action="store_true", help="one-time backfill of the cash ledger from the open positions' ENTRY records (only while nothing has closed)")
    a = ap.parse_args()
    if a.refresh_universe:
        refresh_universe()
    elif a.seed_cash:
        st = _load_state()
        entries = [json.loads(l) for l in TRADES_LOG.read_text().splitlines() if l.strip()] if TRADES_LOG.exists() else []
        n = seed_cash_ledger(st, entries)
        if n < 0:
            print("not seeded: trades have already closed in the signal or cash ledger (the backfill is only valid before any close)")
        else:
            _save_state(st); print(f"seeded {n} open positions into the cash ledger")
            print_status(st)
    elif a.status:
        print_status(_load_state())
    else:
        cmd_daily_run(a.dry_run, not a.no_kronos)


if __name__ == "__main__":
    main()
