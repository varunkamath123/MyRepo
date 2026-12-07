"""Audit C3 / H44, step 2: does Book B's long rule keep its edge when only POINT-IN-TIME NIFTY 50 members can be entered?
Pre-registered in journal.md (H44) on 7 Dec 2026 before any point-in-time data was loaded.

Rule: exactly portfolio_stress.py.
- Entry: close > prior 20-day high on volume >= 1.5x the prior 20-day average.
- Exits: 2-ATR stop, 4-ATR trail from the highest close, no time cap.
- 0.10% round trip.
- Portfolio: 5 slots x 20% of equity, strongest volume first.

Point-in-time (PIT) universe: an ENTRY is allowed only on a day the stock is an index member; exits ignore membership.
Comparison (SURV): today's 50 members, entries on any day. This is the survivorship-biased design of the earlier research.
Both use the same price download (pit_data.pkl) over the same window, 2015-01-01 .. 2026-11-30.

PASS (both halves of entry dates / equity curve, 2015-01..2020-12 and 2021-01..2026-11):
- portfolio CAGR > NIFTY (price index) CAGR, AND
- mean per-trade return in excess of NIFTY over the same holding window > 0.
Run on EC2:  cd /opt/kronos_bot/repo && python futures_v2/research/pit_lab.py"""
import pickle
from pathlib import Path
import numpy as np
import pandas as pd

RES = Path("/opt/kronos_bot/research")
P = pickle.load(open(RES / "pit_data.pkl", "rb"))
W0, W1, SPLIT = pd.Timestamp("2015-01-01"), pd.Timestamp("2026-11-30"), pd.Timestamp("2021-01-01")
COST = 0.001
NIFTY = P["nifty"]["Close"]; NIFTY = NIFTY[~NIFTY.index.duplicated()]
SP = P["spells"]


def prep(d, allowed):
    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna(); d = d[~d.index.duplicated()]; d = d[d.index <= W1]
    pc = d.Close.shift(1); tr = pd.concat([d.High - d.Low, (d.High - pc).abs(), (d.Low - pc).abs()], axis=1).max(axis=1)
    A = dict(idx=d.index, c=d.Close.values, atr=tr.rolling(14).mean().values, hi20=d.High.rolling(20).max().shift(1).values,
             vr=(d.Volume / d.Volume.rolling(20).mean().shift(1)).values)
    A["sig"] = (d.Close.values > A["hi20"]) & (A["vr"] >= 1.5) & ~np.isnan(A["atr"]) & (d.Volume.values > 0) & allowed(d.index)
    return A


def run(A):                                  # identical to portfolio_stress.run
    c, atr, n = A["c"], A["atr"], len(A["c"]); out = []; pos = False; last = -1
    for t in range(n):
        if pos:
            hc = max(hc, c[t])
            if c[t] <= ep - 2 * ea or c[t] < hc - 4 * atr[t] or t == n - 1:
                out.append((A["idx"][et], A["idx"][t], A["vr"][et], c[et], c[t], t == n - 1)); pos = False; last = t
            continue
        if A["sig"][t] and t != last: pos, ep, ea, et, hc = True, c[t], atr[t], t, c[t]
    return out


def member_mask(sym):
    g = SP[SP.current_symbol == sym]
    def f(idx):
        m = np.zeros(len(idx), bool)
        for _, r in g.iterrows(): m |= (idx >= pd.Timestamp(r.start)) & (idx < pd.Timestamp(r.end))
        return m & (idx >= W0) & (idx <= W1)
    return f


def window_only(idx): return np.asarray((idx >= W0) & (idx <= W1))


def trades(universe):
    data = {s: prep(P["stocks"][s], fn) for s, fn in universe.items()}
    rows = []
    for s, A in data.items(): rows += [(s,) + r for r in run(A)]
    T = pd.DataFrame(rows, columns=["sym", "entry", "exit", "vr", "ep", "xp", "open"])
    T = T[~T.open].copy()
    NF = NIFTY.reindex(sorted(set(NIFTY.index) | set(T.entry) | set(T.exit))).ffill()
    T["ret"] = (T.xp / T.ep - 1) - COST
    T["exc"] = T.ret - (NF.loc[T.exit].values / NF.loc[T.entry].values - 1)
    CLS = pd.DataFrame({s: pd.Series(A["c"], index=A["idx"]) for s, A in data.items()})
    return T, CLS


def portfolio(T, CLS, max_pos=5, w=0.20):     # identical to portfolio_stress.portfolio (no drag)
    cal = sorted(d for d in (set(NIFTY.index) | set(T.entry) | set(T.exit)) if W0 <= d <= W1); CL = CLS.reindex(cal).ffill()
    T = T.sort_values(["entry", "vr"], ascending=[True, False]); byday = {d: g for d, g in T.groupby("entry")}
    cash, pos, eqs = 1.0, [], []
    for d in cal:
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
    return pd.Series(eqs, index=cal)


