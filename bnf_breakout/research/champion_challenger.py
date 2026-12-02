# -*- coding: utf-8 -*-
"""Champion vs challenger: the Rs3.5L conviction-sized strategy against the immediate old strategy, same market, in parallel.

Run:  python champion_challenger.py <champion_logs_dir> <challenger_logs_dir> [--since 2026-12-02]
      (EC2: /opt/trading_bot/bnf_state/logs  and  /opt/trading_bot/bnf_state/challenger/logs)

WHAT IS BEING COMPARED. Both run the SAME entry and exit logic on the same bars, quotes, option chain and PCR history, in one
process (bnf_config.CHALLENGER_PIN freezes the challenger's rules). They differ in exactly this: the champion has a Rs3.5L book,
sizes lots by conviction with no lot cap, no daily trade cap, no cooldown, no drawdown throttle, and also trades NIFTY 100
stock options; the challenger has the Rs50k book, the 8%-of-book risk budget with a 4-lot ceiling and the drawdown throttle,
2 trades a day and a 30-minute cooldown after a loss, BANKNIFTY only. So the comparison is of SIZING AND CAPS, plus the stock
engine reported separately. It is not a comparison of entry signals.

PRE-REGISTERED RULE (EVALUATION.md, amendment 2026-12-02 (c)). Both books are measured as the daily return on their own
start-of-day book. At >= 40 sessions:
  * the champion keeps its sizing only if the 95% CI (bootstrap over whole DAYS) of the mean daily difference
    (champion % - challenger %) is above 0 AND the champion's max drawdown stays within 40% of its book;
  * if the CI is entirely below 0, or the drawdown limit is broken, the champion adopts the challenger's sizing and caps;
  * anything else is "no difference shown", and the simpler (challenger) sizing is kept.
Before 40 sessions it is DESCRIPTIVE ONLY. Stock-option trades are a separate sample (judged at 60 trades, see below).
"""
import glob
import json
import os
import sys
from collections import defaultdict

import numpy as np

RNG = np.random.default_rng(17)
START = {'champion': 350_000.0, 'challenger': 50_000.0}
# sessions left out of the comparison, with the reason (EVALUATION.md says the same)
EXCLUDE = {'2026-12-02': 'request budget spent by 12:55 (polling-cadence bug); both sides lost the afternoon'}


def load(logs, pattern='bnf_trades_*.jsonl', since='0'):
    out = []
    for f in sorted(glob.glob(os.path.join(logs, pattern))):
        day = os.path.basename(f).split('_')[-1][:10]
        if day < since or day in EXCLUDE:
            continue
        for ln in open(f, encoding='utf-8', errors='ignore'):
            try:
                r = json.loads(ln)
            except Exception:
                continue
            if r.get('pnl_net') is None or r.get('kind') == 'abandoned':
                continue
            r['day'] = day
            out.append(r)
    return out


def sessions(logs, since):
    return sorted({os.path.basename(f).split('_')[-1][:10] for f in glob.glob(os.path.join(logs, 'bnf_decisions_*.jsonl'))
                   if os.path.basename(f).split('_')[-1][:10] >= since and os.path.basename(f).split('_')[-1][:10] not in EXCLUDE})


def daily_returns(trades, days, start):
    """Return on the start-of-day book, per session (0 on a day with no trade). The book compounds on realised P&L."""
    by = defaultdict(float)
    for t in trades:
        by[t['day']] += t['pnl_net']
    book, out, curve = start, [], []
    for d in days:
        r = by.get(d, 0.0) / book * 100
        out.append(r)
        book += by.get(d, 0.0)
        curve.append(book)
    return np.array(out), np.array(curve)


def max_dd(curve, start):
    peak, dd = start, 0.0
    for b in curve:
        peak = max(peak, b)
        dd = max(dd, (peak - b) / peak * 100)
    return dd


def ci(x, n=4000):
    x = np.asarray(x, float)
    if len(x) < 5:
        return float('nan'), float('nan')
    m = [RNG.choice(x, len(x)).mean() for _ in range(n)]
    return float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def describe(name, trades, days, start):
    r, curve = daily_returns(trades, days, start)
    pn = np.array([t['pnl_pct'] for t in trades]) if trades else np.array([])
    lots = np.array([t['lots'] for t in trades]) if trades else np.array([])
    worst = min(((t['pnl_net'] / t['book_before'] * 100) for t in trades if t.get('book_before')), default=float('nan'))
    tot = sum(t['pnl_net'] for t in trades)
    print(f'  {name:<10} trades {len(trades):3d}  win {np.mean(pn > 0) * 100 if len(pn) else 0:3.0f}%  mean premium return {pn.mean() if len(pn) else 0:+6.2f}%  '
          f'lots mean {lots.mean() if len(lots) else 0:4.1f} max {lots.max() if len(lots) else 0:3.0f}')
    print(f'  {"":<10} total Rs{tot:+10,.0f} on a Rs{start:,.0f} book = {tot / start * 100:+6.2f}%   '
          f'max drawdown {max_dd(curve, start) if len(curve) else 0:5.1f}%   worst trade {worst:+6.2f}% of book')
    return r, curve


