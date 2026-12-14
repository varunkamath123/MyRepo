"""H45 (pre-registered in journal.md on 14 Dec 2026): do stock SHORTS add value on point-in-time NIFTY 50 membership, alone and in the same account?

Reuses the H44 harness (pit_lab.py): the same point-in-time prices and membership, window 2015-01-01 .. 2026-11-30, halves split at 2021-01-01,
0.10% cost, 5 slots x 20% of equity, strongest volume first. Entries only on days the stock is an index member; exits ignore membership.

Short rule = the live short shadow:
- Entry when the close is below the prior 20-day low and volume >= 1.5x the prior 20-day average.
- Exit at the first of: a close 2 ATR above entry, a close above the prior 10-day high, or 30 sessions.
- Short return = 1 - exit/entry - 0.10%. Hedged short = short return + NIFTY's return over the holding window.

Test A (alone): mean hedged return per short trade > 0 in BOTH halves.
Test B (same boat): long and short signals share the 5 slots; combined CAGR > long-only CAGR in BOTH halves and the combined max drawdown is
no more than 3 points worse than long-only over the full window.
Secondary, NOT in the pass bar: shorts only while NIFTY < its 200-day average (needs 200 bars of NIFTY history, so the gate is off until about Mar 2015).
Sanity: the long-only rebuild must reproduce H44's +4.2% CAGR.
Run on EC2:  cd /opt/kronos_bot/research && python pit_short_lab.py"""
import sys
sys.path.insert(0, "/opt/kronos_bot/research")
import numpy as np
import pandas as pd
import pit_lab as pl

P, NIFTY, W0, W1, SPLIT, COST = pl.P, pl.NIFTY, pl.W0, pl.W1, pl.SPLIT, pl.COST
N200 = NIFTY.rolling(200).mean()


def prep(d, allowed):
    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna(); d = d[~d.index.duplicated()]; d = d[d.index <= W1]
    pc = d.Close.shift(1); tr = pd.concat([d.High - d.Low, (d.High - pc).abs(), (d.Low - pc).abs()], axis=1).max(axis=1)
    A = dict(idx=d.index, c=d.Close.values, atr=tr.rolling(14).mean().values, hi20=d.High.rolling(20).max().shift(1).values,
             lo20=d.Low.rolling(20).min().shift(1).values, hi10=d.High.rolling(10).max().shift(1).values,
             vr=(d.Volume / d.Volume.rolling(20).mean().shift(1)).values)
    ok = ~np.isnan(A["atr"]) & (d.Volume.values > 0) & allowed(d.index) & (A["vr"] >= 1.5)
    A["sig"] = ok & (d.Close.values > A["hi20"])           # long signal (what pl.run reads)
    A["sigS"] = ok & (d.Close.values < A["lo20"])          # short signal
    below = (NIFTY.reindex(d.index).ffill() < N200.reindex(d.index).ffill()).values
    A["gate"] = below
    return A


def run_short(A, gated=False):
    c, atr, n = A["c"], A["atr"], len(A["c"]); out = []; pos = False; last = -1
    for t in range(n):
        if pos:
            if c[t] >= ep + 2 * ea or c[t] > A["hi10"][t] or t - et >= 30 or t == n - 1:
                out.append((A["idx"][et], A["idx"][t], A["vr"][et], c[et], c[t], t == n - 1)); pos = False; last = t
            continue
        if A["sigS"][t] and t != last and (not gated or A["gate"][t]): pos, ep, ea, et = True, c[t], atr[t], t
    return out


def frame(rows, side):
    T = pd.DataFrame(rows, columns=["sym", "entry", "exit", "vr", "ep", "xp", "open"])
    T = T[~T.open].copy(); T["side"] = side
    NF = NIFTY.reindex(sorted(set(NIFTY.index) | set(T.entry) | set(T.exit))).ffill()
    mkt = NF.loc[T.exit].values / NF.loc[T.entry].values - 1
    T["ret"] = (T.xp / T.ep - 1) - COST if side == 1 else (1 - T.xp / T.ep) - COST
    T["hedged"] = T.ret - mkt if side == 1 else T.ret + mkt
    return T


def portfolio(T, CLS, max_pos=5, w=0.20):
    cal = sorted(d for d in (set(NIFTY.index) | set(T.entry) | set(T.exit)) if W0 <= d <= W1); CL = CLS.reindex(cal).ffill()
    T = T.sort_values(["entry", "vr"], ascending=[True, False]); byday = {d: g for d, g in T.groupby("entry")}

    def val(p, d):
        r = CL.at[d, p["sym"]] / p["ep"]
        return p["stake"] * (r if p["side"] == 1 else 2 - r)
    cash, pos, eqs = 1.0, [], []
    for d in cal:
        keep = []
        for p in pos:
            if p["exit"] <= d: cash += val(p, d) * (1 - COST)
            else: keep.append(p)
        pos = keep
        equity = cash + sum(val(p, d) for p in pos)
        if d in byday:
            for _, r in byday[d].iterrows():
                if len(pos) >= max_pos: break
                stake = w * equity; cash -= stake; pos.append(dict(sym=r.sym, side=r.side, exit=r.exit, ep=CL.at[d, r.sym], stake=stake))
        eqs.append(cash + sum(val(p, d) for p in pos))
    return pd.Series(eqs, index=cal)


