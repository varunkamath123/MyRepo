# -*- coding: utf-8 -*-
"""Review of the NIFTY weekly premium shadow arm (bnf_premium.py).

Run:  python premium_review.py <live_logs_dir>      (the folder holding bnf_premium_<date>.jsonl)

PRE-REGISTERED RULE (EVALUATION.md, amendment 2026-12-01). The ONLY result judged is the iron condor SHORT,
entry 15:20 -> close at 15:20 on expiry day, real bid/ask, exact costs.
  * Below 60 entries, or fewer than 12 distinct expiries: DESCRIPTIVE ONLY, no decision.
  * At >= 60 entries over >= 12 expiries it is "worth a small live test" only if the 95% CI of the mean net P&L per
    entry is above 0 AND both chronological halves (split by expiry) are above 0. The CI resamples WHOLE EXPIRY
    WEEKS: entries into the same expiry share its fate, so treating them as independent would overstate the
    evidence by up to 5x.
  * Every other structure, side, exit and DTE split below is EXPLORATORY: picking the best of them afterwards is
    the mistake this rule exists to prevent. A different choice can only be judged on entries made AFTER it.
  * A pass is a reason for a SMALL live test with the maximum loss fixed in advance, never for sizing up: a 60-
    entry sample will rarely contain a crash week, and the naked structures here have no loss cap at all.
"""
import glob
import json
import os
import sys
from collections import defaultdict

import numpy as np

RNG = np.random.default_rng(11)
STRUCTS = ('iron_condor', 'iron_fly', 'strangle', 'straddle')


def load(logs):
    res, ents, noent = [], [], []
    for f in sorted(glob.glob(os.path.join(logs, 'bnf_premium_2*.jsonl'))):
        for ln in open(f, encoding='utf-8', errors='ignore'):
            try:
                r = json.loads(ln)
            except Exception:
                continue
            k = r.get('kind')
            if k == 'premium_result':
                res.append(r)
            elif k == 'premium_entry':
                ents.append(r)
            elif k == 'premium_no_entry':
                noent.append(r)
    res.sort(key=lambda r: (r['expiry'], r['entry_day']))
    return res, ents, noent


def block_ci(vals, groups, n=4000):
    """Bootstrap CI of the mean per entry, resampling whole groups (expiries)."""
    by = defaultdict(list)
    for v, g in zip(vals, groups):
        by[g].append(v)
    keys = list(by)
    if len(keys) < 2:
        return float('nan'), float('nan')
    means = []
    for _ in range(n):
        pick = RNG.choice(len(keys), len(keys))
        xs = [x for i in pick for x in by[keys[i]]]
        means.append(np.mean(xs))
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def series(res, exit_key, skey):
    vals, grp = [], []
    for r in res:
        v = ((r.get('exits') or {}).get(exit_key) or {}).get(skey)
        if v and v.get('net') is not None:
            vals.append(v['net'])
            grp.append(r['expiry'])
    return vals, grp


def halves(vals, grp):
    exps = sorted(set(grp))
    h = len(exps) // 2
    first = set(exps[:h])
    a = [v for v, g in zip(vals, grp) if g in first]
    b = [v for v, g in zip(vals, grp) if g not in first]
    return (np.mean(a) if a else float('nan')), (np.mean(b) if b else float('nan'))


def line(label, vals, grp, extra=''):
    if not vals:
        print(f'  {label:<30} n=0')
        return
    x = np.asarray(vals, float)
    lo, hi = block_ci(vals, grp)
    h1, h2 = halves(vals, grp)
    print(f'  {label:<30} n={len(x):3d} ({len(set(grp)):2d} exp) mean Rs{x.mean():+7.0f} CI[{lo:+6.0f},{hi:+6.0f}] '
          f'win {np.mean(x > 0) * 100:3.0f}% halves {h1:+6.0f}/{h2:+6.0f} worst {x.min():+7.0f} best {x.max():+6.0f}{extra}')


