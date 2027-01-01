"""H47: does selling at +7% / +8% beat the live exits? Point-in-time NIFTY 50 members, 2015-2026 (H44's data and portfolio rule).
Run on EC2:  cd /opt/kronos_bot/research && python pit_tp_lab.py"""
import sys
import numpy as np
import pandas as pd
import pit_lab as L

LEVELS = tuple(float(x) for x in sys.argv[1:]) or (0.07, 0.08)     # extra levels on the command line are a robustness check, not a new choice


def run_with(tp):
    def run(A):
        c, atr, n = A["c"], A["atr"], len(A["c"]); out = []; pos = False; last = -1
        for t in range(n):
            if pos:
                hc = max(hc, c[t])
                if c[t] <= ep - 2 * ea or c[t] < hc - 4 * atr[t] or (tp and c[t] >= ep * (1 + tp)) or t == n - 1:
                    out.append((A["idx"][et], A["idx"][t], A["vr"][et], c[et], c[t], t == n - 1)); pos = False; last = t
                continue
            if A["sig"][t] and t != last: pos, ep, ea, et, hc = True, c[t], atr[t], t, c[t]
        return out
    return run


SP = L.SP
universe = {s: L.member_mask(s) for s in SP.current_symbol.unique() if s in L.P["stocks"]}
halves = (("2015-2020", L.W0, L.SPLIT - pd.Timedelta(days=1)), ("2021-2026", L.SPLIT, L.W1), ("FULL", L.W0, L.W1))
res = {}
print(f"  {'exit rule':<22}{'period':<11}{'trades':>7}{'mean net%':>10}{'win%':>6}{'CAGR%':>8}{'maxDD%':>8}")
for name, tp in (("live (trail only)", None),) + tuple((f"take profit +{int(x * 100)}%", x) for x in LEVELS):
    L.run = run_with(tp)
    T, CLS = L.trades(universe); E = L.portfolio(T, CLS)
    for hl, a, b in halves:
        t = T[(T.entry >= a) & (T.entry <= b)]; e = E[(E.index >= a) & (E.index <= b)]; s = L.seg(e)
        res[(name, hl)] = s["cagr"]
        print(f"  {name:<22}{hl:<11}{len(t):>7}{t.ret.mean() * 100:>+10.2f}{(t.ret > 0).mean() * 100:>6.0f}{s['cagr']:>+8.1f}{s['mdd']:>8.0f}")

# What happened after a live-rule trade first closed at +7% / +8%?
data = {s: L.prep(L.P["stocks"][s], fn) for s, fn in universe.items()}
live = run_with(None)
for x in LEVELS:
    more = []
    for s, A in data.items():
        pos = {d: i for i, d in enumerate(A["idx"])}
        for entry, exit_, vr, ep, xp, still_open in live(A):
            if still_open:
                continue
            i, j = pos[entry], pos[exit_]
            hit = next((k for k in range(i + 1, j + 1) if A["c"][k] >= ep * (1 + x)), None)
            if hit is not None:
                more.append((xp / A["c"][hit] - 1, (max(A["c"][hit:j + 1]) / A["c"][hit] - 1)))
    m = np.array(more)
    print(f"\n  trades that closed at +{int(x * 100)}% or better: {len(m)}. From that close to the live rule's exit: mean {m[:, 0].mean() * 100:+.2f}%, median {np.median(m[:, 0]) * 100:+.2f}%, "
          f"ended higher {(m[:, 0] > 0).mean() * 100:.0f}%; best further close seen: median {np.median(m[:, 1]) * 100:+.1f}%, +10% or more in {(m[:, 1] >= 0.10).mean() * 100:.0f}%")

base = "live (trail only)"
for x in LEVELS:
    n = f"take profit +{int(x * 100)}%"
    ok = all(res[(n, h)] > res[(base, h)] for h in ("2015-2020", "2021-2026"))
    print(f"H47 {n}: {'PASS' if ok else 'FAIL'} (needs higher CAGR than the live exits in both halves)")
