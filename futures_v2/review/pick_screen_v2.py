"""Claude's BELIEF pick for the Futures Game, declared before it is run (paper experiment, not investment advice).  Dec 1 2026, before the 15:14 entry.
The belief is deliberately modest: the project's tests found no feature that ranks which stock does best, so the pick uses only what has measured support, plus a known cost:
  UNIVERSE  NIFTY 100 names that have a stock future (F&O), held by the book or not.
  1. CONFIRMED BREAKOUT at the Nov 30 close: close above the highest high of the 20 sessions before it, on full-day volume >= 1.5x the 20-session average (the stock book's own signal, the only entry rule with a measured edge:
     +1.4% to +5.5% per trade over 14 years in the project's tests, flattered by survivorship).
  2. Close above its 50-day and 200-day averages.
  3. Among the names that pass, the LOWEST next-month futures premium over the cash price: a long held to Dec 31 pays the premium's decay, so the cheapest carry is the best-supported edge in a contract choice.
  If no name passes 1 and 2, the pick falls back to the first screen (RELIANCE).
Run on EC2:  python futures_v2/review/pick_screen_v2.py"""
import gzip, json, sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import numpy as np
import pandas as pd
import requests
import stock_book as sb

IST = timezone(timedelta(hours=5, minutes=30)); today = datetime.now(IST).date()
uni = {u["symbol"]: u for u in json.loads((Path(__file__).with_name("nifty100_universe.json")).read_text())}
M = json.loads(gzip.decompress(requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=90).content))
fut = {}
for x in M:
    if x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT" and x.get("underlying_symbol") in uni:
        exp = datetime.fromtimestamp(x["expiry"] / 1000, IST).date()
        if exp >= today: fut.setdefault(x["underlying_symbol"], []).append((exp, x["instrument_key"], x["trading_symbol"], int(x["lot_size"])))
for k in fut: fut[k].sort()
names = [s for s in uni if s in fut and len(fut[s]) > 1]
q = sb.load_quotes([uni[s]["key"] for s in names] + [fut[s][1][1] for s in names])
rows = []
_now = datetime.now(IST); TODAY_ISO = _now.date().isoformat(); AFTER_CLOSE = (_now.hour, _now.minute) >= (15, 30); last_day = ""
for s in names:
    df = sb.load_daily(uni[s]["key"], bars=260)
    # the history API has no candle for today until tomorrow: after the close, take today's bar from the quote, or an evening run screens YESTERDAY (found Jan 1 2027)
    t = q.get(uni[s]["key"])
    if AFTER_CLOSE and t and t["fresh_date"] == TODAY_ISO and df["datetime"].iloc[-1].date().isoformat() < TODAY_ISO:
        df = pd.concat([df, pd.DataFrame([{"datetime": pd.Timestamp(TODAY_ISO), "open": t["px"], "high": t["high"], "low": t["low"], "close": t["px"], "volume": t["vol"]}])], ignore_index=True)
    last_day = max(last_day, df["datetime"].iloc[-1].date().isoformat())
    if len(df) < 210: continue
    c, h, v = df["close"].values, df["high"].values, df["volume"].values.astype(float)
    brk = c[-1] > h[-21:-1].max(); volx = v[-1] / v[-21:-1].mean() if v[-21:-1].mean() > 0 else 0
    a50, a200 = c[-1] > c[-50:].mean(), c[-1] > c[-200:].mean()
    sp, fq = q.get(uni[s]["key"]), q.get(fut[s][1][1])
    prem = (fq["px"] / sp["px"] - 1) * 100 if (sp and fq and fq["px"] > 0) else float("nan")
    rows.append(dict(sym=s, close=c[-1], prior_high=h[-21:-1].max(), over=(c[-1] / h[-21:-1].max() - 1) * 100, volx=volx, a50=a50, a200=a200, prem=prem, fvol=(fq or {}).get("vol", 0), contract=fut[s][1][2], lot=fut[s][1][3], exp=fut[s][1][0]))
R = pd.DataFrame(rows)
P = R[(R.over > 0) & (R.volx >= 1.5) & R.a50 & R.a200 & R.prem.notna()].sort_values("prem")
print(f"closes screened: {last_day}")
print(f"{len(R)} F&O names in the NIFTY 100; {int(((R.over > 0) & (R.volx >= 1.5)).sum())} are confirmed breakouts on >= 1.5x volume; {len(P)} also above the 50- and 200-DMA with a quoted next-month future\n")
print(f"  {'rank':<5}{'symbol':<12}{'close':>10}{'prior 20d high':>15}{'over high%':>11}{'volx':>6}{'next-month prem%':>17} {'next-month contract':<26}{'lot':>6}{'fut vol':>10}")
for i, (_, r) in enumerate(P.iterrows(), 1):
    print(f"  {i:<5}{r.sym:<12}{r.close:>10,.1f}{r.prior_high:>15,.1f}{r.over:>+11.2f}{r.volx:>6.2f}{r.prem:>+17.2f} {r.contract:<25}{r.lot:>6}{r.fvol:>10,.0f}")
print("\nPICK (lowest next-month premium among the qualifiers): " + (P.iloc[0].sym if len(P) else "none qualifies -> fallback RELIANCE"))
