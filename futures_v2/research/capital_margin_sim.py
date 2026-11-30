"""The capital ledger as a REAL Rs3.5L account: margin, margin calls and drawdowns.  The live paper book gives each of 3 slots one lot (about Rs8L notional) with no margin test; the broker's margin calculator (Nov 30) asks ~18% of notional
(Rs457k for the three live capital positions = 131% of Rs3.5L).  Replay 2012-2026 (NIFTY 50 names, today's constituents -> flattered; the live signal and the live long exit: 2 ATR stop, 4-ATR trail, no cap, 0.10% cost) with a constant Rs8L notional per
position and the account equity = Rs3.5L + realised + open P&L marked daily.  MARGIN CALL = equity below the margin required by the open positions (18% of notional); WIPE-OUT = equity <= 0.  (The real broker would square off positions at a shortfall;
here the day is only counted, so the drawdowns are if anything shown too kindly.)
Variants (fixed BEFORE the run): AS DESIGNED = up to 3 positions, no margin test (what the paper book does); then the same 3 slots but a new entry only if the margin after it is <= 100% / 80% / 60% of equity; and 2 slots, 1 slot (both with the 80% test).
Reported: positions actually held on average, total Rs P&L, minimum equity, worst drawdown in Rs and as % of the Rs3.5L start and of the peak equity, number of days (and episodes) in margin shortfall, wipe-outs, the worst single day, and the calendar years that lost money."""
import pickle
from pathlib import Path
import numpy as np
import pandas as pd

RES = Path("/opt/kronos_bot/research")
DD = pickle.load(open(RES / "idx_data_long.pkl", "rb"))
NIFTY = DD["idx"]["NIFTY"]["Close"]; NIFTY = NIFTY[~NIFTY.index.duplicated()]
CAP0, N, RATE, COST = 350_000.0, 800_000.0, 0.18, 0.001


def prep(d):
    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna(); d = d[~d.index.duplicated()]
    pc = d.Close.shift(1); tr = pd.concat([d.High - d.Low, (d.High - pc).abs(), (d.Low - pc).abs()], axis=1).max(axis=1)
    A = dict(idx=d.index, c=d.Close.values, atr=tr.rolling(14).mean().values, hi20=d.High.rolling(20).max().shift(1).values,
             vr=(d.Volume / d.Volume.rolling(20).mean().shift(1)).values)
    A["sig"] = (d.Close.values > A["hi20"]) & (A["vr"] >= 1.5) & ~np.isnan(A["atr"]) & (d.Volume.values > 0)
    A["dmap"] = {t: i for i, t in enumerate(d.index)}
    return A


names = [s for s in DD["n50"] if s in DD["stocks"] and len(DD["stocks"][s]) > 300]
data = {s: prep(DD["stocks"][s]) for s in names}
cal = list(NIFTY.index[NIFTY.index >= pd.Timestamp("2012-04-01")])


def sim(slots, f):
    pos, realized, E, M, held, wiped = {}, 0.0, [], [], [], None
    for d in cal:
        exited = set()
        for sym in list(pos):
            p = pos[sym]; A = data[sym]; i = A["dmap"].get(d)
            if i is None: continue
            c = A["c"][i]; p["hc"] = max(p["hc"], c); p["last"] = c
            if c <= p["ep"] - 2 * p["ea"] or c < p["hc"] - 4 * A["atr"][i]:
                realized += N * (c / p["ep"] - 1) - COST * N; del pos[sym]; exited.add(sym)
        cands = sorted(((A["vr"][A["dmap"][d]], s) for s, A in data.items() if d in A["dmap"] and A["sig"][A["dmap"][d]] and s not in pos and s not in exited), reverse=True)
        for vr, sym in cands:
            if len(pos) >= slots: break
            eq = CAP0 + realized + sum(N * (p["last"] / p["ep"] - 1) for p in pos.values())
            if f is not None and RATE * N * (len(pos) + 1) > f * eq: continue
            A = data[sym]; i = A["dmap"][d]; pos[sym] = dict(ep=A["c"][i], ea=A["atr"][i], hc=A["c"][i], last=A["c"][i])
        for sym, p in pos.items():
            i = data[sym]["dmap"].get(d)
            if i is not None: p["last"] = data[sym]["c"][i]
        eq = CAP0 + realized + sum(N * (p["last"] / p["ep"] - 1) for p in pos.values())
        E.append(eq); M.append(RATE * N * len(pos)); held.append(len(pos))
        if eq <= 0: wiped = d; break
    idx = cal[:len(E)]
    return pd.Series(E, index=idx), pd.Series(M, index=idx), pd.Series(held, index=idx), wiped


VARS = [("AS DESIGNED: 3 slots, no margin test", 3, None), ("3 slots, entry only if margin <= 100% of equity", 3, 1.0), ("3 slots, entry only if margin <= 80% of equity", 3, 0.8),
        ("3 slots, entry only if margin <= 60% of equity", 3, 0.6), ("2 slots, margin <= 80% of equity", 2, 0.8), ("1 slot", 1, 0.8)]
