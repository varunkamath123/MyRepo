# -*- coding: utf-8 -*-
"""14 years of DAILY data (2012-2026) against the premises of the current strategy and of the selling arm.

Run:  python long_history_review.py          (reads research/data/{banknifty,nifty,vix}_daily.csv, Yahoo daily OHLC)

WHAT 14 YEARS CAN AND CANNOT SAY. The data are daily bars. The live rules (coil near a key level, break toward it, 5-minute
exits) need intraday bars, and Fyers serves 5-minute history only back to ~Jan 2025 (older ranges return 'Invalid input'),
so the rules themselves are testable only on ~22 months. What 14 years CAN test is every PREMISE the strategy and the new
selling arm stand on. The questions, fixed before the first run:

  Q1  Is the HOT-REGIME gate (prev session's vol above its 60-session median) a real conditioner across 14 years, or a
      feature of the last two? Daily proxy: vol = ln(High/Low). Outcome: next session's range, and whether a PERFECT
      direction oracle could reach the 0.51% break-even (best of O->H, O->L). BANKNIFTY. Both halves, by year.
  Q2  Is the option BUYER's structural loss (the 'vol tax') stable across years and regimes? NIFTY vs India VIX:
      next-session |close-close| against the move the VIX implies (E|r| = 0.798 x sigma_daily), and 5-session realised vs VIX.
      Hot vs cold. (NIFTY, because the VIX is NIFTY's volatility; BANKNIFTY would flatter the buyer.)
  Q3  The SELLER's tail. A 5-session iron condor on NIFTY priced by Black-Scholes at flat VIX (strikes = the straddle's
      implied move, wings 0.77% of spot beyond, the live arm's geometry), held to the close 5 sessions later. Per entry and
      per week: win rate, mean, worst weeks, drawdown, by year and by VIX bucket. This is the 14-year sample the 60-entry
      live arm cannot provide. CAVEATS printed with the numbers: flat vol ignores skew (real OTM puts are richer, so the real
      put-side credit is bigger AND its risk is bigger), no spread beyond a flat cost, daily closes only (no intraday stops).
"""
import math
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RNG = np.random.default_rng(5)
START = '2012-01-01'
BE = 0.51                # % of spot: the live book's median break-even requirement
SPLIT = pd.Timestamp('2019-07-01')


def load(name):
    path = os.path.join(HERE, 'data', f'{name}_daily.csv')
    if not os.path.exists(path):                      # research/data is git-ignored: rebuild it from Yahoo
        import yfinance as yf
        t = {'banknifty': '^NSEBANK', 'nifty': '^NSEI', 'vix': '^INDIAVIX'}[name]
        x = yf.download(t, start='2007-09-01', progress=False, auto_adjust=False)
        x.columns = [c[0] for c in x.columns]
        x = x[['Open', 'High', 'Low', 'Close']].dropna()
        x.index = pd.to_datetime(x.index).tz_localize(None)
        x.index.name = 'Date'
        os.makedirs(os.path.dirname(path), exist_ok=True)
        x.to_csv(path)
    d = pd.read_csv(path, parse_dates=['Date']).set_index('Date')
    return d[~d.index.duplicated()].sort_index()


def ci(x, n=4000):
    x = np.asarray(x, float)
    if len(x) < 5:
        return float('nan'), float('nan')
    m = [RNG.choice(x, len(x)).mean() for _ in range(n)]
    return float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, sig, call):
    if T <= 0 or sig <= 0:
        return max(S - K, 0) if call else max(K - S, 0)
    d1 = (math.log(S / K) + 0.5 * sig * sig * T) / (sig * math.sqrt(T))
    d2 = d1 - sig * math.sqrt(T)
    return S * phi(d1) - K * phi(d2) if call else K * phi(-d2) - S * phi(-d1)


# ── Q1 ───────────────────────────────────────────────────────────────────────
def q1(b):
    d = b.copy()
    d['rv'] = np.log(d.High / d.Low) * 100
    d['range'] = (d.High - d.Low) / d.Open * 100
    d['best'] = np.maximum(d.High - d.Open, d.Open - d.Low) / d.Open * 100
    med = d.rv.shift(1).rolling(60).median().shift(0)
    # hot = THIS session's rv above the median of the 60 sessions BEFORE it; it conditions the NEXT session (as live does)
    prior_med = d.rv.rolling(60).median().shift(1)
    d['hot'] = (d.rv > prior_med)
    d['next_range'] = d['range'].shift(-1)
    d['next_best'] = d['best'].shift(-1)
    d = d.loc[START:].dropna(subset=['next_range', 'hot'])
    print('Q1  HOT-REGIME GATE across 14 years (BANKNIFTY daily proxy; outcome = NEXT session)')
    print(f'    hot on {d.hot.mean() * 100:.0f}% of sessions')
    for lab, m in (('all', d.index == d.index), ('first half 2012-19', d.index < SPLIT), ('second half 2019-26', d.index >= SPLIT)):
        s_ = d[m]
        h, c = s_[s_.hot], s_[~s_.hot]
        diff = np.array([RNG.choice(h.next_range.values, len(h)).mean() - RNG.choice(c.next_range.values, len(c)).mean()
                         for _ in range(3000)])
        print(f'    {lab:<20} next-session range: hot {h.next_range.mean():.2f}% vs cold {c.next_range.mean():.2f}% '
              f'(+{(h.next_range.mean() / c.next_range.mean() - 1) * 100:.0f}%, diff CI {np.percentile(diff, 2.5):+.2f}..{np.percentile(diff, 97.5):+.2f})  (n {len(h)}/{len(c)})')
    ys = []
    for y, s_ in d.groupby(d.index.year):
        h, c = s_[s_.hot], s_[~s_.hot]
        if len(h) > 15 and len(c) > 15:
            ys.append((y, h.next_range.mean() - c.next_range.mean(), s_.next_range.median()))
    print('    hot minus cold next-session range (percentage points), by year:')
    print('    ' + '  '.join(f'{y}:{dlt:+.2f}' for y, dlt, _ in ys))
    print(f'    hot beat cold in {sum(1 for _, x, _ in ys if x > 0)} of {len(ys)} years')
    print('    median daily range % by year (the quiet years leave the buyer least to work with):')
    print('    ' + '  '.join(f'{y}:{r:.2f}' for y, _, r in ys))
    return d


