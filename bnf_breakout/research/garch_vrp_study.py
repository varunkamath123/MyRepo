# -*- coding: utf-8 -*-
"""Can a GARCH forecast tell when NIFTY options are CHEAP (buy volatility) or RICH (sell it)? 2011-2026, daily.

Run:  python garch_vrp_study.py <nifty_daily.csv: Date,Close> [india_vix.csv: Date,Close]   (VIX fetched from Yahoo if omitted)

PRE-REGISTERED 2026-12-01, committed before the first run.

  WHY THIS ONE. research/vol_forecast_study.py already asked the INTRADAY version (realised-vol features vs implied, next
  hour / to the close) and found nothing (0 of 8 tests). What was never run here is the daily version: a GARCH(1,1)
  forecast of volatility over the next month, made only from returns up to today, set against India VIX (the market's
  30-day implied volatility for NIFTY). If the forecast exceeds VIX, options look cheap and a long straddle should pay;
  that is the "buy only when cheap" idea, the positive-skew trade the owner asked for.

  DATA       NIFTY daily closes from 2007-09 (Yahoo, = NSE bhavcopy closes); India VIX daily closes from 2008-03.
  FORECAST   GARCH(1,1), Gaussian quasi-likelihood, on demeaned daily log returns. Expanding window, first forecast on
             the first trading day of 2011, refit every 21 trading days, parameters from data strictly before the
             forecast day. Forecast vol over the next h days = sqrt(252/h * sum of the h daily variance forecasts).
  OUTCOME    RV = realised vol over the next h trading days = sqrt(252/h * sum r^2) (close to close, overnight included).
             VRP_buyer = RV - VIX, in vol points (> 0: a delta-hedged option BUYER made money; < 0: the seller did).
  SAMPLES    NON-OVERLAPPING windows only (one every h days). The overlapping version of a test like this produced a
             p-value of 5e-77 here once that was really 0.185; it is printed as a curiosity only.

  PRIMARY TEST (h = 21, the horizon VIX measures)
    Signal   forecast > VIX.
    Pass     among signal windows: mean(RV - VIX) > +1.0 vol point (cushion for spread and costs), bootstrap 95% CI
             lower bound > 0, BOTH chronological halves > 0, and n >= 30 signal windows. AND the same rule with the naive
             forecast (trailing 21-day realised vol) in place of GARCH must NOT do as well; if it does, the model adds
             nothing and the result is reported as "any trailing vol does this", not as a GARCH finding.
    Pass means: worth a forward shadow of a long NIFTY monthly straddle on signal days. Nothing more.

  REPORTED, NOT JUDGED (exploratory)
    - the unconditional VRP (mean VIX - RV): the seller's base rate, which is what arm 1 (bnf_premium.py) bets on;
    - the mirror: when forecast < VIX by more than 2 points, is the seller's margin bigger? (a sizing hint for arm 1);
    - rank correlation of (forecast - VIX) with (RV - VIX); forecast accuracy (RMSE) of GARCH vs naive vs VIX;
    - h = 5 (weekly options) with VIX as the implied measure (a term mismatch: VIX is 30-day);
    - an unhedged long-straddle proxy: |h-day move| / (0.798 * VIX * sqrt(calendar days / 365)) - 1, i.e. the payoff
      on premium if options were priced at VIX. Black-Scholes premiums misprice real ones by 15-120% here, so this is a
      direction check only, never a P&L.

  CANNOT TELL  The VIX is not the price of any one option; the weekly smile and term structure are not in it; costs are
  a flat cushion. A pass sends the idea to a forward shadow with real quotes, which is the only test that counts.
"""
import os
import sys

import numpy as np
import pandas as pd
from scipy.optimize import minimize

RNG = np.random.default_rng(31)
START = '2011-01-01'
REFIT = 21
H_PRIMARY = 21
CUSHION = 1.0


# ── GARCH(1,1) ──────────────────────────────────────────────────────────────
def _nll(p, r):
    w, a, b = p
    if w <= 0 or a < 0 or b < 0 or a + b >= 0.9999:
        return 1e12
    n = len(r)
    s2 = np.empty(n)
    s2[0] = r.var()
    for t in range(1, n):
        s2[t] = w + a * r[t - 1] ** 2 + b * s2[t - 1]
    return 0.5 * np.sum(np.log(s2) + r ** 2 / s2)


