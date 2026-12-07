# -*- coding: utf-8 -*-
"""Would a tighter regime gate have kept the strategy out of the bad stretches?  14 years of BANKNIFTY daily bars.

Run:  python regime_gate_review.py [trades_dir_with_bnf_trades_*.jsonl]      (reads research/data/banknifty_daily.csv)

THE LIVE GATE (bnf_strategy.hot_regime): the PREVIOUS session's realised vol is above the median of the 60 sessions before it.
It looks at ONE session, not an average of recent ones. Daily proxy here: rv = ln(High/Low).

QUESTION, fixed before the first run (2026-12-07): among the days the live gate calls HOT, does an extra condition separate better
sessions from worse ones? Extra conditions (each is ANDed onto the live gate):
  V1  mean rv of the last 3 sessions above the 60-session median      (recent vol, not just yesterday's)
  V2  mean rv of the last 5 sessions above the 60-session median
  V3  yesterday's rv above 1.25 x the median                           (a stricter hot threshold)
  V4  yesterday TRENDED (|close-open| / (high-low) >= 0.5)             (yesterday was not a reversal / whipsaw day)
OUTCOME for the session being gated: best = max(High-Open, Open-Low)/Open (%), what a perfect direction oracle could reach.
Secondary: efficiency = |close-open| / (high-low), how much of the range was a one-way move.
STATISTIC: mean(best | HOT and variant true) - mean(best | HOT and variant false), 95% -> Bonferroni (4 variants) 98.75% interval,
resampled by CALENDAR MONTH (sessions inside a month share a regime).
ADOPTION RULE: a variant is worth a live paper test only if the interval's lower bound is > 0, the point estimate is > 0 in BOTH halves
(split 2019-07-01), the DROPPED group has >= 150 sessions and the kept group is >= 40% of the HOT days. Otherwise: no change.
CAVEATS: daily bars, so this tests whether the next session offers a bigger / cleaner move, not whether the 5-minute rules profit from it;
rv is a high-low proxy for the live 5-minute return std.  The overlay on the live trades is DESCRIPTIVE (36 trades, in-sample).
"""
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RNG = np.random.default_rng(23)
START = '2012-01-01'
SPLIT = pd.Timestamp('2019-07-01')
BE = 0.51
ALPHA = 0.05 / 4


def load():
    d = pd.read_csv(os.path.join(HERE, 'data', 'banknifty_daily.csv'), parse_dates=['Date']).set_index('Date')
    return d[~d.index.duplicated()].sort_index()


def build(b):
    d = b.copy()
    d['rv'] = np.log(d.High / d.Low) * 100
    d['eff'] = (d.Close - d.Open).abs() / (d.High - d.Low).replace(0, np.nan)
    d['best'] = np.maximum(d.High - d.Open, d.Open - d.Low) / d.Open * 100
    d['range'] = (d.High - d.Low) / d.Open * 100
    # every gate for session t uses sessions up to t-1 only
    med = d.rv.shift(1).rolling(60).median().shift(1)            # median of the 60 sessions BEFORE yesterday
    p = d.rv.shift(1)
    d['A'] = p > med
    d['V1'] = d.rv.shift(1).rolling(3).mean() > med
    d['V2'] = d.rv.shift(1).rolling(5).mean() > med
    d['V3'] = p > 1.25 * med
    d['V4'] = d.eff.shift(1) >= 0.5
    d['ok'] = med.notna()
    return d


def month_boot(df, flag, col='best', n=6000):
    g = df.groupby(df.index.to_period('M'))
    sk = g.apply(lambda x: x.loc[x[flag], col].sum()).values
    nk = g.apply(lambda x: x[flag].sum()).values
    sd = g.apply(lambda x: x.loc[~x[flag], col].sum()).values
    nd = g.apply(lambda x: (~x[flag]).sum()).values
    out = []
    for _ in range(n):
        i = RNG.integers(0, len(sk), len(sk))
        if nk[i].sum() == 0 or nd[i].sum() == 0:
            continue
        out.append(sk[i].sum() / nk[i].sum() - sd[i].sum() / nd[i].sum())
    return np.percentile(out, [ALPHA / 2 * 100, 50, (1 - ALPHA / 2) * 100])


