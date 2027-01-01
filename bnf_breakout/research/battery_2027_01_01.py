# -*- coding: utf-8 -*-
"""Pre-registered, 2027-01-01: strong-hot gate (A), 1% ITM strike (B), A+B.
Rules: research/hypotheses/2027-01-01-bnf-buying-lose-less.md. Reuses the Dec 22 option-level replay.

    python research/battery_2027_01_01.py DATA_DIR VIX_CSV LOGS_DIR
"""
from __future__ import annotations

import datetime as dt
import os
import random
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import battery_2026_12_22 as B   # noqa: E402
import bnf_data                  # noqa: E402
import bnf_strategy as S         # noqa: E402
from bnf_replay import _ReplayCfg, _view   # noqa: E402

ALPHA = 0.05 / 3


def simulate(s, i0, d, var, ctx, c):
    """B.simulate with an optional ITM strike (var['itm'] = fraction of spot into the money)."""
    if not var.get('itm'):
        return B.simulate(s, i0, d, var, ctx, c)
    s0 = float(s['C'][i0])
    shift = round(s0 * var['itm'] / 100) * 100          # points into the money
    # B.simulate rounds the close to the ATM strike; shift the close it sees for the strike only.
    real_c = s['C']
    fake = list(real_c)
    fake[i0] = s0 - d.direction * shift
    s2 = dict(s)
    s2['C'] = fake
    # price with the REAL spot: wrap bs so the entry uses the real close
    orig_bs = B.bs

    def bs_real(sp, k, t, sig, cp, _i0=i0):
        return orig_bs(s0 if sp == fake[_i0] else sp, k, t, sig, cp)
    B.bs = bs_real
    try:
        tr = B.simulate(s2, i0, d, var, ctx, c)
    finally:
        B.bs = orig_bs
    return tr


def run(sessions, vix, k, c, var=None, strong=False):
    var = var or {}
    out = []
    for j in range(1, len(sessions)):
        s = sessions[j]
        day = dt.date.fromisoformat(s['day'])
        ctx = dict(day=day, exp=B.expiry_for(day), sig=k * B.vix_prev(vix, day) / 100)
        dctx = S.build_day_context(sessions[:j], n_bars=len(s['T']), cfg=c)
        if strong:
            hr = dctx.get('hot_ratio')
            dctx['hot'] = None if hr is None else bool(hr >= 1.25)
        state = dict(trades_today=0, open_positions=0, last_loss_bar=None)
        n = len(s['T'])
        i = 7
        while i < n - 2:
            d = S.evaluate_entry(_view(s, i), i, dctx, state, c)
            if d.enter:
                tr = simulate(s, i, d, var, ctx, c)
                if tr is None:
                    break
                tr['_d'] = d
                out.append(tr)
                state['trades_today'] += 1
                i = tr['exit_i'] + 1
                continue
            i += 1
    return out


def per_session(label, base, alt, days):
    sb, sa = defaultdict(float), defaultdict(float)
    for r in base:
        sb[r['day']] += r['pnl']
    for r in alt:
        sa[r['day']] += r['pnl']
    rows = [dict(day=dd, pnl=sa[dd] - sb[dd]) for dd in days]
    tr, te = B.halves(rows)
    lo, hi = B.boot({r['day']: [r['pnl']] for r in te}, ALPHA, per='session')
    mtr, mte = B.mean([r['pnl'] for r in tr]), B.mean([r['pnl'] for r in te])
    ok = mtr > 0 and mte > 0 and lo > 0
    print(f'  {label:30} per-session improvement TRAIN {mtr:+6.0f}  TEST {mte:+6.0f}  '
          f'TEST98.33% [{lo:+.0f},{hi:+.0f}]  -> {"PASS" if ok else "FAIL"}   trades {len(base)} -> {len(alt)}')
    return ok


def profit_line(label, rows):
    tr, te = B.halves(rows)
    lo, hi = B.boot(B.by_day(te, lambda r: r['pnl']), ALPHA)
    mtr, mte = B.mean([r['pnl'] for r in tr]), B.mean([r['pnl'] for r in te])
    ok = mtr > 0 and mte > 0 and lo > 0
    print(f'  {label:30} n {len(tr):3}/{len(te):3}  Rs/trade TRAIN {mtr:+6.0f}  TEST {mte:+6.0f}  '
          f'TEST98.33% [{lo:+.0f},{hi:+.0f}]  win {100 * B.mean([r["pnl"] > 0 for r in rows]):.0f}%  '
          f'-> {"PROFITABLE" if ok else "not profitable"}')


def main(argv):
    data_dir, vix_csv, logs = argv[:3]
    vix = B.load_vix(vix_csv)
    sessions = bnf_data.load_history(data_dir)
    days = sorted(s['day'] for s in sessions)[1:]
    c = _ReplayCfg()
    live = B.live_trades(logs)
    k, _ = B.calibrate_k(live, vix)
    print(f'sessions {sessions[0]["day"]}..{sessions[-1]["day"]} ({len(sessions)})  live trades {len(live)}  k {k:.3f}')

    base = run(sessions, vix, k, c)
    a = run(sessions, vix, k, c, strong=True)
    b = [simulate(B_s := {x['day']: x for x in sessions}[t['day']], t['i0'], t['_d'], dict(itm=0.01),
                  dict(day=dt.date.fromisoformat(t['day']), exp=B.expiry_for(dt.date.fromisoformat(t['day'])),
                       sig=k * B.vix_prev(vix, dt.date.fromisoformat(t['day'])) / 100), c) for t in base]
    ab = run(sessions, vix, k, c, var=dict(itm=0.01), strong=True)

    print('\nCURRENT vs variants')
    profit_line('current (ATM, hot > median)', base)
    profit_line('A strong-hot', a)
    profit_line('B 1% ITM', b)
    profit_line('A+B', ab)
    print(f'  avg premium per lot: ATM Rs {B.mean([r["cost_rs"] for r in base]):,.0f}   '
          f'ITM Rs {B.mean([r["cost_rs"] for r in b]):,.0f}')

    print('\nPRIMARY TESTS (k=3, 98.33%)')
    per_session('A strong-hot', base, a, days)
    B.paired('B 1% ITM (same entries)', base, b, ALPHA)
    per_session('A+B', base, ab, days)


if __name__ == '__main__':
    main(sys.argv[1:])