def fit_garch(r, start=None):
    v = r.var()
    x0 = start if start is not None else (v * 0.05, 0.08, 0.90)
    res = minimize(_nll, x0, args=(r,), method='Nelder-Mead', options=dict(maxiter=4000, xatol=1e-8, fatol=1e-6))
    return res.x


def last_var(p, r):
    w, a, b = p
    s2 = r.var()
    for x in r:
        s2 = w + a * x ** 2 + b * s2                 # after the loop: the variance forecast for the NEXT day
    return s2


def horizon_vol(p, s2_next, h):
    w, a, b = p
    pers = a + b
    vl = w / (1 - pers)
    k = np.arange(h)
    path = vl + pers ** k * (s2_next - vl)
    return np.sqrt(252.0 / h * path.sum())


# ── data ────────────────────────────────────────────────────────────────────
def load(nifty_csv, vix_csv=None):
    px = pd.read_csv(nifty_csv, parse_dates=['Date']).set_index('Date')['Close'].astype(float).dropna()
    if vix_csv:
        vx = pd.read_csv(vix_csv, parse_dates=['Date']).set_index('Date')['Close'].astype(float)
    else:
        import yfinance as yf
        d = yf.download('^INDIAVIX', start='2008-01-01', progress=False, auto_adjust=False)
        vx = d['Close'].iloc[:, 0] if isinstance(d['Close'], pd.DataFrame) else d['Close']
        vx.index = pd.to_datetime(vx.index).tz_localize(None)
    vx = vx[(vx > 5) & (vx < 120)].dropna()
    return px, vx


def build(px, vx, hs=(21, 5)):
    r = np.log(px).diff().dropna() * 100.0                          # percent
    dates = r.index
    first = dates.searchsorted(pd.Timestamp(START))
    rows = []
    p = None
    mu = None
    for i in range(first, len(dates) - 1):
        hist = r.values[:i + 1]                                     # returns up to and including day i (close of i)
        if p is None or (i - first) % REFIT == 0:
            mu = hist.mean()
            p = fit_garch(hist - mu, p)
        s2n = last_var(p, hist - mu)
        d = dates[i]
        if d not in vx.index:
            continue
        rec = dict(date=d, vix=float(vx.loc[d]), spot=float(px.loc[d]))
        for h in hs:
            if i + h >= len(dates):
                continue
            fut = r.values[i + 1:i + 1 + h]
            rec[f'fc{h}'] = horizon_vol(p, s2n, h)
            rec[f'naive{h}'] = np.sqrt(252.0 / 21 * np.sum(hist[-21:] ** 2))
            rec[f'rv{h}'] = np.sqrt(252.0 / h * np.sum(fut ** 2))
            move = np.log(px.loc[dates[i + h]] / px.loc[d])
            cal = (dates[i + h] - d).days
            prem = 0.798 * rec['vix'] / 100 * np.sqrt(cal / 365.0)
            rec[f'strad{h}'] = abs(move) / prem - 1
        rows.append(rec)
    return pd.DataFrame(rows).set_index('date')


# ── statistics ──────────────────────────────────────────────────────────────
def boot_ci(x, n=5000):
    x = np.asarray(x, float)
    if len(x) < 2:
        return float('nan'), float('nan')
    m = [RNG.choice(x, len(x)).mean() for _ in range(n)]
    return float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def nonoverlap(df, h):
    sub = df.dropna(subset=[f'rv{h}'])
    return sub.iloc[::h]


def describe(label, x):
    x = np.asarray(x, float)
    if len(x) == 0:
        print(f'  {label:<44} n=0')
        return None
    lo, hi = boot_ci(x)
    h = len(x) // 2
    a, b = (x[:h].mean() if h else float('nan')), x[h:].mean()
    print(f'  {label:<44} n={len(x):3d} mean {x.mean():+6.2f} CI[{lo:+6.2f},{hi:+6.2f}] halves {a:+6.2f}/{b:+6.2f} '
          f'pos {np.mean(x > 0) * 100:3.0f}%')
    return dict(n=len(x), mean=x.mean(), lo=lo, h1=a, h2=b)