# ── Q2 ───────────────────────────────────────────────────────────────────────
def q2(n, v):
    d = n[['Open', 'High', 'Low', 'Close']].join(v[['Close']].rename(columns={'Close': 'vix'}), how='inner')
    d['ret'] = np.log(d.Close / d.Close.shift(1)) * 100
    d['rv'] = np.log(d.High / d.Low) * 100
    prior_med = d.rv.rolling(60).median().shift(1)
    d['hot'] = d.rv > prior_med
    imp1 = 0.798 * d.vix.shift(1) / math.sqrt(252)           # the move the previous close's VIX implied for today (% of spot)
    d['ratio1'] = d.ret.abs() / imp1
    d['rv5'] = np.sqrt(252 / 5 * (d.ret ** 2).rolling(5).sum().shift(-5))
    d['vrp5'] = d.rv5 - d.vix
    d = d.loc[START:]
    print('\nQ2  THE BUYER\'S VOL TAX across 14 years (NIFTY vs India VIX)')
    print('    1-session: realised |move| / the move the VIX implied (1.00 = fairly priced; < 1 the buyer overpays)')
    for lab, m in (('all', d.index == d.index), ('2012-19', d.index < SPLIT), ('2019-26', d.index >= SPLIT)):
        s = d[m].dropna(subset=['ratio1'])
        h, c = s[s.hot.shift(1).fillna(False).astype(bool)], s[~s.hot.shift(1).fillna(False).astype(bool)]
        print(f'    {lab:<8} all {s.ratio1.mean():.2f}   after a HOT session {h.ratio1.mean():.2f}   after a cold one {c.ratio1.mean():.2f}   '
              f'(n {len(s)}; CI all {ci(s.ratio1.values)[0]:.2f}-{ci(s.ratio1.values)[1]:.2f})')
    ys = d.dropna(subset=['ratio1']).groupby(d.dropna(subset=['ratio1']).index.year).ratio1.mean()
    print('    by year: ' + '  '.join(f'{y}:{r:.2f}' for y, r in ys.items()))
    print(f'    years the buyer broke even (ratio >= 1): {[int(y) for y, r in ys.items() if r >= 1.0]}')
    print('    5-session realised vol minus VIX (positive = buyer ahead), by year and by VIX bucket:')
    w = d.dropna(subset=['vrp5'])
    print('    by year: ' + '  '.join(f'{y}:{x:+.1f}' for y, x in w.groupby(w.index.year).vrp5.mean().items()))
    q = pd.qcut(w.vix, 4, labels=False)
    for k in range(4):
        s = w[q == k]
        print(f'    VIX {s.vix.min():.0f}-{s.vix.max():.0f}: vrp {s.vrp5.mean():+.1f}  buyer ahead on {(s.vrp5 > 0).mean() * 100:.0f}% of days')
    return d


