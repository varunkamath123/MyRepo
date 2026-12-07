"""Do stops that trigger on a TOUCH (like a resting stop-loss order) beat the live rule of judging the stop on the CLOSE?  The live book lost ~Rs17k of Rs103k on Dec 2 to fills below the stop level.
14.9y, NIFTY 50 names (today's constituents), the live long signal, cost 0.10% round trip.  Variants fixed BEFORE the run:
  V0 CLOSE   (live)  stop: close <= entry - 2 ATR -> exit at that close;  trail: close < highest close - 4 ATR -> exit at that close
  V1 TOUCH-STOP      stop on touch: low <= stop -> exit at the stop, or at the open if the day opened below it (gap); trail still on closes
  V2 TOUCH-BOTH      stop and trail both on touch: low <= level -> exit at the level, or at the open if it gapped through
Reported: per-trade expectancy / win% / avg loss, how far stop exits land beyond the stop level, 5-slot x 20% portfolio CAGR / Sharpe / maxDD, both halves (split 2019-07-01).
Decision rule ('high conviction' only): switch the live rule only if a touch variant has a HIGHER portfolio Sharpe in BOTH halves and its max drawdown is no more than 3 points worse; otherwise keep V0."""
import pickle
from pathlib import Path
import numpy as np
import pandas as pd

RES = Path("/opt/kronos_bot/research")
DD = pickle.load(open(RES / "idx_data_long.pkl", "rb"))
NIFTY = DD["idx"]["NIFTY"]["Close"]; NIFTY = NIFTY[~NIFTY.index.duplicated()]
COST = 0.001; SPLIT = pd.Timestamp("2019-07-01")


def prep(d):
    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna(); d = d[~d.index.duplicated()]
    pc = d.Close.shift(1); tr = pd.concat([d.High - d.Low, (d.High - pc).abs(), (d.Low - pc).abs()], axis=1).max(axis=1)
    A = dict(idx=d.index, o=d.Open.values, l=d.Low.values, c=d.Close.values, atr=tr.rolling(14).mean().values, hi20=d.High.rolling(20).max().shift(1).values,
             vr=(d.Volume / d.Volume.rolling(20).mean().shift(1)).values)
    A["sig"] = (d.Close.values > A["hi20"]) & (A["vr"] >= 1.5) & ~np.isnan(A["atr"]) & (d.Volume.values > 0)
    return A


def run(A, mode):
    o, l, c, atr, n = A["o"], A["l"], A["c"], A["atr"], len(A["c"]); out = []; pos = False; last = -1
    for t in range(n):
        if pos:
            stop = ep - 2 * ea; trail = hc - 4 * atr[t - 1]          # levels known before the day opens (trail from yesterday's highest close and ATR)
            px = why = None
            if mode == "V0":
                if c[t] <= stop: px, why = c[t], "STOP"
                elif c[t] < hc - 4 * atr[t]: px, why = c[t], "TRAIL"
            else:
                if l[t] <= stop: px, why = (o[t] if o[t] < stop else stop), "STOP"
                elif mode == "V2" and l[t] <= trail: px, why = (o[t] if o[t] < trail else trail), "TRAIL"
                elif mode == "V1" and c[t] < max(hc, c[t]) - 4 * atr[t]: px, why = c[t], "TRAIL"
            hc = max(hc, c[t])
            if why or t == n - 1:
                out.append((A["idx"][et], A["idx"][t], (px if px is not None else c[t]) / ep - 1 - COST, t - et, why or "OPEN", (px / stop - 1) if why == "STOP" else np.nan)); pos = False; last = t
            continue
        if A["sig"][t] and t != last: pos, ep, ea, et, hc = True, c[t], atr[t], t, c[t]
    return out


names = [s for s in DD["n50"] if s in DD["stocks"] and len(DD["stocks"][s]) > 300]
data = {s: prep(DD["stocks"][s]) for s in names}
CLS = pd.DataFrame({s: pd.Series(A["c"], index=A["idx"]) for s, A in data.items()})
res = {}
for m in ("V0", "V1", "V2"):
    rows = []
    for s in names: rows += [(s,) + r + (data[s]["vr"][data[s]["idx"].get_loc(r[0])],) for r in run(data[s], m)]
    T = pd.DataFrame(rows, columns=["sym", "entry", "exit", "ret", "held", "why", "beyond", "vr"]); res[m] = T[T.why != "OPEN"].copy()
cal = sorted(set(NIFTY.index) | set(pd.concat([T.entry for T in res.values()])) | set(pd.concat([T.exit for T in res.values()]))); CL = CLS.reindex(cal).ffill()


def portfolio(T):
    """5 slots x 20% of equity, strongest volume first; each trade's realised return is applied on its exit day (marks in between use closes)."""
    T = T.sort_values(["entry", "vr"], ascending=[True, False]); byday = {d: g for d, g in T.groupby("entry")}
    cash, pos, eqs = 1.0, [], []; days = [d for d in cal if d >= T.entry.min()]
    for d in days:
        keep = []
        for p in pos:
            if p["exit"] <= d: cash += p["stake"] * (1 + p["ret"])
            else: keep.append(p)
        pos = keep; eq = cash + sum(p["stake"] * CL.at[d, p["sym"]] / p["ep"] for p in pos)
        if d in byday:
            for _, r in byday[d].iterrows():
                if len(pos) >= 5: break
                st_ = 0.2 * eq; cash -= st_; pos.append(dict(sym=r.sym, exit=r.exit, ep=CL.at[d, r.sym], stake=st_, ret=r.ret))
        eqs.append(cash + sum(p["stake"] * CL.at[d, p["sym"]] / p["ep"] for p in pos))
    return pd.Series(eqs, index=days)


def stats_eq(e):
    r = e.pct_change().fillna(0); yrs = (e.index[-1] - e.index[0]).days / 365.25
    return ((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, r.mean() / r.std() * np.sqrt(252), ((e / e.cummax()) - 1).min() * 100


print(f"{'variant':<14}{'n':>6}{'win%':>6}{'exp%':>8}{'avg loss%':>10}{'stop exits':>11}{'beyond stop (median, worst)':>30}{'CAGR':>7}{'Sharpe':>8}{'maxDD':>7}{'Sharpe H1':>10}{'Sharpe H2':>10}{'maxDD H1':>9}{'maxDD H2':>9}")
out = {}
for m, T in res.items():
    E = portfolio(T); a = stats_eq(E); h1 = stats_eq(E[E.index < SPLIT]); h2 = stats_eq(E[E.index >= SPLIT]); out[m] = (a, h1, h2)
    st = T[T.why == "STOP"]; lo = T.ret[T.ret <= 0]
    print(f"{m:<14}{len(T):>6}{(T.ret>0).mean()*100:>6.0f}{T.ret.mean()*100:>+8.2f}{lo.mean()*100:>+10.2f}{len(st):>11}{st.beyond.median()*100:>+16.2f}% {st.beyond.min()*100:>+10.1f}%{a[0]:>7.1f}{a[1]:>8.2f}{a[2]:>7.0f}{h1[1]:>10.2f}{h2[1]:>10.2f}{h1[2]:>9.0f}{h2[2]:>9.0f}")
for m in ("V1", "V2"):
    ok = out[m][1][1] > out["V0"][1][1] and out[m][2][1] > out["V0"][2][1] and out[m][0][2] >= out["V0"][0][2] - 3
    print(f"  {m}: {'ADOPT (higher Sharpe in both halves, drawdown within 3 points)' if ok else 'keep V0 (fails the high-conviction rule)'}")
