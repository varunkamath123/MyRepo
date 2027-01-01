"""Claude's paper pick, chosen by a screen FIXED BEFORE it is run (declared in this docstring; nothing here is investment advice, it is a paper experiment to compare a discretionary pick against the user's pick and the rule-based book).
Universe: the NIFTY 100 (NSE's list; widened from the book's 50 names on Nov 30 at the user's invitation, criteria UNCHANGED), excluding anything already held by the book (long book or short shadow) so the pick is independent of it.
Setup the strategy trades is a breakout above the prior-20-day high on volume; the screen looks for the stock CLOSEST to that trigger but not yet through it, in an established uptrend:
  1. close within 0-3% BELOW the 20-day high that tomorrow's signal will use (the last 19 completed sessions' highs plus today's high)
  2. close above its 50-day and its 200-day average
  3. rank by the 20-session return relative to NIFTY (relative strength); the top name is the pick.
Entry convention (same as the book): the 15:14 price of the first session after the pick is declared; exits: the live stop (2 ATR) and 4-ATR trail, judged on closes.  Run on EC2:  python futures_v2/review/pick_screen.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import gzip, io, json
import numpy as np
import pandas as pd
import requests
import stock_book as sb
from brokers.upstox_data import load_daily_ohlcv


def n100_universe():
    """NIFTY 100 constituents (NSE list) joined to Upstox NSE_EQ keys; cached next to this script so the universe of a given pick is on record."""
    f = Path(__file__).with_name("nifty100_universe.json")
    if f.exists():
        return json.loads(f.read_text())
    r = requests.get("https://archives.nseindia.com/content/indices/ind_nifty100list.csv", headers={"User-Agent": "Mozilla/5.0"}, timeout=30); r.raise_for_status()
    syms = pd.read_csv(io.StringIO(r.text))["Symbol"].str.strip().tolist()
    m = json.loads(gzip.decompress(requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=90).content))
    eq = {x["trading_symbol"]: x["instrument_key"] for x in m if x.get("segment") == "NSE_EQ" and x.get("instrument_type") == "EQ"}
    rows = [{"symbol": s, "key": eq[s]} for s in syms if s in eq]
    f.write_text(json.dumps(rows, indent=1)); print(f"universe: {len(rows)} of {len(syms)} NIFTY 100 names written; missing {[s for s in syms if s not in eq]}")
    return rows


st = sb._load_state(); uni = {u["symbol"]: u for u in n100_universe()}
held = set()          # Jan 1 2027 (user): the game may pick names another book holds
q = sb.load_quotes([u["key"] for u in uni.values()])
nd = load_daily_ohlcv("NIFTY", bars=60); nd = nd[nd["datetime"].dt.dayofweek < 5]
nifty_px = q.get("NSE_INDEX|Nifty 50", {}).get("px")
try:
    from brokers.upstox_data import get_ltp
    nifty_px = float(get_ltp("NIFTY"))
except Exception:
    nifty_px = float(nd["close"].iloc[-1])
nifty_r20 = nifty_px / float(nd["close"].iloc[-20]) - 1
rows = []
for sym, u in uni.items():
    if sym in held: continue
    df = sb.load_daily(u["key"], bars=260); qq = q[u["key"]]; px = qq["px"]
    if len(df) < 210 or qq.get("high") is None: continue
    hi20 = max(float(df["high"].tail(19).max()), float(qq["high"]))
    c = df["close"].values
    sma50 = (c[-49:].sum() + px) / 50; sma200 = (c[-199:].sum() + px) / 200
    r20 = px / c[-20] - 1; atrp = sb._atr_now(df, px, qq["high"], qq["low"]) / px
    rows.append(dict(sym=sym, px=px, hi20=hi20, below=(px / hi20 - 1) * 100, r20=r20 * 100, rel=(r20 - nifty_r20) * 100, a50=px > sma50, a200=px > sma200, atrp=atrp * 100,
                     d50=(px / sma50 - 1) * 100))
R = pd.DataFrame(rows)
cand = R[(R.below < 0) & (R.below >= -3.0) & R.a50 & R.a200].sort_values("rel", ascending=False)
print(f"NIFTY {nifty_px:,.1f}, 20-session return {nifty_r20*100:+.1f}%;  {len(R)} names not held; {len(cand)} pass the screen (within 0-3% below the 20-day high, above the 50- and 200-DMA)\n")
print(f"  {'rank':<5}{'symbol':<12}{'close':>10}{'20d high':>10}{'below high%':>12}{'20d ret%':>9}{'vs NIFTY':>9}{'above 50DMA%':>13}{'ATR%':>6}")
for i, (_, r) in enumerate(cand.head(10).iterrows(), 1):
    print(f"  {i:<5}{r.sym:<12}{r.px:>10,.1f}{r.hi20:>10,.1f}{r.below:>12.2f}{r.r20:>+9.1f}{r.rel:>+9.1f}{r.d50:>+13.1f}{r.atrp:>6.1f}")
if len(cand):
    print(f"\nPICK (the screen's top name): {cand.iloc[0].sym}")