def seg(e):
    yrs = (e.index[-1] - e.index[0]).days / 365.25; r = e.pct_change().dropna()
    return dict(cagr=((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, sharpe=r.mean() / r.std() * np.sqrt(252), mdd=(e / e.cummax() - 1).min() * 100)


def tstat(x): return x.mean() / (x.std(ddof=1) / np.sqrt(len(x))) if len(x) > 2 else float("nan")


def main():
    print(f"H44 point-in-time test. Membership: marketcalls/india-index-pit-universe @ {P['src_commit'][:10]}; window {W0.date()} .. {W1.date()}; split {SPLIT.date()}")
    C = P["coverage"]; print(f"price coverage of member-days {C.with_bars.sum() / C.sessions.sum() * 100:.2f}%; unpriced: "
                           + ", ".join(f"{r.company} ({r.start}..{r.end})" for _, r in C[C.with_bars == 0].iterrows()))
    today = sorted(SP[pd.to_datetime(SP.end) > W1].current_symbol)
    pit_u = {s: member_mask(s) for s in SP.current_symbol.unique() if s in P["stocks"]}
    surv_u = {s: window_only for s in today if s in P["stocks"]}
    print(f"PIT universe {len(pit_u)} priced companies (ever members); SURV universe {len(surv_u)} (today's members)\n")
    nb = NIFTY[(NIFTY.index >= W0) & (NIFTY.index <= W1)]
    halves = (("H1 2015-2020", W0, SPLIT - pd.Timedelta(days=1)), ("H2 2021-2026", SPLIT, W1), ("FULL", W0, W1))
    res = {}
    for lab, U in (("PIT", pit_u), ("SURV", surv_u)):
        T, CLS = trades(U); E = portfolio(T, CLS); res[lab] = (T, E)
    print(f"  {'':<6}{'period':<14}{'trades':>7}{'mean net%':>10}{'xs NIFTY%':>10}{'t(xs)':>7}{'win%':>6}  |{'CAGR%':>7}{'NIFTY%':>8}{'Sharpe':>7}{'NIFTY':>6}{'maxDD%':>8}{'NIFTY':>7}")
    verdict = {}
    for lab in ("PIT", "SURV"):
        T, E = res[lab]
        for hl, a, b in halves:
            t = T[(T.entry >= a) & (T.entry <= b)]; e = E[(E.index >= a) & (E.index <= b)]; nn = nb[(nb.index >= a) & (nb.index <= b)]
            s, k = seg(e), seg(nn)
            print(f"  {lab:<6}{hl:<14}{len(t):>7}{t.ret.mean() * 100:>+10.2f}{t.exc.mean() * 100:>+10.2f}{tstat(t.exc):>7.2f}{(t.ret > 0).mean() * 100:>6.0f}  |"
                  f"{s['cagr']:>+7.1f}{k['cagr']:>+8.1f}{s['sharpe']:>7.2f}{k['sharpe']:>6.2f}{s['mdd']:>8.0f}{k['mdd']:>7.0f}")
            if hl != "FULL": verdict[(lab, hl)] = (s["cagr"] > k["cagr"]) and (t.exc.mean() > 0)
        print()
    Tp = res["PIT"][0]; leavers = set(SP[pd.to_datetime(SP.end) <= W1].current_symbol) - set(today)
    tl, ts = Tp[Tp.sym.isin(leavers)], Tp[~Tp.sym.isin(leavers)]
    print(f"  PIT trades in names that later LEFT the index: n={len(tl)}, mean net {tl.ret.mean() * 100:+.2f}%, xs NIFTY {tl.exc.mean() * 100:+.2f}%  |  "
          f"in names still members: n={len(ts)}, mean net {ts.ret.mean() * 100:+.2f}%, xs {ts.exc.mean() * 100:+.2f}%")
    Ts = res["SURV"][0]
    print(f"  survivorship bias (SURV - PIT, full window): per trade {(Ts.ret.mean() - Tp.ret.mean()) * 100:+.2f} pts; "
          f"CAGR {seg(res['SURV'][1])['cagr'] - seg(res['PIT'][1])['cagr']:+.1f} pts/yr")
    ok = verdict[("PIT", "H1 2015-2020")] and verdict[("PIT", "H2 2021-2026")]
    print(f"\nH44 VERDICT (pre-registered: PIT portfolio CAGR > NIFTY AND mean per-trade excess > 0, in BOTH halves): "
          f"H1 {'pass' if verdict[('PIT', 'H1 2015-2020')] else 'FAIL'}, H2 {'pass' if verdict[('PIT', 'H2 2021-2026')] else 'FAIL'}  ->  {'PASS' if ok else 'FAIL'}")
    print("  (benchmark = NIFTY price index; C4 will re-judge against the total-return index, about 1-1.5%/yr harder)")


if __name__ == "__main__":
    main()
