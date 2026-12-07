"""Which signal should get a slot in a small, margin-limited futures account?  Live: the strongest volume spike first (VOLUME), and live it has done badly (capital picks -0.6% vs +3.4% for the signal-only ones on Dec 7).
Account (as live): Rs3.5L, about Rs8L notional per position, margin 18% of notional, a new position only if margin after it <= 80% of equity, at most 3 positions, broker square-off when equity < margin (largest
margin first, to 90%), exits = the live long rule (2 ATR stop and 4-ATR trail on closes), cost 0.10%.  NIFTY 50 names 2012-2026 (today's constituents).  Started in every month, run 12 months.
Rankings fixed BEFORE the run:  VOLUME (live) | LOW-RISK = smallest ATR % of price first (the smallest rupee loss at the 2-ATR stop on a fixed notional) | RANDOM (10 seeds, averaged).
Decision rule ('high conviction' only): switch the live ranking to LOW-RISK only if its median AND its 10th-percentile 12-month result beat both VOLUME and RANDOM in BOTH halves of the start months
(before / from 2019-07); otherwise keep VOLUME (no evidence-based reason to change)."""
import pickle
from pathlib import Path
import numpy as np
import pandas as pd

RES = Path("/opt/kronos_bot/research")
DD = pickle.load(open(RES / "idx_data_long.pkl", "rb"))
NIFTY = DD["idx"]["NIFTY"]["Close"]; NIFTY = NIFTY[~NIFTY.index.duplicated()]
CAP0, N, RATE, COST, SLOTS, FRAC, TARGET = 350_000.0, 800_000.0, 0.18, 0.001, 3, 0.80, 0.90
SPLIT = pd.Timestamp("2019-07-01")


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
SIGS = {}
for s, A in data.items():
    for i in np.where(A["sig"])[0]: SIGS.setdefault(A["idx"][i], []).append((A["vr"][i], A["atr"][i] / A["c"][i], s))


def sim(start_i, rank, rng=None):
    pos, realized, lo = {}, 0.0, CAP0
    for d in cal[start_i:start_i + 252]:
        exited = set()
        for sym in list(pos):
            p = pos[sym]; A = data[sym]; i = A["dmap"].get(d)
            if i is None: continue
            c = A["c"][i]; p["hc"] = max(p["hc"], c); p["last"] = c
            if c <= p["ep"] - 2 * p["ea"] or c < p["hc"] - 4 * A["atr"][i]:
                realized += N * (c / p["ep"] - 1) - COST * N; del pos[sym]; exited.add(sym)
        eq = CAP0 + realized + sum(N * (p["last"] / p["ep"] - 1) for p in pos.values())
        if eq < RATE * N * len(pos):                                        # broker square-off, largest margin first (constant notional: any order; take the oldest)
            for sym in sorted(pos, key=lambda x: pos[x]["d0"]):
                if RATE * N * len(pos) <= TARGET * eq: break
                p = pos.pop(sym); realized += N * (p["last"] / p["ep"] - 1) - COST * N; exited.add(sym)
                eq = CAP0 + realized + sum(N * (q["last"] / q["ep"] - 1) for q in pos.values())
        cands = [x for x in SIGS.get(d, ()) if x[2] not in pos and x[2] not in exited]
        if rank == "VOLUME": cands.sort(key=lambda x: -x[0])
        elif rank == "LOWRISK": cands.sort(key=lambda x: x[1])
        else: rng.shuffle(cands)
        for vr, atrp, sym in cands:
            if len(pos) >= SLOTS: break
            eq = CAP0 + realized + sum(N * (p["last"] / p["ep"] - 1) for p in pos.values())
            if RATE * N * (len(pos) + 1) > FRAC * eq: continue
            A = data[sym]; i = A["dmap"][d]; pos[sym] = dict(ep=A["c"][i], ea=A["atr"][i], hc=A["c"][i], last=A["c"][i], d0=d)
        for sym, p in pos.items():
            i = data[sym]["dmap"].get(d)
            if i is not None: p["last"] = data[sym]["c"][i]
        eq = CAP0 + realized + sum(N * (p["last"] / p["ep"] - 1) for p in pos.values()); lo = min(lo, eq)
    return (eq - CAP0) / CAP0 * 100, lo / CAP0 * 100


starts = [i for i, d in enumerate(cal) if (i == 0 or cal[i - 1].month != d.month) and i + 252 < len(cal)]
half = np.array([cal[i] < SPLIT for i in starts])
R = {"VOLUME": np.array([sim(i, "VOLUME") for i in starts]), "LOWRISK": np.array([sim(i, "LOWRISK") for i in starts])}
rnd = np.array([[sim(i, "RANDOM", np.random.default_rng(seed)) for i in starts] for seed in range(10)])     # seeds x starts x 2
R["RANDOM"] = rnd.mean(axis=0)
print(f"{len(starts)} start months, 12 months each, Rs3.5L account, Rs8L notional per position, margin 18%, entry <= 80% of equity, broker square-off\n")
print(f"  {'ranking':<10}{'median 12m %':>13}{'10th pct':>10}{'worst':>8}{'fell below 50%':>15}   {'H1 median / 10th':>18}   {'H2 median / 10th':>18}")
summ = {}
for k, X in R.items():
    h1, h2 = X[half], X[~half]
    summ[k] = (np.median(h1[:, 0]), np.percentile(h1[:, 0], 10), np.median(h2[:, 0]), np.percentile(h2[:, 0], 10))
    print(f"  {k:<10}{np.median(X[:, 0]):>+13.1f}{np.percentile(X[:, 0], 10):>+10.1f}{X[:, 0].min():>+8.0f}{(X[:, 1] < 50).mean() * 100:>14.0f}%   {summ[k][0]:>+8.1f} / {summ[k][1]:>+7.1f}   {summ[k][2]:>+8.1f} / {summ[k][3]:>+7.1f}")
lr, v, r = summ["LOWRISK"], summ["VOLUME"], summ["RANDOM"]
ok = all(lr[j] > v[j] and lr[j] > r[j] for j in range(4))
print("\n  random seeds' spread of the median (shows how much luck is in a ranking):", f"{np.median(rnd[:, :, 0], axis=1).min():+.1f} .. {np.median(rnd[:, :, 0], axis=1).max():+.1f}")
print(f"  LOW-RISK vs the rule: {'ADOPT' if ok else 'keep VOLUME (fails the high-conviction rule)'}")