print(f"Rs{CAP0:,.0f} account, Rs{N:,.0f} notional per position, margin {RATE:.0%} of notional, {cal[0].date()} -> {cal[-1].date()}\n")
print(f"  {'variant':<50}{'avg held':>9}{'total Rs P&L':>14}{'min equity':>12}{'maxDD Rs':>11}{'maxDD % of Rs3.5L':>19}{'maxDD % of peak':>16}{'margin-call days':>17}{'episodes':>9}{'wiped out':>11}{'worst day Rs':>13}{'losing yrs':>11}")
for name, slots, f in VARS:
    E, M, H, wiped = sim(slots, f); dd = E - E.cummax(); short = E < M
    ep = int(((short.astype(int).diff().fillna(0)) == 1).sum() + (1 if short.iloc[0] else 0)); day = E.diff().min()
    ye = E.resample("YE").last().diff(); ye.iloc[0] = E.resample("YE").last().iloc[0] - CAP0
    print(f"  {name:<50}{H.mean():>9.2f}{E.iloc[-1] - CAP0:>+14,.0f}{E.min():>12,.0f}{dd.min():>+11,.0f}{dd.min() / CAP0 * 100:>+19.0f}{((E / E.cummax()) - 1).min() * 100:>+16.0f}{int(short.sum()):>17}{ep:>9}{('YES ' + str(wiped.date())) if wiped else 'no':>11}{day:>+13,.0f}{int((ye < 0).sum()):>8}/{len(ye)}")
E, M, H, wiped = sim(3, None)
print("\n  AS DESIGNED, by year: equity at year end (Rs) and days in margin shortfall that year:")
short = (E < M); yy = E.resample("YE").last(); sd = short.groupby(short.index.year).sum()
print("    " + "  ".join(f"{y.year}: {v:,.0f} ({int(sd.get(y.year, 0))}d)" for y, v in yy.items()))


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# PART 2: what would SOMEONE WHO STARTS WITH Rs3.5L at a random month have lived through?  Start the account on the first session of every month 2012-04 .. 2025-10, run 12 months, same rules.
# Fixed before the run: 3 variants (AS DESIGNED, margin <= 80% of equity, 1 slot).  Reported over all start months: the median / 10th / 90th percentile of the 12-month result as a % of the Rs3.5L,
# the lowest equity reached within the year, the share of starts that met a margin call, fell below 50% of the starting capital, or were wiped out.
SIGS = {}
for s, A in data.items():
    for i in np.where(A["sig"])[0]: SIGS.setdefault(A["idx"][i], []).append((A["vr"][i], s))
for d in SIGS: SIGS[d].sort(reverse=True)


def sim2(start_i, horizon, slots, f):
    pos, realized, lo, calls, wiped = {}, 0.0, CAP0, 0, False
    for d in cal[start_i:start_i + horizon]:
        exited = set()
        for sym in list(pos):
            p = pos[sym]; A = data[sym]; i = A["dmap"].get(d)
            if i is None: continue
            c = A["c"][i]; p["hc"] = max(p["hc"], c); p["last"] = c
            if c <= p["ep"] - 2 * p["ea"] or c < p["hc"] - 4 * A["atr"][i]:
                realized += N * (c / p["ep"] - 1) - COST * N; del pos[sym]; exited.add(sym)
        for vr, sym in SIGS.get(d, ()):
            if len(pos) >= slots: break
            if sym in pos or sym in exited: continue
            eq = CAP0 + realized + sum(N * (p["last"] / p["ep"] - 1) for p in pos.values())
            if f is not None and RATE * N * (len(pos) + 1) > f * eq: continue
            A = data[sym]; i = A["dmap"][d]; pos[sym] = dict(ep=A["c"][i], ea=A["atr"][i], hc=A["c"][i], last=A["c"][i])
        for sym, p in pos.items():
            i = data[sym]["dmap"].get(d)
            if i is not None: p["last"] = data[sym]["c"][i]
        eq = CAP0 + realized + sum(N * (p["last"] / p["ep"] - 1) for p in pos.values())
        lo = min(lo, eq)
        if eq < RATE * N * len(pos): calls += 1
        if eq <= 0: wiped = True; eq = 0.0; break
    return (eq - CAP0) / CAP0 * 100, lo / CAP0 * 100, calls, wiped


starts = [i for i, d in enumerate(cal) if (i == 0 or cal[i - 1].month != d.month) and d >= pd.Timestamp("2012-04-01") and i + 252 < len(cal)]
print(f"\nPART 2  {len(starts)} start months, 12 months each, Rs{CAP0:,.0f} account\n")
print(f"  {'variant':<46}{'12m result % of capital: 10th':>30}{'median':>8}{'90th':>7}{'worst':>7}{'lowest equity % (median / worst)':>36}{'met a margin call':>19}{'fell below 50%':>16}{'wiped out':>11}")
for name, slots, f in (("AS DESIGNED: 3 slots, no margin test", 3, None), ("3 slots, margin <= 80% of equity (~1-2 held)", 3, 0.8), ("1 slot", 1, 0.8)):
    R = np.array([sim2(i, 252, slots, f) for i in starts], dtype=float)
    print(f"  {name:<46}{np.percentile(R[:, 0], 10):>+30.0f}{np.median(R[:, 0]):>+8.0f}{np.percentile(R[:, 0], 90):>+7.0f}{R[:, 0].min():>+7.0f}{np.median(R[:, 1]):>22.0f} / {R[:, 1].min():<10.0f}{(R[:, 2] > 0).mean() * 100:>16.0f}%{(R[:, 1] < 50).mean() * 100:>15.0f}%{R[:, 3].mean() * 100:>10.0f}%")