def passes(s):
    return bool(s and s['n'] >= 30 and s['mean'] > CUSHION and s['lo'] > 0 and s['h1'] > 0 and s['h2'] > 0)


def spearman(a, b):
    ra, rb = pd.Series(a).rank().values, pd.Series(b).rank().values
    return float(np.corrcoef(ra, rb)[0, 1])


def main(nifty_csv, vix_csv=None):
    px, vx = load(nifty_csv, vix_csv)
    print(f'NIFTY {px.index[0].date()}..{px.index[-1].date()} ({len(px)} closes); VIX {vx.index[0].date()}..{vx.index[-1].date()}')
    df = build(px, vx)
    keep = {}
    print(f'forecast days {df.index[0].date()}..{df.index[-1].date()}: {len(df)}')

    for h in (H_PRIMARY, 5):
        d = nonoverlap(df, h)
        tag = 'PRIMARY' if h == H_PRIMARY else 'EXPLORATORY'
        print(f'\n=== h = {h} trading days ({tag}) - {len(d)} non-overlapping windows ===')
        vrp = d[f'rv{h}'] - d['vix']
        print(f'  base rate: VIX {d["vix"].mean():.2f}  realised {d[f"rv{h}"].mean():.2f}  '
              f'-> sellers ahead on {np.mean(vrp < 0) * 100:.0f}% of windows')
        describe('ALL windows: RV - VIX (buyer, vol pts)', vrp)
        for name, col in (('GARCH', f'fc{h}'), ('naive 21d RV', f'naive{h}')):
            sig = d[col] > d['vix']
            print(f'  [{name}] forecast > VIX on {sig.mean() * 100:.0f}% of windows')
            s_buy = describe(f'[{name}] signal: RV - VIX (buyer)', vrp[sig])
            describe(f'[{name}] no signal: RV - VIX (buyer)', vrp[~sig])
            rich = d[col] < d['vix'] - 2.0
            describe(f'[{name}] forecast < VIX-2: VIX - RV (seller)', -vrp[rich])
            print(f'  [{name}] rank corr (forecast - VIX) vs (RV - VIX): {spearman(d[col] - d["vix"], vrp):+.3f}')
            describe(f'[{name}] signal: unhedged straddle proxy (x prem)', d.loc[sig, f'strad{h}'])
            if h == H_PRIMARY:
                keep[name] = s_buy
        rm = lambda c: float(np.sqrt(np.mean((d[c] - d[f'rv{h}']) ** 2)))
        print(f'  forecast RMSE vs realised: GARCH {rm(f"fc{h}"):.2f}  naive {rm(f"naive{h}"):.2f}  VIX {rm("vix"):.2f}  (vol pts)')

    g, n = keep.get('GARCH'), keep.get('naive 21d RV')          # (fixed 2026-12-01 after run 1: was read off a copy)
    print('\nPRE-REGISTERED VERDICT (h = 21, buy when GARCH forecast > VIX)')
    if passes(g) and not passes(n):
        print('  PASS: worth a forward shadow of a long NIFTY monthly straddle on signal days')
    elif passes(g) and passes(n):
        print('  NOT A GARCH FINDING: the naive trailing vol passes too ("any trailing vol does this")')
    else:
        why = 'n<30' if not g or g['n'] < 30 else (f"mean {g['mean']:+.2f} vs cushion +{CUSHION}, CI lower {g['lo']:+.2f}, "
                                                    f"halves {g['h1']:+.2f}/{g['h2']:+.2f}")
        print(f'  FAIL ({why}): buying NIFTY volatility when GARCH says it is cheap is not supported')

    ov = df.dropna(subset=[f'rv{H_PRIMARY}'])
    sig = ov[f'fc{H_PRIMARY}'] > ov['vix']
    print(f'\n(curiosity, NOT evidence) overlapping daily windows: n={sig.sum()} signal days, '
          f'mean RV-VIX {(ov[f"rv{H_PRIMARY}"] - ov["vix"])[sig].mean():+.2f} - these windows overlap 21-fold')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