def main(logs):
    res, ents, noent = load(logs)
    print(f'{len(ents)} entries, {len(res)} closed, {len(noent)} sessions without an entry')
    if not res:
        print('no premium_result records yet')
        return
    exps = sorted({r['expiry'] for r in res})
    print(f'expiries closed: {len(exps)} ({exps[0]} .. {exps[-1]}); DTE at entry {sorted({r["dte"] for r in res})}')
    missed = [r for r in res if r['how'] != 'expiry']
    if missed:
        print(f'  {len(missed)} closed without an expiry mark (service down): no primary result for those')

    print('\nPRIMARY: iron condor SHORT, 15:20 -> expiry 15:20 (the only result the rule judges)')
    v, g = series(res, 'expiry', 'iron_condor_short')
    rr = [((r.get('exits') or {}).get('expiry') or {}).get('iron_condor_short', {}).get('ret_on_risk_pct') for r in res]
    rr = [x for x in rr if x is not None]
    line('iron_condor_short', v, g, f'  return on max risk {np.mean(rr):+.2f}%/entry' if rr else '')
    by_exp = defaultdict(float)
    for a, b in zip(v, g):
        by_exp[b] += a
    if by_exp:
        w = min(by_exp.items(), key=lambda kv: kv[1])
        print(f'  worst expiry week (all its entries together): {w[0]} Rs{w[1]:+,.0f}')

    print('\nEVERY STRUCTURE AT EXPIRY (exploratory)')
    for s in STRUCTS:
        for side in ('short', 'long'):
            line(f'{s}_{side}', *series(res, 'expiry', f'{s}_{side}'))
    print('  naked straddle/strangle SHORT have no loss cap; a crash week is unlikely to be in this sample')

    print('\nOVERNIGHT ONLY: 15:20 -> next session 09:20 (exploratory)')
    for s in ('iron_condor', 'straddle'):
        for side in ('short', 'long'):
            line(f'{s}_{side}', *series(res, 'next_0920', f'{s}_{side}'))

    print(f'\nRULE EXIT: short side, take +50% of credit / stop at -100% (exploratory)')
    for s in STRUCTS:
        line(f'{s}_short tp/sl', *series(res, 'tp_sl_short', s))
    why = defaultdict(int)
    for r in res:
        t = ((r.get('exits') or {}).get('tp_sl_short') or {}).get('iron_condor')
        if t:
            why[t['why']] += 1
    print(f'  iron condor: {dict(why)}')

    print('\nBY DAYS TO EXPIRY AT ENTRY (exploratory; small cells)')
    for d in sorted({r['dte'] for r in res}):
        sub = [r for r in res if r['dte'] == d]
        line(f'condor short, dte {d}', *series(sub, 'expiry', 'iron_condor_short'))

    print('\nDID THE MARKET OVERPRICE THE MOVE?')
    im = [r['implied_move_pct'] for r in res if r.get('realised_move_pct') is not None]
    rm = [r['realised_move_pct'] for r in res if r.get('realised_move_pct') is not None]
    if im:
        print(f'  implied move (ATM straddle / spot) mean {np.mean(im):.2f}%; realised |move| to the exit mean {np.mean(rm):.2f}%; '
              f'realised < implied on {np.mean(np.array(rm) < np.array(im)) * 100:.0f}% of entries')
        ins = [r['inside_shorts'] for r in res if r.get('inside_shorts') is not None]
        print(f'  index finished inside the condor short strikes on {np.mean(ins) * 100:.0f}% of entries')

    n_ok = len(v) >= 60 and len(set(g)) >= 12
    print('\nVERDICT RULE:', 'EVALUABLE' if n_ok else f'DESCRIPTIVE ONLY ({len(v)}/60 entries, {len(set(g))}/12 expiries)')
    if n_ok:
        lo, _ = block_ci(v, g)
        h1, h2 = halves(v, g)
        passed = lo > 0 and h1 > 0 and h2 > 0
        print(f'  iron_condor_short CI lower {lo:+.0f}, halves {h1:+.0f}/{h2:+.0f} -> '
              f'{"worth a SMALL live test (max loss fixed in advance)" if passed else "not shown"}')


if __name__ == '__main__':
    main(sys.argv[1])