def main():
    SP = P["spells"]
    data = {s: prep(P["stocks"][s], pl.member_mask(s)) for s in SP.current_symbol.unique() if s in P["stocks"]}
    CLS = pd.DataFrame({s: pd.Series(A["c"], index=A["idx"]) for s, A in data.items()})
    rows_l, rows_s, rows_g = [], [], []
    for s, A in data.items():
        rows_l += [(s,) + r for r in pl.run(A)]
        rows_s += [(s,) + r for r in run_short(A)]
        rows_g += [(s,) + r for r in run_short(A, gated=True)]
    TL, TS, TG = frame(rows_l, 1), frame(rows_s, -1), frame(rows_g, -1)
    halves = (("H1 2015-2020", W0, SPLIT - pd.Timedelta(days=1)), ("H2 2021-2026", SPLIT, W1), ("FULL", W0, W1))
    print(f"H45 shorts on point-in-time membership; window {W0.date()} .. {W1.date()}; {len(data)} priced companies; trades: long {len(TL)}, short {len(TS)}, short gated {len(TG)}\n")
    print("TEST A (alone, per trade; hedged = short + NIFTY over the same window)")
    print(f"  {'':<14}{'period':<14}{'trades':>7}{'raw net%':>9}{'hedged%':>9}{'t(hedged)':>10}{'win%':>6}")
    okA = {}
    for lab, T in (("SHORT", TS), ("SHORT gated", TG)):
        for hl, a, b in halves:
            t = T[(T.entry >= a) & (T.entry <= b)]
            print(f"  {lab:<14}{hl:<14}{len(t):>7}{t.ret.mean() * 100:>+9.2f}{t.hedged.mean() * 100:>+9.2f}{pl.tstat(t.hedged):>10.2f}{(t.ret > 0).mean() * 100:>6.0f}")
            if lab == "SHORT" and hl != "FULL": okA[hl] = t.hedged.mean() > 0
    leave = set(SP[pd.to_datetime(SP.end) <= W1].current_symbol)
    tl = TS[TS.sym.isin(leave)]; ts = TS[~TS.sym.isin(leave)]
    print(f"  short trades in names that later LEFT the index: n={len(tl)}, raw {tl.ret.mean() * 100:+.2f}%, hedged {tl.hedged.mean() * 100:+.2f}%  |  still members: n={len(ts)}, raw {ts.ret.mean() * 100:+.2f}%, hedged {ts.hedged.mean() * 100:+.2f}%")
    print("\nTEST B (one 5-slot portfolio; long and short signals share the slots)")
    eq = {"LONG only": portfolio(TL, CLS), "LONG + SHORT": portfolio(pd.concat([TL, TS]), CLS), "LONG + SHORT gated": portfolio(pd.concat([TL, TG]), CLS)}
    nb = NIFTY[(NIFTY.index >= W0) & (NIFTY.index <= W1)]
    print(f"  {'':<20}{'period':<14}{'CAGR%':>7}{'Sharpe':>8}{'maxDD%':>8}")
    res = {}
    for lab, E in eq.items():
        for hl, a, b in halves:
            e = E[(E.index >= a) & (E.index <= b)]; s = pl.seg(e); res[(lab, hl)] = s
            print(f"  {lab:<20}{hl:<14}{s['cagr']:>+7.1f}{s['sharpe']:>8.2f}{s['mdd']:>8.0f}")
    for hl, a, b in halves:
        k = pl.seg(nb[(nb.index >= a) & (nb.index <= b)]); print(f"  {'NIFTY':<20}{hl:<14}{k['cagr']:>+7.1f}{k['sharpe']:>8.2f}{k['mdd']:>8.0f}")
    base = res[("LONG only", "FULL")]["cagr"]
    print(f"\n  sanity: long-only rebuild CAGR {base:+.1f}% (H44 reported +4.2%)")
    okB = (res[("LONG + SHORT", "H1 2015-2020")]["cagr"] > res[("LONG only", "H1 2015-2020")]["cagr"]
           and res[("LONG + SHORT", "H2 2021-2026")]["cagr"] > res[("LONG only", "H2 2021-2026")]["cagr"]
           and res[("LONG + SHORT", "FULL")]["mdd"] >= res[("LONG only", "FULL")]["mdd"] - 3)
    a_ok = all(okA.values())
    print(f"\nH45 VERDICT (pre-registered)  A (hedged > 0 in both halves): H1 {'pass' if okA['H1 2015-2020'] else 'FAIL'}, H2 {'pass' if okA['H2 2021-2026'] else 'FAIL'}"
          f"  |  B (combined CAGR > long-only in both halves, maxDD within 3 pts): {'pass' if okB else 'FAIL'}  ->  {'PASS' if (a_ok and okB) else 'FAIL'}")
    print("  (gated variant is secondary and not part of the pass bar)")


if __name__ == "__main__":
    main()