def diff(df, flag, col='best'):
    k, dr = df[df[flag]], df[~df[flag]]
    return k[col].mean() - dr[col].mean(), len(k), len(dr)


def main(trades_dir=None):
    d = build(load())
    d = d[(d.index >= START) & d.ok].copy()
    hot = d[d.A].copy()
    print(f'sessions {len(d)} ({d.index[0].date()}..{d.index[-1].date()}); live gate HOT on {len(hot)} ({len(hot) / len(d) * 100:.0f}%)')
    print(f'reference: next-session best-move, HOT {hot.best.mean():.3f}%  vs NOT hot {d[~d.A].best.mean():.3f}%  '
          f'(oracle reaches {BE}% on {np.mean(hot.best >= BE) * 100:.0f}% of HOT days)\n')
    print(f'{"variant":<44}{"kept":>6}{"dropped":>8}{"kept best":>11}{"drop best":>11}{"diff":>8}   {"98.75% CI (month blocks)":<26}{"h1":>7}{"h2":>7}{"eff diff":>9}  verdict')
    for v, label in (('V1', 'mean rv of last 3 sessions > median'), ('V2', 'mean rv of last 5 sessions > median'),
                     ('V3', 'yesterday rv > 1.25 x median'), ('V4', 'yesterday trended (eff >= 0.5)')):
        df = hot.copy()
        df[v] = df[v].astype(bool)
        dk, nk, nd = diff(df, v)
        lo, md, hi = month_boot(df, v)
        h1 = diff(df[df.index < SPLIT], v)[0]
        h2 = diff(df[df.index >= SPLIT], v)[0]
        de = diff(df.dropna(subset=['eff']), v, 'eff')[0]
        ok = lo > 0 and h1 > 0 and h2 > 0 and nd >= 150 and nk >= 0.4 * len(df)
        print(f'{v + " " + label:<44}{nk:6d}{nd:8d}{df[df[v]].best.mean():11.3f}{df[~df[v]].best.mean():11.3f}{dk:+8.3f}   '
              f'[{lo:+.3f},{hi:+.3f}]{"":<9}{h1:+7.3f}{h2:+7.3f}{de:+9.3f}  {"WORTH A PAPER TEST" if ok else "no change"}')

    if trades_dir:
        print('\nDESCRIPTIVE OVERLAY on the live BANKNIFTY trades (champion log, 36 trades; in-sample, not evidence)')
        full = build(load())
        rows = []
        for f in sorted(glob.glob(os.path.join(trades_dir, 'bnf_trades_*.jsonl'))):
            day = os.path.basename(f)[11:21]
            for ln in open(f, encoding='utf-8'):
                r = json.loads(ln)
                if r.get('pnl_net') is None or r.get('kind') == 'abandoned' or day < '2026-10-22':
                    continue
                ts = pd.Timestamp(day)
                if ts in full.index:
                    r['day'] = day
                    for k in ('A', 'V1', 'V2', 'V3', 'V4'):
                        r[k] = bool(full.loc[ts, k])
                    rows.append(r)
        print(f'  trades {len(rows)}, net Rs{sum(r["pnl_net"] for r in rows):+,.0f}; live gate (A) true on {sum(r["A"] for r in rows)} of them')
        for v in ('V1', 'V2', 'V3', 'V4'):
            kept = [r for r in rows if r['A'] and r[v]]
            drop = [r for r in rows if not (r['A'] and r[v])]
            print(f'  A and {v}: kept {len(kept):2d} trades, {sum(r["pnl_net"] > 0 for r in kept):2d} wins, net Rs{sum(r["pnl_net"] for r in kept):+8,.0f}'
                  f'   | skipped {len(drop):2d} trades, {sum(r["pnl_net"] > 0 for r in drop):2d} wins, net Rs{sum(r["pnl_net"] for r in drop):+8,.0f}')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