def main(champ, chal, since='2026-12-02'):
    days = sorted(set(sessions(champ, since)) | set(sessions(chal, since)))
    for d, why in sorted(EXCLUDE.items()):
        if d >= since:
            print(f'excluded {d}: {why}')
    tc, th = load(champ, since=since), load(chal, since=since)
    print(f'sessions {len(days)} ({days[0] if days else "-"} .. {days[-1] if days else "-"}); champion BANKNIFTY trades {len(tc)}, challenger trades {len(th)}')
    if not days:
        print('no sessions yet')
        return
    print('\nBANKNIFTY (same signals, different sizing and caps)')
    rc, cc = describe('champion', tc, days, START['champion'])
    rh, ch = describe('challenger', th, days, START['challenger'])

    keyc = {(t['entry_time'][:16], t['symbol']): t for t in tc}
    keyh = {(t['entry_time'][:16], t['symbol']): t for t in th}
    both = set(keyc) & set(keyh)
    print(f'\nOVERLAP: both took {len(both)}, champion only {len(set(keyc) - both)}, challenger only {len(set(keyh) - both)} '
          f'(the challenger\'s 2-a-day cap and cooldown, or its smaller book, explain the champion-only ones)')
    same = sum(1 for k in both if abs(keyc[k]['pnl_pct'] - keyh[k]['pnl_pct']) < 0.5)
    print(f'  of the {len(both)} common trades, {same} closed at the same premium return (+-0.5 pt); '
          f'they should, unless the two ENTERED on slightly different fills or exited on different polls')

    diff = rc - rh
    lo, hi = ci(diff)
    print(f'\nDAILY RETURN ON BOOK (%): champion mean {rc.mean():+.3f}  challenger mean {rh.mean():+.3f}  '
          f'difference {diff.mean():+.3f} CI[{lo:+.3f},{hi:+.3f}]  champion best/worst day {rc.max():+.2f}/{rc.min():+.2f}')
    n = len(days)
    print(f'\nVERDICT RULE: {"EVALUABLE" if n >= 40 else f"DESCRIPTIVE ONLY ({n}/40 sessions)"}')
    if n >= 40:
        dd = max_dd(cc, START['champion'])
        if lo > 0 and dd <= 40:
            print(f'  CHAMPION KEEPS ITS SIZING (CI lower {lo:+.3f} > 0, drawdown {dd:.1f}% <= 40%)')
        elif hi < 0 or dd > 40:
            print(f'  CHAMPION ADOPTS THE CHALLENGER SIZING ({"CI entirely below 0" if hi < 0 else f"drawdown {dd:.1f}% > 40%"})')
        else:
            print('  NO DIFFERENCE SHOWN: the simpler (challenger) sizing is kept')

    print('\nSTOCK OPTIONS (champion only; a separate sample, judged at >= 60 closed trades)')
    ts = load(champ, 'bnf_stock_trades_*.jsonl', since)
    if not ts:
        print('  no stock trades yet')
    else:
        pn = np.array([t['pnl_pct'] for t in ts])
        sd = defaultdict(float)
        for t in ts:
            sd[t['day']] += t['pnl_pct']
        lo2, hi2 = ci(list(sd.values()))
        print(f'  trades {len(ts)}  win {np.mean(pn > 0) * 100:.0f}%  mean premium return {pn.mean():+.2f}%  total Rs{sum(t["pnl_net"] for t in ts):+,.0f}  '
              f'spread at entry mean {np.mean([t.get("entry_spread_pct") or 0 for t in ts]):.2f}%')
        print(f'  per-day sum of premium returns: CI[{lo2:+.1f},{hi2:+.1f}] over {len(sd)} days (resampled by DAY: trades within a day share the market)')
        byk = defaultdict(list)
        for t in ts:
            byk[t['kind']].append(t['pnl_net'])
        print('  by exit: ' + '  '.join(f'{k} {len(v)} Rs{sum(v):+,.0f}' for k, v in sorted(byk.items())))
        top = defaultdict(float)
        for t in ts:
            top[t['underlying']] += t['pnl_net']
        srt = sorted(top.items(), key=lambda kv: kv[1])
        pick = srt if len(srt) <= 6 else srt[:3] + srt[-3:]
        print('  by name (worst 3 / best 3): ' + ', '.join(f'{k} {v:+,.0f}' for k, v in pick))
    ck = [t for t in tc if t.get('conviction')]
    if len(ck) >= 5:
        from scipy.stats import spearmanr
        rho = spearmanr([t['conviction']['score'] for t in ck], [t['pnl_pct'] for t in ck])
        print(f'\nCONVICTION CHECK (champion BANKNIFTY, n={len(ck)}; judged at >= 30): Spearman rho {rho.correlation:+.2f} p={rho.pvalue:.2f}')


if __name__ == '__main__':
    since = sys.argv[sys.argv.index('--since') + 1] if '--since' in sys.argv else '2026-12-02'
    main(sys.argv[1], sys.argv[2], since)