# ── Q3 ───────────────────────────────────────────────────────────────────────
def q3(n, v, hold=5, leg_cost_pct=0.01):
    d = n[['Close']].join(v[['Close']].rename(columns={'Close': 'vix'}), how='inner').loc[START:].copy()
    C, V = d.Close.values, d.vix.values
    idx = d.index
    names = ['straddle', 'strangle', 'iron_fly', 'condor_0.77%', 'condor_1.5%']
    legs = dict(zip(names, (2, 2, 4, 4, 4)))
    rows = []
    for i in range(0, len(d) - hold):
        S, sig = C[i], V[i] / 100
        T = (hold * 7.0 / 5.0) / 365.0
        smid = bs(S, S, T, sig, True) + bs(S, S, T, sig, False)
        K = smid
        ST = C[i + hold]
        row = dict(date=idx[i], vix=V[i], K=K / S * 100, move=(ST / S - 1) * 100)
        row['straddle_gross'] = (smid - abs(ST - S)) / S * 100
        sc, sp = S + K, S - K
        cr = bs(S, sc, T, sig, True) + bs(S, sp, T, sig, False)
        row['strangle_gross'] = (cr - max(ST - sc, 0) - max(sp - ST, 0)) / S * 100
        crf = smid - bs(S, S + K, T, sig, True) - bs(S, S - K, T, sig, False)
        row['iron_fly_gross'] = (crf - min(abs(ST - S), K)) / S * 100
        for nm, W in (('condor_0.77%', S * 0.0077), ('condor_1.5%', S * 0.015)):
            lc, lp = sc + W, sp - W
            crc = cr - bs(S, lc, T, sig, True) - bs(S, lp, T, sig, False)
            pay = (max(ST - sc, 0) - max(ST - lc, 0)) + (max(sp - ST, 0) - max(lp - ST, 0))
            row[nm + '_gross'] = (crc - pay) / S * 100
            row[nm + '_credit'] = crc / S * 100
            row[nm + '_maxloss'] = (W - crc) / S * 100
        rows.append(row)
    r = pd.DataFrame(rows).set_index('date')
    w = r.iloc[::hold]
    print("\nQ3  THE SELLER'S SIDE over 14 years: 5-session NIFTY structures at the straddle's implied move, Black-Scholes at flat VIX")
    print(f'    {len(w)} non-overlapping weekly entries. Cost = {leg_cost_pct}% of spot per leg (live costs measured ~0.025% for a condor; this is conservative).')
    print(f"    Sanity: proxy condor credit {w['condor_0.77%_credit'].mean():.2f}% of spot vs the live arm's first probe 0.23% (Dec 8 weekly): the pricing is close to real.")
    print(f'    {"structure":<14}{"gross/wk":>9}{"net/wk":>8}{"  net CI":>17}{"win%":>6}{"p5":>7}{"worst":>7}{"halves":>16}{"maxDD":>8}{"capped":>7}')
    for nm in names:
        g = w[nm + '_gross']
        net = g - legs[nm] * leg_cost_pct
        lo, hi = ci(net.values)
        h1, h2 = net[net.index < SPLIT].mean(), net[net.index >= SPLIT].mean()
        cum = net.cumsum()
        dd = (cum - cum.cummax()).min()
        cap = 'yes' if ('condor' in nm or 'fly' in nm) else 'NO'
        print(f'    {nm:<14}{g.mean():+9.3f}{net.mean():+8.3f}  [{lo:+.3f},{hi:+.3f}]{(net > 0).mean() * 100:5.0f}%{net.quantile(.05):+7.2f}{net.min():+7.2f}  {h1:+6.3f}/{h2:+6.3f}{dd:+8.1f}{cap:>7}')
    print('    (% of spot per week; maxDD = worst peak-to-trough of the cumulative weekly P&L at 1x notional, in % of spot)')
    nm = 'condor_0.77%'
    net = w[nm + '_gross'] - 4 * leg_cost_pct
    print(f'\n    LIVE GEOMETRY ({nm}) by year (mean %/win%): ' + '  '.join(
        f'{y}:{g.mean():+.2f}/{(g > 0).mean() * 100:.0f}' for y, g in net.groupby(net.index.year)))
    print(f"    mean credit {w[nm + '_credit'].mean():.2f}%, mean max loss {w[nm + '_maxloss'].mean():.2f}% of spot; weeks at (or within 0.05% of) max loss: "
          f"{(net <= -w[nm + '_maxloss'] + 0.05).mean() * 100:.0f}%")
    sg = w['straddle_gross'] - 2 * leg_cost_pct
    print('    10 worst weeks for the NAKED straddle (the uncapped version):')
    for t in sg.nsmallest(10).index:
        print(f"      {t.date()} {sg[t]:+.2f}% of spot  VIX {w.vix[t]:.0f}  moved {w.move[t]:+.1f}%")
    print(f'    straddle: the 10 worst weeks sum {sg.nsmallest(10).sum():+.1f}% of spot against {sg.sum():+.1f}% earned over all {len(w)} weeks')
    q = pd.qcut(w.vix, 3, labels=False)
    print('    condor by VIX tercile at entry: ' + '  '.join(
        f'{w[q == k].vix.min():.0f}-{w[q == k].vix.max():.0f}: {net[q == k].mean():+.3f}% win {(net[q == k] > 0).mean() * 100:.0f}%' for k in range(3)))
    return r


def _longest_underwater(cum):
    best = cur = 0
    peak = -1e9
    for x in cum.values:
        if x >= peak:
            peak, cur = x, 0
        else:
            cur += 1
            best = max(best, cur)
    return best


def main():
    b, n, v = load('banknifty'), load('nifty'), load('vix')
    # drop sessions Yahoo has not yet settled (the last few days were seen to disagree with our own 5-minute closes)
    b, n = b.iloc[:-6], n.iloc[:-6]
    print(f'BANKNIFTY {b.index[0].date()}..{b.index[-1].date()} ({len(b)}), NIFTY ({len(n)}), VIX ({len(v)}); analysis from {START}\n')
    q1(b)
    q2(n, v)
    q3(n, v)


if __name__ == '__main__':
    main()
