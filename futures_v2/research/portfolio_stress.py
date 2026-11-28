"""What does the stock-book strategy's EQUITY CURVE look like year by year, and how bad did a bad stretch get?  (A reality check on 'side income': lumpiness, drawdown length, losing years.)
The live LONG rule (breakout on >= 1.5x volume; 2 ATR stop / 4-ATR trail, no cap), 5 slots x 20% of equity, strongest volume first, cost 0.10% per trade, NIFTY 50 names 2012-2026 (TODAY's constituents: flatters the result),
vs NIFTY buy-and-hold.  Reports: calendar-year returns, rolling 12-month returns (worst, share negative), the deepest drawdown and how long it took to recover, months with a loss, and a 'haircut' view:
what the same book earns if its excess return over NIFTY is only 0%, 50% of the backtest's, or the backtest's, to show how much of the result depends on the edge being real."""
import pickle
from pathlib import Path
import numpy as np
import pandas as pd

RES = Path("/opt/kronos_bot/research")
DD = pickle.load(open(RES / "idx_data_long.pkl", "rb"))
NIFTY = DD["idx"]["NIFTY"]["Close"]; NIFTY = NIFTY[~NIFTY.index.duplicated()]
COST = 0.001


def prep(d):
    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna(); d = d[~d.index.duplicated()]
    pc = d.Close.shift(1); tr = pd.concat([d.High - d.Low, (d.High - pc).abs(), (d.Low - pc).abs()], axis=1).max(axis=1)
    A = dict(idx=d.index, c=d.Close.values, atr=tr.rolling(14).mean().values, hi20=d.High.rolling(20).max().shift(1).values,
             vr=(d.Volume / d.Volume.rolling(20).mean().shift(1)).values)
    A["sig"] = (d.Close.values > A["hi20"]) & (A["vr"] >= 1.5) & ~np.isnan(A["atr"]) & (d.Volume.values > 0)
    return A


def run(A):
    c, atr, n = A["c"], A["atr"], len(A["c"]); out = []; pos = False; last = -1
    for t in range(n):
        if pos:
            hc = max(hc, c[t])
            if c[t] <= ep - 2 * ea or c[t] < hc - 4 * atr[t] or t == n - 1:
                out.append((A["idx"][et], A["idx"][t], A["vr"][et], t == n - 1)); pos = False; last = t
            continue
        if A["sig"][t] and t != last: pos, ep, ea, et, hc = True, c[t], atr[t], t, c[t]
    return out


names = [s for s in DD["n50"] if s in DD["stocks"] and len(DD["stocks"][s]) > 300]
data = {s: prep(DD["stocks"][s]) for s in names}
rows = []
for s in names: rows += [(s,) + r for r in run(data[s])]
T = pd.DataFrame(rows, columns=["sym", "entry", "exit", "vr", "open"]); T = T[~T.open].copy()
CLS = pd.DataFrame({s: pd.Series(A["c"], index=A["idx"]) for s, A in data.items()})
cal = sorted(set(NIFTY.index) | set(T.entry) | set(T.exit)); CL = CLS.reindex(cal).ffill()


def portfolio(T, max_pos=5, w=0.20, drag=0.0):
    """drag = per-day return subtracted from the invested part, used for the haircut view (drag per invested day)."""
    T = T.sort_values(["entry", "vr"], ascending=[True, False]); byday = {d: g for d, g in T.groupby("entry")}
    start = T.entry.min(); cash, pos, eqs = 1.0, [], []
    days = [d for d in cal if d >= start]
    for d in days:
        keep = []
        for p in pos:
            if p["exit"] <= d: cash += p["stake"] * (CL.at[d, p["sym"]] / p["ep"]) * (1 - COST)
            else: keep.append(p)
        pos = keep
        equity = cash + sum(p["stake"] * CL.at[d, p["sym"]] / p["ep"] for p in pos)
        if d in byday:
            for _, r in byday[d].iterrows():
                if len(pos) >= max_pos: break
                stake = w * equity; cash -= stake; pos.append(dict(sym=r.sym, exit=r.exit, ep=CL.at[d, r.sym], stake=stake))
        eqs.append(cash + sum(p["stake"] * CL.at[d, p["sym"]] / p["ep"] for p in pos))
    e = pd.Series(eqs, index=days)
    if drag:
        r = e.pct_change().fillna(0) - drag; e = (1 + r).cumprod()
    return e


def report(e, name):
    r = e.pct_change().fillna(0); yrs = (e.index[-1] - e.index[0]).days / 365.25
    ann = (e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1; dd = e / e.cummax() - 1
    under = dd < -1e-9; spells = (under != under.shift()).cumsum()[under]
    longest = max(((g.index[-1] - g.index[0]).days for _, g in dd[under].groupby(spells)), default=0)
    me = e.resample("ME").last().pct_change().dropna(); ye = e.resample("YE").last().pct_change().dropna()
    roll = e.pct_change(252).dropna()
    return dict(name=name, ann=ann * 100, sharpe=r.mean() / r.std() * np.sqrt(252), mdd=dd.min() * 100, longest_dd_days=longest, neg_months=(me < 0).mean() * 100, worst_m=me.min() * 100,
                worst_y=ye.min() * 100, neg_years=int((ye < 0).sum()), n_years=len(ye), roll_worst=roll.min() * 100, roll_neg=(roll < 0).mean() * 100, years=ye * 100)


E = portfolio(T)
nb = NIFTY[NIFTY.index >= E.index[0]]; NB = (1 + nb.pct_change().fillna(0)).cumprod()
R, B = report(E, "STRATEGY (5 slots x 20%)"), report(NB, "NIFTY buy & hold")
print(f"window {E.index[0].date()} -> {E.index[-1].date()}; {len(T)} closed trades\n")
print(f"  {'':<26}{'CAGR%':>7}{'Sharpe':>8}{'maxDD%':>8}{'longest underwater':>20}{'neg months%':>12}{'worst month%':>13}{'worst year%':>12}{'neg years':>10}{'worst rolling 12m%':>20}{'% of 12m windows < 0':>22}")
for x in (R, B):
    print(f"  {x['name']:<26}{x['ann']:>7.1f}{x['sharpe']:>8.2f}{x['mdd']:>8.0f}{x['longest_dd_days']/365:>16.1f} yrs{x['neg_months']:>12.0f}{x['worst_m']:>+13.1f}{x['worst_y']:>+12.1f}{x['neg_years']:>6}/{x['n_years']:<3}{x['roll_worst']:>+20.1f}{x['roll_neg']:>22.0f}")
print("\n  calendar-year returns %:  " + "  ".join(f"{y.year}: {v:+.0f} (NIFTY {B['years'].get(y, np.nan):+.0f})" for y, v in R["years"].items()))
print("\n  HAIRCUT view: the same trade book if the realised edge is smaller than the backtest (drag per day invested, ~ what a 'worse than backtest' world looks like):")
inv_frac = float(((E.pct_change().abs() > 0)).mean())
for lab, ann_drag in (("backtest as is", 0.0), ("minus 5%/yr", 0.05), ("minus 10%/yr", 0.10), ("minus 15%/yr", 0.15)):
    e2 = portfolio(T, drag=ann_drag / 252) if ann_drag else E; x = report(e2, lab)
    print(f"    {lab:<18} CAGR {x['ann']:>6.1f}%  Sharpe {x['sharpe']:>5.2f}  maxDD {x['mdd']:>5.0f}%  longest underwater {x['longest_dd_days']/365:>4.1f} yrs  losing years {x['neg_years']}/{x['n_years']}  worst 12m {x['roll_worst']:+.0f}%")
