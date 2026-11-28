"""Does taking FUTURES into account change the shorting (and long) picture?  Stock and index shorts in India run through futures, and a future trades at a premium to the cash price that decays to zero at expiry:
a SHORT collects that decay, a LONG pays it (the paper books price the CASH stock and ignore it).  Measure the premium today on the near and next-month contracts of the 50 universe stocks, NIFTY and BANKNIFTY:
premium = future / cash - 1, annualised over the days to expiry.  Then translate it into a per-trade carry for the holds the books actually have (longs ~51 days, short-shadow ~17-32 days) and add it to the H27 / H30 results."""
import gzip, json, sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
import numpy as np
import pandas as pd
import requests
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import stock_book as sb

IST = timezone(timedelta(hours=5, minutes=30))
today = datetime.now(IST).date()
uni = {u["symbol"]: u for u in sb._load_universe()}
raw = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=90).content
M = json.loads(gzip.decompress(raw)); fut = {}
for x in M:
    if x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT" and (x.get("underlying_symbol") in uni or x.get("underlying_symbol") in ("NIFTY", "BANKNIFTY")):
        exp = datetime.fromtimestamp(x["expiry"] / 1000, IST).date()
        if exp >= today: fut.setdefault(x["underlying_symbol"], []).append((exp, x["instrument_key"], int(x.get("lot_size") or 0)))
for k in fut: fut[k].sort()
spot_keys = {s: u["key"] for s, u in uni.items()}; spot_keys.update({"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank"})
fkeys = [v[i][1] for v in fut.values() for i in range(min(2, len(v)))]
Q = sb.load_quotes(list(spot_keys.values()) + fkeys)
print(f"today {today}; {len(fut)} underlyings with futures; quotes {len(Q)}\n")
rows = []
for s, lst in fut.items():
    sp = Q.get(spot_keys.get(s))
    if sp is None: continue
    for j, (exp, key, lot) in enumerate(lst[:2]):
        f = Q.get(key)
        if f is None or f["px"] <= 0: continue
        days = max((exp - today).days, 1)
        prem = f["px"] / sp["px"] - 1
        rows.append(dict(sym=s, leg="near" if j == 0 else "next", expiry=exp, days=days, spot=sp["px"], fut=f["px"], prem=prem * 100, ann=prem * 365 / days * 100, vol=f["vol"]))
R = pd.DataFrame(rows)
for leg in ("near", "next"):
    X = R[(R.leg == leg) & ~R.sym.isin(["NIFTY", "BANKNIFTY"])]
    if X.empty: continue
    print(f"{leg.upper()} month, {len(X)} stocks (expiry {X.expiry.iloc[0]}, {int(X.days.median())} days away): premium over cash  median {X.prem.median():+.2f}%  (25th {X.prem.quantile(.25):+.2f}%, 75th {X.prem.quantile(.75):+.2f}%)  "
          f"annualised median {X.ann.median():+.1f}%  (range {X.ann.min():+.1f}% .. {X.ann.max():+.1f}%)")
print()
for s in ("NIFTY", "BANKNIFTY"):
    for leg in ("near", "next"):
        x = R[(R.sym == s) & (R.leg == leg)]
        if len(x): r = x.iloc[0]; print(f"  {s:<10}{leg:<5} expiry {r.expiry} ({r.days}d)  spot {r.spot:,.1f}  future {r.fut:,.1f}  premium {r.prem:+.2f}%  annualised {r.ann:+.1f}%")
nm = R[(R.leg == "near") & ~R.sym.isin(["NIFTY", "BANKNIFTY"])].ann.median()
ann = nm if np.isfinite(nm) else 0.0
print(f"\nUsing the median annualised near-month premium of {ann:+.1f}% as the carry (a FUTURES long pays it as the premium decays, a SHORT earns it; interest on the cash not tied up as margin is the offset for the long):")
for lab, hold in (("long book average hold", 51), ("short shadow, old exits (S-BASE)", 17), ("short shadow, trail (S-TR4)", 32), ("index insurance hedge, 60 sessions in regime (~85 days)", 85)):
    print(f"    {lab:<56} {hold:>3} days -> carry {ann * hold / 365:+.2f}% of notional")
print("\nAdded to the earlier results (raw = unhedged short; a hedged short is stock future vs index future, so the carries mostly cancel):")
for lab, raw_, hold in (("S-BASE raw (H27)", -1.24, 17), ("S-TR4 raw (H27)", -2.52, 32), ("S-BASE raw in a NIFTY<200-DMA regime (H30)", -1.26, 17), ("S-TR4 raw in a NIFTY<200-DMA regime (H30)", -2.82, 32)):
    print(f"    {lab:<46} {raw_:+.2f}%  + carry {ann*hold/365:+.2f}%  = {raw_ + ann*hold/365:+.2f}% per trade")
