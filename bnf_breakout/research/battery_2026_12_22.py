# -*- coding: utf-8 -*-
"""Pre-registered test battery, 2026-12-22.
Rules: research/hypotheses/2026-12-22-bnf-exit-entry-structure-battery.md (written before this ran).

    python research/battery_2026_12_22.py DATA_DIR VIX_CSV LOGS_DIR

An OPTION-level replay: the live entry code picks the bars, Black-Scholes prices the ATM option on the
real index path (IV = k x India VIX, k calibrated once on the live trades), fills pay the live half-spread
and fees. Index-based exits are the live functions; premium stop/target are checked on bar extremes.
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import math
import os
import random
import statistics as st
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bnf_config as cfg          # noqa: E402
import bnf_data                   # noqa: E402
import bnf_strategy as S          # noqa: E402
from bnf_replay import _ReplayCfg, _view, _random_decision   # noqa: E402

R = 0.06
HS = 0.00155                      # live half-spread, fraction of premium
LOT = cfg.LOT_SIZE
NB, SEED = 5000, 7
TOUCH = (0.05, 0.10, 0.15)


# ── pricing ──────────────────────────────────────────────────────────────────
def _n(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(sp, k, t, sig, cp):
    if t <= 1e-9:
        return max(0.0, (sp - k) if cp > 0 else (k - sp))
    sq = sig * math.sqrt(t)
    d1 = (math.log(sp / k) + (R + 0.5 * sig * sig) * t) / sq
    d2 = d1 - sq
    if cp > 0:
        return sp * _n(d1) - k * math.exp(-R * t) * _n(d2)
    return k * math.exp(-R * t) * _n(-d2) - sp * _n(-d1)


def implied(price, sp, k, t, cp):
    lo, hi = 0.01, 3.0
    for _ in range(100):
        m = (lo + hi) / 2
        if bs(sp, k, t, m, cp) > price:
            hi = m
        else:
            lo = m
    return (lo + hi) / 2


def _last_wd(y, m, wd):
    d = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    while d.weekday() != wd:
        d -= dt.timedelta(days=1)
    return d


def expiry_for(day: dt.date) -> dt.date:
    y, m = day.year, day.month
    for _ in range(4):
        wd = 1 if dt.date(y, m, 1) >= dt.date(2025, 9, 1) else 3
        e = _last_wd(y, m, wd)
        if (e - day).days >= cfg.MIN_DAYS_TO_EXPIRY:
            return e
        m += 1
        if m > 12:
            y, m = y + 1, 1
    raise ValueError(day)


def tyrs(day, hhmm, exp):
    t = dt.datetime.combine(day, dt.time(int(hhmm[:2]), int(hhmm[3:5])))
    e = dt.datetime.combine(exp, dt.time(15, 30))
    return max((e - t).total_seconds(), 0) / (365 * 86400)


def load_vix(path):
    out = {}
    with open(path) as f:
        next(f)
        for ln in f:
            d, v = ln.strip().split(',')[:2]
            if v:
                out[dt.date.fromisoformat(d[:10])] = float(v)
    return out


def vix_prev(vix, day):
    ks = [d for d in vix if d < day]
    return vix[max(ks)]


# ── live data ────────────────────────────────────────────────────────────────
def live_trades(logs):
    rows = []
    for f in sorted(glob.glob(os.path.join(logs, 'bnf_trades_2026-*.jsonl'))):
        for ln in open(f):
            r = json.loads(ln)
            r['_d'] = f[-16:-6]
            rows.append(r)
    return rows


def calibrate_k(trades, vix):
    ratios = []
    for r in trades:
        day = dt.date.fromisoformat(r['_d'])
        exp = dt.date.fromisoformat(r['expiry'][:10])
        sp = r['thesis']['entry_px']
        cp = 1 if r['opt'] == 'CE' else -1
        t = tyrs(day, r['entry_time'][11:16], exp)
        mid = r['entry_premium'] / (1 + HS)
        iv = implied(mid, sp, float(r['strike']), t, cp)
        r['_iv'] = iv
        ratios.append(iv / (vix_prev(vix, day) / 100))
    return st.median(ratios), ratios


# ── simulation ───────────────────────────────────────────────────────────────
def simulate(s, i0, d, var, ctx, c):
    """One position from the close of bar i0. var: target, intrabar, cfg (trail), width."""
    day, exp, sig = ctx['day'], ctx['exp'], ctx['sig']
    cp = d.direction
    s0 = float(s['C'][i0])
    k0 = round(s0 / 100) * 100
    legs = [(k0, +1, HS)]
    if var.get('width'):
        w = max(100, round(s0 * var['width'] / 100 / 100) * 100)
        legs.append((k0 + cp * w, -1, 2 * HS))
    t0 = tyrs(day, S.bar_close_time(s['T'][i0], c), exp)
    fills = [bs(s0, k, t0, sig, cp) * (1 + h if sg > 0 else 1 - h) for k, sg, h in legs]
    cost = sum(f if lg[1] > 0 else -f for f, lg in zip(fills, legs))

    def exits(sp, t):
        return [bs(sp, k, t, sig, cp) * (1 - h if sg > 0 else 1 + h) for k, sg, h in legs]

    def val(sp, t):
        return sum(x if lg[1] > 0 else -x for x, lg in zip(exits(sp, t), legs))

    def fees(sp, t):
        tot = 0.0
        for f, x, lg in zip(fills, exits(sp, t), legs):
            tot += S.round_trip_cost(f, x, 1, cfg) if lg[1] > 0 else S.round_trip_cost(x, f, 1, cfg)
        return tot

    cv = var.get('cfg', c)
    pos = S.new_position(d, cost, 1)
    tgt = var.get('target', cfg.TARGET_PREMIUM_PCT)
    touched = {}
    n = len(s['T'])
    for i in range(i0 + 1, n):
        t = tyrs(day, S.bar_close_time(s['T'][i], c), exp)
        hi, lo, cl = float(s['H'][i]), float(s['L'][i]), float(s['C'][i])
        adv, fav = (lo, hi) if cp > 0 else (hi, lo)
        p_adv, p_fav = val(adv, t) / cost - 1, val(fav, t) / cost - 1
        out = None
        if p_adv <= -cfg.HARD_STOP_PREMIUM_PCT:
            out = ('stop', cost * (1 - cfg.HARD_STOP_PREMIUM_PCT), adv)
        elif var.get('intrabar'):
            inv = pos['thesis']['invalidation']
            if (cp > 0 and lo < inv) or (cp < 0 and hi > inv):
                sp = inv * (1 - 0.0002 * cp)
                out = ('broken_intrabar', val(sp, t), sp)
        if out is None:
            for X in TOUCH:
                if X not in touched and p_fav >= X:
                    touched[X] = i
            if p_fav >= tgt:
                out = ('target', cost * (1 + tgt), fav)
        if out is None:
            dec = S.on_bar_exit(pos, _view(s, i), i, cv, replay=False)
            if dec is not None:
                out = (dec['kind'], val(cl, t), cl)
            elif i == n - 1:
                out = ('force_close', val(cl, t), cl)
        if out is not None:
            kind, xv, sp = out
            pnl = (xv - cost) * LOT - fees(sp, t)
            return dict(day=ctx['day'].isoformat(), t=S.bar_close_time(s['T'][i0], c), dir=cp,
                        level=d.thesis.get('level'), kind=kind, gross_pct=(xv / cost - 1) * 100,
                        pnl=pnl, cost_rs=cost * LOT, touched=touched, exit_i=i, i0=i0)
    return None


def run(sessions, vix, k, c, var=None, mode='strategy', seed=0):
    """Full replay; one position at a time; returns trades with their entry decisions."""
    var = var or {}
    rng = random.Random(seed)
    out = []
    for j in range(1, len(sessions)):
        s = sessions[j]
        day = dt.date.fromisoformat(s['day'])
        ctx = dict(day=day, exp=expiry_for(day), sig=k * vix_prev(vix, day) / 100)
        dctx = S.build_day_context(sessions[:j], n_bars=len(s['T']), cfg=c)
        state = dict(trades_today=0, open_positions=0, last_loss_bar=None)
        n = len(s['T'])
        i = 7
        rbar = None
        if mode == 'random':
            win = [x for x in range(7, n - c.COIL_BARS - 2)
                   if c.ENTRY_START <= S.bar_close_time(s['T'][x], c) <= c.ENTRY_END]
            rbar, rdir = (rng.choice(win), rng.choice((1, -1))) if win else (None, 0)
        while i < n - 2:
            if mode == 'random':
                if i == rbar:
                    d = _random_decision(_view(s, i), i, rdir, c)
                    tr = simulate(s, i, d, var, ctx, c)
                    if tr:
                        tr['_d'] = d
                        out.append(tr)
                    break
                i += 1
                continue
            d = S.evaluate_entry(_view(s, i), i, dctx, state, c)
            if d.enter:
                tr = simulate(s, i, d, var, ctx, c)
                if tr is None:
                    break
                tr['_d'] = d
                out.append(tr)
                state['trades_today'] += 1
                i = tr['exit_i'] + 1          # no same-bar re-entry
                continue
            i += 1
    return out


# ── statistics ───────────────────────────────────────────────────────────────
def boot(vals_by_day: dict, alpha=0.05, per='trade'):
    """Day-block bootstrap of the mean (per trade or per session). vals_by_day: day -> list."""
    days = sorted(vals_by_day)
    rng = random.Random(SEED)
    ms = []
    for _ in range(NB):
        pick = [rng.choice(days) for _ in days]
        if per == 'trade':
            xs = [x for dd in pick for x in vals_by_day[dd]]
            ms.append(sum(xs) / len(xs) if xs else 0.0)
        else:
            ms.append(sum(sum(vals_by_day[dd]) for dd in pick) / len(pick))
    ms.sort()
    return ms[int(alpha / 2 * NB)], ms[int((1 - alpha / 2) * NB) - 1]


def by_day(rows, key):
    g = defaultdict(list)
    for r in rows:
        g[r['day']].append(key(r))
    return g


def halves(rows):
    return [r for r in rows if r['day'] < '2026-01-01'], [r for r in rows if r['day'] >= '2026-01-01']


def mean(xs):
    return sum(xs) / len(xs) if xs else float('nan')


def line(label, rows, key=lambda r: r['pnl']):
    tr, te = halves(rows)
    lo, hi = boot(by_day(te, key)) if te else (float('nan'),) * 2
    print(f'  {label:38} n {len(tr):3}/{len(te):3}  TRAIN {mean([key(r) for r in tr]):+8.0f}  '
          f'TEST {mean([key(r) for r in te]):+8.0f}  TEST95 [{lo:+.0f},{hi:+.0f}]  '
          f'win {100 * mean([key(r) > 0 for r in rows]):.0f}%')


def paired(label, base, alt, alpha):
    """Same entries, different exits: per-trade difference alt - base."""
    rows = [dict(day=b['day'], pnl=a['pnl'] - b['pnl']) for b, a in zip(base, alt)]
    tr, te = halves(rows)
    lo, hi = boot(by_day(te, lambda r: r['pnl']), alpha)
    mtr, mte = mean([r['pnl'] for r in tr]), mean([r['pnl'] for r in te])
    ok = mtr > 0 and mte > 0 and lo > 0
    print(f'  {label:38} improvement TRAIN {mtr:+7.0f}  TEST {mte:+7.0f}  '
          f'TEST{100 * (1 - alpha):.2f}% [{lo:+.0f},{hi:+.0f}]  -> {"PASS" if ok else "FAIL"}')
    return ok, mtr, mte, lo, hi


def resim(base, sessions_by_day, vix, k, c, var):
    out = []
    for b in base:
        s = sessions_by_day[b['day']]
        day = dt.date.fromisoformat(b['day'])
        ctx = dict(day=day, exp=expiry_for(day), sig=k * vix_prev(vix, day) / 100)
        out.append(simulate(s, b['i0'], b['_d'], var, ctx, c))
    return out


def main(argv):
    data_dir, vix_csv, logs = argv[:3]
    vix = load_vix(vix_csv)
    sessions = bnf_data.load_history(data_dir)
    sbd = {s['day']: s for s in sessions}
    c = _ReplayCfg()
    live = live_trades(logs)

    print('=' * 110)
    print(f'BATTERY 2026-12-22   sessions {sessions[0]["day"]}..{sessions[-1]["day"]} ({len(sessions)})   '
          f'live trades {len(live)}')
    k, ratios = calibrate_k(live, vix)
    print(f'IV calibration: k = BNF IV / VIX = {k:.3f}  (live trades, range {min(ratios):.2f}..{max(ratios):.2f})')

    base = run(sessions, vix, k, c)
    print(f'\nBASELINE (live rules, option-level): {len(base)} trades, exits {dict(Counter(r["kind"] for r in base))}')
    line('baseline Rs/trade', base)
    print(f'  avg premium paid Rs {mean([r["cost_rs"] for r in base]):,.0f} per lot')
    rnd = []
    for sd in range(5):
        rnd += run(sessions, vix, k, c, mode='random', seed=sd)
    line('random entry, same exits (5 seeds)', rnd)

    # calibration check
    lm = {(r['_d'], r['entry_time'][11:16]): r for r in live}
    pairs = [(b, lm[(b['day'], b['t'])]) for b in base if (b['day'], b['t']) in lm]
    if len(pairs) > 2:
        xs, ys = [b['gross_pct'] for b, _ in pairs], [r['pnl_pct'] for _, r in pairs]
        mx, my = mean(xs), mean(ys)
        cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
        corr = cov / math.sqrt(sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys))
        same = sum(b['kind'] == r['kind'] for b, r in pairs)
        print(f'\nCALIBRATION vs live: {len(pairs)} matched, corr {corr:.2f}, same exit {same}/{len(pairs)}, '
              f'replay mean {mx:+.2f}% vs real {my:+.2f}%  -> {"OK" if corr >= 0.8 else "UNRELIABLE"}')

    # F1 persistence
    print('\nF1 PERSISTENCE: rest of the trade after first touching +X% (premium %, gross)')
    for X in TOUCH:
        rows = [dict(day=b['day'], pnl=b['gross_pct'] - 100 * X) for b in base if X in b['touched']]
        tr, te = halves(rows)
        lo, hi = boot(by_day(te, lambda r: r['pnl']), 0.05 / 3)
        mtr, mte = mean([r['pnl'] for r in tr]), mean([r['pnl'] for r in te])
        verdict = ('persistence' if (lo > 0 and mtr > 0) else 'reversal' if (hi < 0 and mtr < 0)
                   else 'no evidence either way')
        print(f'  +{100 * X:.0f}%: n {len(tr)}/{len(te)}  TRAIN {mtr:+.2f}  TEST {mte:+.2f}  '
              f'TEST98.33% [{lo:+.2f},{hi:+.2f}]  -> {verdict}')

    # F2 target
    print('\nF2 PROFIT TARGET (choose on TRAIN, test once on TEST)')
    res = {}
    for X in (0.05, 0.10, 0.15, 0.20):
        alt = resim(base, sbd, vix, k, c, dict(target=X))
        d = [a['pnl'] - b['pnl'] for a, b in zip(alt, base)]
        trd = [x for x, b in zip(d, base) if b['day'] < '2026-01-01']
        res[X] = (mean(trd), alt)
        print(f'  +{100 * X:.0f}%: TRAIN improvement {mean(trd):+.0f} Rs/trade')
    bestX = max(res, key=lambda x: res[x][0])
    f2 = paired(f'target +{100 * bestX:.0f}% (chosen on TRAIN)', base, res[bestX][1], 0.05)
    line(f'  -> target +{100 * bestX:.0f}% Rs/trade', res[bestX][1])

    # F3 intrabar thesis-broken
    print('\nF3 THESIS-BROKEN INTRABAR')
    alt3 = resim(base, sbd, vix, k, c, dict(intrabar=True))
    f3 = paired('intrabar invalidation', base, alt3, 0.05)
    line('  -> Rs/trade', alt3)

    # F4 trail
    print('\nF4 WIDER TRAIL')
    f4 = {}
    for lab, ch in (('trail 2.5 ATR', dict(TRAIL_ATR_MULT=2.5)), ('trail 3.5 ATR', dict(TRAIL_ATR_MULT=3.5)),
                    ('no trail once armed (hold)', dict(TRAIL_ARM_INDEX_PCT=999.0))):
        c2 = _ReplayCfg()
        c2.__dict__.update(ch)
        alt = resim(base, sbd, vix, k, c, dict(cfg=c2))
        f4[lab] = (paired(lab, base, alt, 0.05 / 3), alt)
        line('  -> Rs/trade', alt)

    # F5 drop DAYH/DAYL
    print('\nF5 DROP DAYH / DAYL (different trade set, per session)')
    c5 = _ReplayCfg()
    c5.LEVELS = ('PDH', 'PDL', 'ORH', 'ORL')
    alt5 = run(sessions, vix, k, c5)
    allday = sorted(sbd)[1:]
    sb, sa = defaultdict(float), defaultdict(float)
    for r in base:
        sb[r['day']] += r['pnl']
    for r in alt5:
        sa[r['day']] += r['pnl']
    rows = [dict(day=dd, pnl=sa[dd] - sb[dd]) for dd in allday]
    tr, te = halves(rows)
    lo, hi = boot({r['day']: [r['pnl']] for r in te}, 0.05, per='session')
    mtr, mte = mean([r['pnl'] for r in tr]), mean([r['pnl'] for r in te])
    f5 = mtr > 0 and mte > 0 and lo > 0
    print(f'  per session improvement TRAIN {mtr:+.0f}  TEST {mte:+.0f}  TEST95 [{lo:+.0f},{hi:+.0f}]  '
          f'-> {"PASS" if f5 else "FAIL"}   trades {len(base)} -> {len(alt5)}')
    line('  -> Rs/trade', alt5)
    print('  exploratory, baseline by level:')
    for lv in ('PDH', 'PDL', 'ORH', 'ORL', 'DAYH', 'DAYL'):
        rs = [r for r in base if r['level'] == lv]
        if rs:
            line(f'    {lv}', rs)

    # F6 debit spread
    print('\nF6 DEBIT SPREAD vs naked (same entries)')
    f6 = {}
    for w in (0.5, 1.0):
        alt = resim(base, sbd, vix, k, c, dict(width=w))
        f6[w] = (paired(f'spread width {w}% of spot', base, alt, 0.05 / 2), alt)
        line('  -> Rs/trade', alt)

    # profitability bar over all variants
    print('\nPROFITABILITY BAR (mean Rs/trade > 0 both halves, TEST CI at 1-0.05/13 above 0)')
    variants = {'baseline': base, f'target +{100 * bestX:.0f}%': res[bestX][1], 'intrabar': alt3,
                'drop DAYH/DAYL': alt5}
    variants.update({k_: v[1] for k_, v in f4.items()})
    variants.update({f'spread {w}%': v[1] for w, v in f6.items()})
    variants.update({f'target +{100 * X:.0f}% (all)': v[1] for X, v in res.items() if X != bestX})
    for lab, rows in variants.items():
        tr, te = halves(rows)
        lo, hi = boot(by_day(te, lambda r: r['pnl']), 0.05 / 13)
        ok = mean([r['pnl'] for r in tr]) > 0 and mean([r['pnl'] for r in te]) > 0 and lo > 0
        print(f'  {lab:30} TRAIN {mean([r["pnl"] for r in tr]):+7.0f}  TEST {mean([r["pnl"] for r in te]):+7.0f}'
              f'  CI [{lo:+.0f},{hi:+.0f}]  -> {"PROFITABLE" if ok else "no"}')

    # F7 cheap-vol, live descriptive
    print('\nF7 CHEAP-VOL GATE on live trades (descriptive; rv/iv >= 0.70 kept)')
    keep, drop = [], []
    for r in live:
        s = sbd.get(r['_d'])
        if not s:
            continue
        idx = [j for j in range(len(s['T'])) if S.bar_close_time(s['T'][j], c) == r['entry_time'][11:16]]
        if not idx or idx[0] < 13:
            continue
        cl = s['C'][idx[0] - 12: idx[0] + 1]
        rets = [math.log(cl[j + 1] / cl[j]) for j in range(12)]
        rv = st.pstdev(rets) * math.sqrt(75 * 252)
        (keep if rv / r['_iv'] >= 0.70 else drop).append(r)
    for lab, rs in (('rv/iv >= 0.70 (kept)', keep), ('rv/iv < 0.70 (blocked)', drop)):
        if rs:
            print(f'  {lab:24} n {len(rs):2}  wins {sum(x["pnl_net"] > 0 for x in rs):2}  '
                  f'net Rs {sum(x["pnl_net"] for x in rs):+8.0f}  per trade {mean([x["pnl_net"] for x in rs]):+6.0f}')

    # F8 limit at mid, live descriptive
    print('\nF8 LIMIT BUY AT MID on live paths (descriptive)')
    paths = defaultdict(list)
    for f in glob.glob(os.path.join(logs, 'bnf_path_2026-*.jsonl')):
        for ln in open(f):
            p = json.loads(ln)
            paths[p['symbol']].append(p)
    for W in (60, 180):
        filled, missed, saved = [], [], 0.0
        for r in live:
            sym = r['symbol']
            t0 = dt.datetime.fromisoformat(r['entry_time'])
            ps = sorted((p for p in paths.get(sym, []) if t0 <= dt.datetime.fromisoformat(p['ts'])
                         <= t0 + dt.timedelta(seconds=W)), key=lambda p: p['ts'])
            if not ps:
                continue
            half = (ps[0]['ask'] - ps[0]['bid']) / 2
            lim = r['entry_premium'] - half
            if any(p['ask'] <= lim for p in ps):
                filled.append(r)
                saved += half * LOT * r['lots']
            else:
                missed.append(r)
        n_ = len(filled) + len(missed)
        if n_:
            print(f'  within {W:3}s: filled {len(filled)}/{n_}  saved Rs {saved:,.0f}  '
                  f'filled trades net {sum(x["pnl_net"] for x in filled):+,.0f}  '
                  f'missed trades net {sum(x["pnl_net"] for x in missed):+,.0f}')


if __name__ == '__main__':
    main(sys.argv[1:])
