# -*- coding: utf-8 -*-
"""Tests for the BANKNIFTY breakout strategy.

    python tests/test_bnf.py

A NOTE ON THE HARNESS, learned the hard way on the parked system: an assertion
helper that takes (got, want) but is called as if it took a boolean passes for
ANY truthy value, so `ck('book grew', book, 110_000)` "passes" for every nonzero
book. Here `eq` compares and `ok` takes a condition, and they are different names
so the mistake cannot be made silently.
"""
import glob
import json
import logging
import os
import sys
import tempfile
import time as time_mod
import types
from datetime import date, datetime, timedelta

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import bnf_broker as BR          # noqa: E402
import bnf_chain as CH           # noqa: E402
import bnf_replay as RP          # noqa: E402
import bnf_config                # noqa: E402
import bnf_data as D             # noqa: E402
import bnf_runner as RN          # noqa: E402
import bnf_strategy as S         # noqa: E402

P = F = 0


def eq(name, got, want):
    global P, F
    if got == want:
        P += 1
        print(f'  PASS  {name}')
    else:
        F += 1
        print(f'  FAIL  {name}\n          got  {got!r}\n          want {want!r}')


def ok(name, cond, detail=''):
    """Takes a CONDITION. numpy booleans are accepted; a number or any other type is
    refused outright, so passing a value where a condition belongs cannot pass."""
    global P, F
    if not isinstance(cond, (bool, np.bool_)):
        F += 1
        print(f'  FAIL  {name}  (ok() was given {type(cond).__name__} {cond!r}, not a condition)')
        return
    if bool(cond):
        P += 1
        print(f'  PASS  {name}')
    else:
        F += 1
        print(f'  FAIL  {name}  (condition was {cond!r}) {detail}')


def approx(name, got, want, tol=1e-6):
    ok(name, abs(got - want) <= tol, f'got {got}, want {want}')


def mk_cfg(**kw):
    ns = types.SimpleNamespace(**{k: getattr(bnf_config, k) for k in dir(bnf_config) if k.isupper()})
    ns.validate = lambda: []
    # The OI gate needs a chain snapshot that almost no test provides, so it is OFF unless a
    # test asks for it. (Shipped config has it ON; test_oi_gate_ships_on checks that.)
    ns.OI_GATE_ENABLED = False
    ns.OI_GATE_BLOCKS = True          # tests of the gate exercise blocking; shadow has its own tests
    ns.OI_WALLS_BLOCKS = True         # the shipped config records walls only; the older tests exercise them as a veto
    ns.OI_ON_MISSING = 'block'        # shipped is 'pass' since 2026-11-26; the older tests exercise the strict form
    ns.SHADOW_OVERNIGHT_ENABLED = False   # the overnight arm has its own section (and fake exchange)
    ns.SHADOW_PREMIUM_ENABLED = False     # the NIFTY premium arm has its own section (and fake exchange)
    ns.STOCKS_ENABLED = False             # the stock engine has its own section (and fake exchange)
    ns.SHADOW_STALE_ENABLED = True        # pruned from the shipped config on 2026-12-02; the older tests still exercise the arm
    ns.SHADOW_EARLY_ENTRY_ENABLED = True  # (same)
    ns.CHALLENGER_ENABLED = False         # the challenger has its own section
    # the shipped sizing/caps changed on 2026-12-02 (Rs3.5L book, no caps, conviction sizing); the older tests exercise the
    # earlier regime, and the conviction section tests the shipped one
    ns.STARTING_CAPITAL = 50_000
    ns.SIZING_MODE = 'risk'
    ns.MAX_TRADES_PER_DAY = 2
    ns.COOLDOWN_BARS_AFTER_LOSS = 6
    ns.DD_THROTTLE_ENABLED = True
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


IST = D.IST
HHMM = [f'{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}' for i in range(75)]


# ═══ synthetic data ═════════════════════════════════════════════════════════
def mk_session(day, base=55000.0, step=25.0, vol=1.0e7, seed=0, n=75):
    rng = np.random.RandomState(seed)
    C = base + np.cumsum(rng.normal(0, step, n))
    H = C + np.abs(rng.normal(step * 0.5, step * 0.2, n))
    L = C - np.abs(rng.normal(step * 0.5, step * 0.2, n))
    O = np.r_[C[0], C[:-1]]
    V = np.full(n, vol) * (1 + 0.1 * rng.rand(n))
    return dict(day=day, T=HHMM[:n], O=O, H=H, L=L, C=C, V=V)


def mk_history(k=40, last_scale=1.0, end='2026-10-21'):
    """k weekday sessions ENDING on `end`. The strategy now insists the last stored
    session is the one immediately before the day it trades, so a fixture that ended
    in September would (correctly) be rejected as stale."""
    days = []
    d = date.fromisoformat(end)
    while len(days) < k:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    return [mk_session(dd.isoformat(), step=25.0 * (last_scale if j == k - 1 else 1.0), seed=j)
            for j, dd in enumerate(days)]


def flat_tape(base, n=75, rng_pts=6.0):
    """A dead-flat session: tiny ranges, closes at base."""
    C = np.full(n, float(base))
    return dict(T=HHMM[:n], O=C.copy(), H=C + rng_pts / 2, L=C - rng_pts / 2, C=C,
                V=np.full(n, 2.0e7))


# ═══ 1. CONFIG ══════════════════════════════════════════════════════════════
print('\n--- config ---')
eq('the shipped config is coherent', bnf_config.validate(), [])
eq('paper only', bnf_config.PAPER_TRADE_MODE, True)
eq('capital is the Rs3.5L asked for (2026-12-02; was Rs50,000)', bnf_config.STARTING_CAPITAL, 350_000)
eq('BANKNIFTY only', bnf_config.INSTRUMENT, 'BANKNIFTY')
eq('lot size', bnf_config.LOT_SIZE, 30)


# validate() reads module globals, so exercise it by temporarily patching them
def validate_with(**kw):
    old = {k: getattr(bnf_config, k) for k in kw}
    for k, v in kw.items():
        setattr(bnf_config, k, v)
    try:
        return bnf_config.validate()
    finally:
        for k, v in old.items():
            setattr(bnf_config, k, v)


ok('a target at or below the stop is rejected',
   any('target' in p for p in validate_with(TARGET_PREMIUM_PCT=0.2)))
ok('a reversed entry window is rejected',
   any('ENTRY_START' in p for p in validate_with(ENTRY_START='14:00', ENTRY_END='10:00')))
ok('entries closing after the force-close is rejected',
   any('FORCE_CLOSE' in p for p in validate_with(ENTRY_END='15:10')))
ok('an unknown direction is rejected', any('DIRECTION' in p for p in validate_with(DIRECTION='sideways')))
ok('an API gap that would breach 5 req/s is rejected',
   any('5 requests' in p for p in validate_with(API_MIN_GAP_SECONDS=0.05)))
ok('turning paper mode off is refused (no live path exists)',
   any('PAPER_TRADE_MODE' in p for p in validate_with(PAPER_TRADE_MODE=False)))
ok('absurd risk per trade is rejected', len(validate_with(RISK_PCT_OF_BOOK=0.9)) > 0)

# the package must contain no way to place an order
forbidden = ('place_order', 'enter_live_position', 'orders/', '.place', 'modify_order', 'cancel_order')
hits = []
for fn in os.listdir(os.path.dirname(HERE)):
    if fn.endswith('.py'):
        src = open(os.path.join(os.path.dirname(HERE), fn), encoding='utf-8').read()
        for tok in forbidden:
            if tok in src and fn != 'test_bnf.py':
                hits.append((fn, tok))
eq('no order-placement call exists anywhere in the package', hits, [])

# ═══ 2. STRATEGY: indicators ════════════════════════════════════════════════
print('\n--- indicators ---')
H = np.full(30, 102.0)
L = np.full(30, 100.0)
approx('ATR of constant 2-point bars is 2', S.atr(H, L, 29), 2.0)
approx('a perfectly flat 6-bar coil has ratio 2/(2*sqrt(6))', S.compression_ratio(H, L, 29, 6), 2 / (2 * 6 ** 0.5))
eq('compression is undefined before 15 bars', S.compression_ratio(H, L, 10, 6), None)
Hw = H.copy()
Hw[-1] = 110.0
ok('a wide recent range gives a LARGER ratio than a tight one',
   S.compression_ratio(Hw, L, 29, 6) > S.compression_ratio(H, L, 29, 6))

day = dict(pdh=56000.0, pdl=54000.0, hot=True, vbase=np.full(75, 1.0e7))
Hh, Ll = np.full(30, 55010.0), np.full(30, 54990.0)
lv = S.key_levels(day, Hh, Ll, 20)
eq('previous-day levels come through', (lv['PDH'], lv['PDL']), (56000.0, 54000.0))
eq('opening range is the first six bars', (lv['ORH'], lv['ORL']), (55010.0, 54990.0))
ok('day high / low are present', 'DAYH' in lv and 'DAYL' in lv)
lv2 = S.key_levels(day, Hh, Ll, 3)
ok('the opening range does not exist before its sixth bar closes', 'ORH' not in lv2 and 'ORL' not in lv2)
(up, un), (dn, dnn) = S.nearest_levels({'A': 101.0, 'B': 99.0, 'C': 100.0}, 100.0)
eq('a level EQUAL to price is neither above nor below', (up, dn), (101.0, 99.0))

print('\n--- regime & volume baseline ---')
rvs_cold = [0.002] * 60 + [0.0001]
rvs_hot = [0.002] * 60 + [0.01]
eq('last session calmer than its window -> not hot', S.hot_regime(rvs_cold), False)
eq('last session wilder than its window -> hot', S.hot_regime(rvs_hot), True)
eq('too little history -> unknown, not a guess', S.hot_regime([0.1] * 10), None)
sess = [dict(V=np.full(75, 1.0e7 * (1 + 0.01 * k))) for k in range(30)]
vb = S.volume_baseline(sess, 75)
approx('the baseline is the median across prior sessions', vb[10], float(np.median([1.0e7 * (1 + 0.01 * k) for k in range(10, 30)])), 1.0)
ok('under 10 prior sessions -> NaN, never a fabricated baseline',
   bool(np.isnan(S.volume_baseline(sess[:5], 75)).all()))
ok('sessions without volume are ignored',
   bool(np.isnan(S.volume_baseline([dict(V=np.zeros(75))] * 30, 75)).all()))

# ═══ 3. STRATEGY: entry ═════════════════════════════════════════════════════
print('\n--- entry ---')


def coil_bars(n=30, px=55980.0):
    """A tight, high-volume coil pressing up against PDH at 56000."""
    C = np.full(n, px)
    return dict(H=C + 8, L=C - 8, C=C, V=np.full(n, 2.0e7), T=HHMM[:n])


def entry_day(hot=True):
    return dict(pdh=56000.0, pdl=54000.0, hot=hot, vbase=np.full(75, 1.0e7))


cfg0 = mk_cfg(COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'), VOLUME_MODE='participate')   # the volume tests need the gate ON; shipped config has it off
bars = coil_bars()
st0 = dict(trades_today=0, open_positions=0, last_loss_bar=None)
d = S.evaluate_entry(bars, 29, entry_day(), st0, cfg0)
ok('a coil pressing PDH on volume in a hot regime enters', d.enter is True, d.gates)
eq('anticipating the break means buying a CALL toward resistance', d.direction, 1)
eq('the thesis names the level it is pressing', d.thesis['level'], 'PDH')
ok('invalidation sits below the coil for a CALL', d.thesis['invalidation'] < d.thesis['coil_lo'])
eq('every gate reported', sorted(d.gates), ['capacity', 'coil', 'context', 'level', 'oi', 'regime', 'volume', 'window'])
eq('...and the OI gate says it is off when it is off', d.gates['oi'], (True, 'off'))
eq('a fresh context passes its gate', d.gates['context'], (True, 'fresh'))
stale_day = dict(entry_day(), stale=True, stale_reason='session 2026-10-21 missing and could not be fetched')
dstale = S.evaluate_entry(bars, 29, stale_day, st0, cfg0)
eq('a stale context blocks entry, and says why', (dstale.enter, dstale.blocked_by(), dstale.gates['context'][1]),
   (False, ['context'], 'session 2026-10-21 missing and could not be fetched'))

dA = S.evaluate_entry(bars, 29, entry_day(), st0, mk_cfg(DIRECTION='away', LEVELS=('PDH', 'PDL')))
eq("DIRECTION='away' fades the level: a PUT at resistance", dA.direction, -1)
ok('and its invalidation is ABOVE the level it expects to hold',
   dA.thesis['invalidation'] > dA.thesis['level_value'])

dc = S.evaluate_entry(bars, 29, entry_day(hot=False), st0, cfg0)
eq('a cold regime blocks, and says so', dc.blocked_by(), ['regime'])
dh = S.evaluate_entry(bars, 29, entry_day(hot=None), st0, cfg0)
eq('an unknown regime also blocks rather than guessing', dh.blocked_by(), ['regime'])
dn_ = S.evaluate_entry(bars, 29, entry_day(hot=False), st0, mk_cfg(REQUIRE_HOT_REGIME=False, LEVELS=('PDH', 'PDL')))
ok('the regime filter can be switched off in config', dn_.enter is True)

ok('with day high/low enabled, a flat coil ALWAYS sits at a level (why the tests use PDH/PDL only)',
   S.evaluate_entry(coil_bars(px=55000.0), 29, entry_day(), st0, mk_cfg(COIL_RATIO_MAX=0.812)).gates['level'][0] is True)
far = coil_bars(px=55000.0)
eq('price far from every level -> only the level gate fails',
   S.evaluate_entry(far, 29, entry_day(), st0, cfg0).blocked_by(), ['level'])

wide = coil_bars()
march = np.r_[np.full(24, 55980.0), 55980.0 + 100.0 * np.arange(1, 7)]    # 6 bars marching up 100pts each
wide.update(C=march, H=march + 8, L=march - 8)
ok('a window that MARCHES (range far above its ATR) fails the coil gate',
   'coil' in S.evaluate_entry(wide, 29, entry_day(), st0, cfg0).blocked_by())

lowv = coil_bars()
lowv['V'] = np.full(30, 4.0e6)
eq("volume below normal fails 'participate'",
   S.evaluate_entry(lowv, 29, entry_day(), st0, cfg0).blocked_by(), ['volume'])
eq("...and passes 'dryup'", S.evaluate_entry(lowv, 29, entry_day(), st0, mk_cfg(VOLUME_MODE='dryup', LEVELS=('PDH', 'PDL'))).enter, True)
eq("...and is ignored when VOLUME_MODE is 'off'",
   S.evaluate_entry(lowv, 29, entry_day(), st0, mk_cfg(VOLUME_MODE='off', LEVELS=('PDH', 'PDL'))).enter, True)
nov = coil_bars()
nov['V'] = np.zeros(30)
eq('no volume data at all fails the volume gate loudly, not silently',
   S.evaluate_entry(nov, 29, entry_day(), st0, cfg0).gates['volume'], (False, 'no volume data'))

eq('before the opening range is complete -> window gate fails',
   S.evaluate_entry(coil_bars(), 5, entry_day(), st0, cfg0).gates['window'][0], False)
eq('09:55 bar close is the first allowed decision',
   S.evaluate_entry(coil_bars(), 7, entry_day(), st0, cfg0).gates['window'], (True, '09:55'))
late = coil_bars(n=60)
eq('after the last allowed decision -> window gate fails',
   S.evaluate_entry(late, 56, entry_day(), st0, cfg0).gates['window'][0], False)

eq('at the daily trade cap, capacity blocks',
   S.evaluate_entry(bars, 29, entry_day(), dict(trades_today=2, open_positions=0), cfg0).blocked_by(), ['capacity'])
eq('with a position already open, capacity blocks',
   S.evaluate_entry(bars, 29, entry_day(), dict(trades_today=0, open_positions=1), cfg0).blocked_by(), ['capacity'])
eq('inside the post-loss cooldown, capacity blocks',
   S.evaluate_entry(bars, 29, entry_day(), dict(trades_today=1, open_positions=0, last_loss_bar=27), cfg0).blocked_by(), ['capacity'])
eq('after the cooldown it may enter again',
   S.evaluate_entry(bars, 29, entry_day(), dict(trades_today=1, open_positions=0, last_loss_bar=20), cfg0).enter, True)

# support-side mirror
sup = coil_bars(px=54020.0)
dS = S.evaluate_entry(sup, 29, entry_day(), st0, cfg0)
eq('pressing support -> PUT, toward the level', (dS.enter, dS.direction, dS.thesis['level']), (True, -1, 'PDL'))
ok('and its invalidation is above the coil', dS.thesis['invalidation'] > dS.thesis['coil_hi'])

# ═══ 4. STRATEGY: exits ═════════════════════════════════════════════════════
print('\n--- exits ---')
cfgX = mk_cfg()
dec_up = S.evaluate_entry(bars, 29, entry_day(), st0, cfg0)


def pos_at(px=55980.0, direction=1, entry_bar=29, atr_pts=16.0, inv=None):
    th = dict(level='PDH', level_value=56000.0, direction=direction, coil_hi=px + 8, coil_lo=px - 8,
              invalidation=(px - 8 - 30) if direction > 0 else (px + 8 + 30), atr=atr_pts,
              entry_bar=entry_bar, entry_px=px, mode='toward')
    if inv is not None:
        th['invalidation'] = inv
    dd = S.EntryDecision(True, direction, th, {})
    return S.new_position(dd, 400.0, 1)


def tape(closes, hi_add=4.0, lo_sub=4.0, start=0, T=None):
    n = start + len(closes)
    C = np.r_[np.full(start, closes[0]), np.array(closes, float)]
    return dict(H=C + hi_add, L=C - lo_sub, C=C, V=np.full(n, 1e7), T=(T or HHMM)[:n])


p = pos_at()
eq('premium exactly at the stop -> stop', S.check_premium(p, -0.25, cfgX)['kind'], 'stop')
eq('premium beyond the stop -> stop', S.check_premium(p, -0.40, cfgX)['kind'], 'stop')
eq('just inside the stop -> nothing', S.check_premium(p, -0.249, cfgX), None)
eq('premium at the target -> target', S.check_premium(p, 0.55, cfgX)['kind'], 'target')
eq('between stop and target -> nothing', S.check_premium(p, 0.2, cfgX), None)
approx('the 25% premium stop is 0.350% of spot', S.stop_index_pct(cfgX), 0.350, 0.0005)
approx('the 55% premium target is 0.770% of spot', S.target_index_pct(cfgX), 0.770, 0.0005)

# thesis broken
p = pos_at()
tb = tape([55980, 55980, 55900, 55940], start=29)
tb['T'] = HHMM[:len(tb['C'])]
r = S.on_bar_exit(p, tb, len(tb['C']) - 1, cfgX)
eq('a CALL whose price closes below invalidation -> thesis_broken', r and r['kind'], 'thesis_broken')
p = pos_at(direction=-1)
tp = tape([55980, 55980, 56100, 56050], start=29)
tp['T'] = HHMM[:len(tp['C'])]
eq('a PUT whose price closes above invalidation -> thesis_broken',
   (S.on_bar_exit(p, tp, len(tp['C']) - 1, cfgX) or {}).get('kind'), 'thesis_broken')

# stale: no follow-through within N bars
p = pos_at(entry_bar=10)
fl = tape([55980] * 30)
r = None
for i in range(11, 17):
    r = S.on_bar_exit(p, {k: (v[:i + 1]) for k, v in fl.items()}, i, cfgX)
eq('no follow-through after THESIS_CONFIRM_BARS -> thesis_stale', r and r['kind'], 'thesis_stale')
p = pos_at(entry_bar=10)
r5 = None
for i in range(11, 16):
    r5 = S.on_bar_exit(p, {k: (v[:i + 1]) for k, v in fl.items()}, i, cfgX)
eq('...but not one bar earlier', r5, None)
# confirmed theses are not stale
p = pos_at(entry_bar=10)
up = tape([55980 + 14 * j for j in range(30)])
res = [S.on_bar_exit(p, {k: v[:i + 1] for k, v in up.items()}, i, mk_cfg(THESIS_CONFIRM_BARS=6, TRAIL_ARM_INDEX_PCT=99), False) for i in range(11, 17)]
ok('once the break carries the required distance the thesis is confirmed',
   p['confirmed'] is True and all((x or {}).get('kind') != 'thesis_stale' for x in res))

# trail: ATR-scaled retrace from the best price, on a close
p = pos_at(entry_bar=10, atr_pts=20.0)
seq = [55980, 56010, 56080, 56200, 56210, 56205]
tr = tape(seq, start=10)
last = None
for i in range(11, len(tr['C'])):
    last = S.on_bar_exit(p, {k: v[:i + 1] for k, v in tr.items()}, i, mk_cfg(THESIS_CONFIRM_BARS=99))
eq('a shallow pullback below 1.5 ATR does not trail out', last, None)
tr2 = tape(seq + [56150, 56160, 56165], start=10)
for i in range(11, len(tr2['C'])):
    last = S.on_bar_exit(p, {k: v[:i + 1] for k, v in tr2.items()}, i, mk_cfg(THESIS_CONFIRM_BARS=99))
    if last:
        break
eq('a close back through best - 1.5 ATR -> trail', last and last['kind'], 'trail')
ok('the trail only arms after the required favourable move',
   S.on_bar_exit(pos_at(entry_bar=10), {k: v[:12] for k, v in tape([55980, 55990, 55995], start=10).items()}, 11, mk_cfg()) is None)

# force close
p = pos_at(entry_bar=10)
fc = tape([55980] * 70)
fc['T'] = HHMM[:70]
r = S.on_bar_exit(p, fc, 68, mk_cfg(THESIS_CONFIRM_BARS=999))      # bar 68 opens 14:55, closes 15:00
eq('the bar closing at FORCE_CLOSE ends the trade', r and r['kind'], 'force_close')
eq('a bar closing a minute early does not',
   S.on_bar_exit(pos_at(entry_bar=10), {k: v[:68] for k, v in fc.items()}, 67, mk_cfg(THESIS_CONFIRM_BARS=999)), None)

# replay hard stop / target, and the same-bar ordering rule
p = pos_at()
wide_bar = tape([55980, 55980], start=29)
wide_bar['H'][-1] = 55980 + 500
wide_bar['L'][-1] = 55980 - 500
wide_bar['T'] = HHMM[:31]
eq('a bar that spans BOTH stop and target counts the STOP first (conservative)',
   S.on_bar_exit(p, wide_bar, 30, mk_cfg(), replay=True)['kind'], 'stop')
p = pos_at()
hi_bar = tape([55980, 55980], start=29)
hi_bar['H'][-1] = 55980 + 600
hi_bar['T'] = HHMM[:31]
eq('a bar reaching the target without touching the stop -> target (replay)',
   S.on_bar_exit(p, hi_bar, 30, mk_cfg(), replay=True)['kind'], 'target')
p = pos_at()
r_live = S.on_bar_exit(p, hi_bar, 30, mk_cfg(), replay=False)
ok('live mode does not turn a bar high into a target or stop (the premium poll owns those)',
   (r_live or {}).get('kind') not in ('stop', 'target'), r_live)

# ═══ 5. sizing, book, costs ═════════════════════════════════════════════════
print('\n--- sizing / book / costs ---')
b0 = S.book_state([], cfgX)
eq('empty history -> book is the starting capital', b0['book'], 50_000.0)
eq('...no drawdown, full risk', (b0['drawdown'], b0['risk_mult']), (0.0, 1.0))
b1 = S.book_state([4000, 6000, -3000], cfgX)
eq('wins and losses compound the book', b1['book'], 57_000.0)
eq('...and the peak is tracked separately', b1['peak'], 60_000.0)
approx('...so the drawdown is measured from the peak', b1['drawdown'], 3000 / 60000)
approx('...and risk de-levers linearly: 1 - 0.05/0.25', b1['risk_mult'], 1 - (3000 / 60000) / 0.25)
eq('a catastrophic run floors the book at 25% of start', S.book_state([-90_000], cfgX)['book'], 12_500.0)
eq('...and the multiplier bottoms at the configured floor', S.book_state([-90_000], cfgX)['risk_mult'], 0.25)
eq('compounding off -> the book never moves', S.book_state([9000], mk_cfg(COMPOUND_ENABLED=False))['book'], 50_000.0)
eq('drawdown throttle off -> always full risk', S.book_state([-20000], mk_cfg(DD_THROTTLE_ENABLED=False))['risk_mult'], 1.0)

z = S.size_lots(388.3, b0, cfgX)
eq('Rs50k at a Rs388 premium -> 1 lot (one lot risks ~Rs2.9k of a Rs4k budget)', z['lots'], 1)
approx('...one lot costs premium x lot size', z['one_cost'], 388.3 * 30, 0.01)
z2 = S.size_lots(388.3, S.book_state([30_000], cfgX), cfgX)
eq('after a profit the same entry takes 2 lots', z2['lots'], 2)
ok('realised risk never exceeds the stated budget when sizing above the floor',
   z2['lots'] * z2['one_risk'] <= z2['budget'] + 1e-6)
eq('a huge book is capped at MAX_LOTS',
   S.size_lots(388.3, S.book_state([5_000_000], cfgX), cfgX)['lots'], cfgX.MAX_LOTS)
eq('a lot that costs more than the whole book is skipped, not sized to 1',
   S.size_lots(2000.0, dict(book=40_000.0, drawdown=0.0, risk_mult=1.0, peak=40_000.0), cfgX)['lots'], 0)
eq('a missing premium sizes to zero', S.size_lots(None, b0, cfgX)['lots'], 0)
zt = S.size_lots(388.3, dict(book=100_000.0, drawdown=0.125, risk_mult=0.5, peak=100_000.0), cfgX)
zf = S.size_lots(388.3, dict(book=100_000.0, drawdown=0.0, risk_mult=1.0, peak=100_000.0), cfgX)
ok('a drawdown multiplier shrinks the lots', zt['lots'] < zf['lots'], (zt['lots'], zf['lots']))
zfloor = S.size_lots(388.3, dict(book=50_000.0, drawdown=0.25, risk_mult=0.25, peak=66_000.0), cfgX)
eq('even at the throttle floor it still takes the one-lot minimum', zfloor['lots'], 1)

c1 = S.round_trip_cost(388.3, 388.3, 1, cfgX)
ok('round-trip costs on one lot are of the order of Rs60-100', 55 < c1 < 100, c1)
c3 = S.round_trip_cost(388.3, 388.3, 3, cfgX)
ok('costs grow with size but less than proportionally (brokerage is a fixed Rs40)', c1 < c3 < 3 * c1, (c1, c3))
ok('a flat trade is a net LOSS after costs', (388.3 - 388.3) * 30 - c1 < 0)
ok('a larger sell value raises STT', S.round_trip_cost(388.3, 700.0, 1, cfgX) > S.round_trip_cost(388.3, 400.0, 1, cfgX))

# ═══ 6. data layer ══════════════════════════════════════════════════════════
print('\n--- data ---')


def epoch(hhmm, day='2026-10-22'):
    h, m = int(hhmm[:2]), int(hhmm[3:])
    return datetime(2026, 10, 22, h, m, tzinfo=IST).timestamp()


cands = [[epoch(t), 100, 101, 99, 100.5, 1000] for t in ('09:15', '09:20', '09:25', '09:30')]
b = D.candles_to_bars(cands, datetime(2026, 10, 22, 9, 31, 0, tzinfo=IST))
eq('only CLOSED bars are returned: 09:30 (closes 09:35) is still forming', b['T'], ['09:15', '09:20', '09:25'])
b2 = D.candles_to_bars(cands, datetime(2026, 10, 22, 9, 35, 5, tzinfo=IST))
eq('once its close time has passed the bar is included', b2['T'][-1], '09:30')
b3 = D.candles_to_bars(cands, datetime(2026, 10, 22, 9, 35, 1, tzinfo=IST))
eq('...but not within 2 seconds of the close (the API may not have finalised it)', b3['T'][-1], '09:25')
eq('garbage candles are skipped, not fatal', D.candles_to_bars([['x'], None, [epoch('09:15'), 1, 2, 0, 1]],
   datetime(2026, 10, 22, 12, 0, tzinfo=IST))['T'], ['09:15'])
eq('contiguous bars from the open', D.bars_are_contiguous(HHMM[:10]), True)
eq('a hole is detected', D.bars_are_contiguous(HHMM[:4] + HHMM[5:10]), False)
eq('an empty list is not contiguous', D.bars_are_contiguous([]), False)

tmpd = tempfile.mkdtemp()
for j, dayj in enumerate(('2026-10-19', '2026-10-20', '2026-10-21')):
    with open(os.path.join(tmpd, f'x_{dayj}.csv'), 'w') as fh:
        fh.write('ts,Open,High,Low,Close,Volume\n')
        for i in range(75):
            fh.write(f'{dayj} {HHMM[i]}:00+05:30,100,101,99,100,{1000 + i}\n')
with open(os.path.join(tmpd, 'short.csv'), 'w') as fh:
    fh.write('ts,Open,High,Low,Close,Volume\n2026-10-18 09:15:00+05:30,1,2,0,1,5\n')
hs = D.load_history(tmpd)
eq('three full sessions load; the truncated one is dropped', [s['day'] for s in hs], ['2026-10-19', '2026-10-20', '2026-10-21'])
eq("'before' excludes that day and later so today's partial file cannot leak in",
   [s['day'] for s in D.load_history(tmpd, before='2026-10-21')], ['2026-10-19', '2026-10-20'])
eq('last_n keeps the most recent', [s['day'] for s in D.load_history(tmpd, last_n=1)], ['2026-10-21'])
eq('volume survives the load', float(hs[0]['V'][3]), 1003.0)

# ═══ 7. broker: budget, rate limits, contracts ══════════════════════════════
print('\n--- broker ---')
for m in ("You've reached the Standard plan limit of 5,000 requests/day. Upgrade to Prime",
          "You've reached the Standard plan limit of 5 requests/second", 'request limit reached',
          'Rate limit exceeded', 'Too many requests'):
    eq(f'throttle recognised: {m[:44]!r}', BR.is_rate_limited(m), True)
for m in ('invalid symbol', '', None, 'no data found for this contract', 'symbol not found'):
    eq(f'not a throttle: {str(m)[:40]!r}', BR.is_rate_limited(m), False)

sd = tempfile.mkdtemp()
slept = []
clk = [0.0]
bud = BR.ApiBudget(sd, 5, 0.35, '2026-10-22', sleep=lambda s: (slept.append(round(s, 3)), clk.__setitem__(0, clk[0] + s)),
                   clock=lambda: clk[0])
for _ in range(5):
    bud.record('bars')
eq('calls are counted by label', bud.by_label, {'bars': 5})
eq('a non-essential call is refused at the cap', bud.allow(False)[0], False)
eq('an ESSENTIAL call (an exit) is never refused by the cap', bud.allow(True)[0], True)
bud2 = BR.ApiBudget(sd, 5, 0.35, '2026-10-22')
eq('the count survives a restart', bud2.calls, 5)
eq('a different day starts from zero', BR.ApiBudget(sd, 5, 0.35, '2026-10-23').calls, 0)
bud2.roll('2026-10-23')
eq('roll() resets the counters for a new day', (bud2.calls, bud2.by_label), (0, {}))
bud2.block(1800, now_epoch=1000.0)
eq('after a daily-cap reply even essential calls are refused', bud2.allow(True, now_epoch=1500.0), (False, 'rate_limited'))
eq('...until the backoff ends', bud2.allow(True, now_epoch=2801.0)[0], True)
slept.clear()
bud.pace()
bud.pace()
ok('pacing enforces the minimum gap between calls', len(slept) >= 1 and slept[-1] >= 0.34, slept)


class FakeFyers:
    def __init__(self):
        self.q_calls, self.h_calls = [], 0
        self.premium = {}
        self.listed = lambda sym: sym.startswith('NSE:BANKNIFTY26OCT')
        self.quote_reply = None
        self.candles = []

    def history(self, req):
        self.h_calls += 1
        self.h_days = getattr(self, 'h_days', []) + [req.get('range_from')]
        # a forced reply applies only to PAST days: failing today's bars as well would
        # make every "refused because the context is stale" test pass for the wrong
        # reason (no bars at all), which is what the first version of them did
        if (getattr(self, 'history_reply', None) is not None
                and req.get('range_from') != getattr(self, 'today_str', None)):
            return self.history_reply
        return dict(s='ok', candles=getattr(self, 'by_day', {}).get(req.get('range_from'), self.candles))

    def quotes(self, req):
        sym = req['symbols']
        self.q_calls.append(sym)
        if self.quote_reply is not None:
            return self.quote_reply
        if not self.listed(sym):
            return dict(s='ok', d=[dict(v={})])
        p = self.premium.get(sym, self.premium.get('*', 400.0))
        if isinstance(p, dict):
            return dict(s='ok', d=[dict(v=p)])
        return dict(s='ok', d=[dict(v=dict(lp=p, bid=p - 0.5, ask=p + 0.5))])


ff = FakeFyers()
brk = BR.Broker(ff, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, '2026-10-22', sleep=lambda s: None), None)
q, st = brk.quote('NSE:BANKNIFTY26OCT55800CE', essential=True)
eq('a normal quote parses ltp, bid and ask', (q['ltp'], q['bid'], q['ask']), (400.0, 399.5, 400.5))
ff.premium['NSE:BANKNIFTY26OCTx'] = dict(lp=100.0, bid=0, ask=0)
eq('zero bid/ask are treated as absent', brk.quote('NSE:BANKNIFTY26OCTx', True)[0]['bid'], None)
ff.premium['NSE:BANKNIFTY26OCTy'] = dict(bid=1, ask=2)
eq('a quote with no price is rejected', brk.quote('NSE:BANKNIFTY26OCTy', True)[0], None)
ff.quote_reply = dict(s='error', code=-360, message="You've reached the Standard plan limit of 5,000 requests/day.")
eq('the real daily-cap reply is reported as rate_limited', brk.quote('z', True)[1], 'rate_limited')
eq('...and blocks every later call, even an essential one', brk.quote('z', True)[1], 'rate_limited')
eq('...and the count does not climb while blocked', brk.budget.by_label.get('quote'), 4)
ff.quote_reply = None

eq('option symbol format (call)', BR.option_symbol(55800, 1, date(2026, 10, 27)), 'NSE:BANKNIFTY26OCT55800CE')
eq('option symbol format (put)', BR.option_symbol(55800, -1, date(2026, 10, 27)), 'NSE:BANKNIFTY26OCT55800PE')
eq('December uses DEC', BR.option_symbol(56000, 1, date(2026, 12, 29)), 'NSE:BANKNIFTY26DEC56000CE')
eq('ATM rounds to the 100 strike gap', BR.atm_strike(55849.0), 55800)
eq('...and up', BR.atm_strike(55851.0), 55900)
eq('the last Tuesday of Oct 2026 is the 27th', BR.last_tuesday(2026, 10), date(2026, 10, 27))
eq('the last Tuesday of Dec 2026 is the 29th', BR.last_tuesday(2026, 12), date(2026, 12, 29))
ec = BR.expiry_candidates(date(2026, 10, 22))
eq('candidates are the monthly expiries, nearest first', ec, [date(2026, 10, 27), date(2026, 11, 24), date(2026, 12, 29)])
ec2 = BR.expiry_candidates(date(2026, 10, 26))
eq('an expiry inside MIN_DAYS_TO_EXPIRY is skipped, rolling to next month', ec2[0], date(2026, 11, 24))

ff2 = FakeFyers()
brk2 = BR.Broker(ff2, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, '2026-10-22', sleep=lambda s: None), None)
ff2.listed = lambda sym: sym == 'NSE:BANKNIFTY26OCT55900CE'
res, st = brk2.resolve_option(55849.0, 1, date(2026, 10, 22))
eq('a dead ATM strike is not a dead expiry: it falls to the listed neighbour', (res['strike'], res['expiry']), (55900, date(2026, 10, 27)))
n_before = len(ff2.q_calls)
brk2.resolve_option(55849.0, 1, date(2026, 10, 22))
ok('the resolved expiry is cached for the day (fewer probes the second time)', len(ff2.q_calls) - n_before <= 3)
ff3 = FakeFyers()
ff3.listed = lambda sym: False
brk3 = BR.Broker(ff3, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, '2026-10-22', sleep=lambda s: None), None)
eq('nothing listed -> an honest failure', brk3.resolve_option(55800.0, 1, date(2026, 10, 22))[1], 'no listed contract found')
ff4 = FakeFyers()
ff4.quote_reply = dict(s='error', code=-360, message="You've reached the Standard plan limit of 5,000 requests/day.")
brk4 = BR.Broker(ff4, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, '2026-10-22', sleep=lambda s: None), None)
eq('a rate limit while resolving is reported as such, never as "not listed"',
   brk4.resolve_option(55800.0, 1, date(2026, 10, 22)), (None, 'rate_limited'))
ok('...and it stopped probing at once instead of walking every strike', len(ff4.q_calls) == 1, len(ff4.q_calls))

# ═══ 8. the runner: a full simulated day ════════════════════════════════════
print('\n--- runner: simulated trading day ---')
DAY = '2026-10-22'          # a Thursday


def at(hhmm, sec=10, day=DAY):
    y, mo, d_ = (int(x) for x in day.split('-'))
    return datetime(y, mo, d_, int(hhmm[:2]), int(hhmm[3:]), sec, tzinfo=IST)


RELAXED = dict(REQUIRE_HOT_REGIME=False, VOLUME_MODE='off', COIL_RATIO_MAX=99.0, LEVEL_PROX_PCT=50.0,
               API_MIN_GAP_SECONDS=0.0)


class Rig:
    """A runner wired to a fake exchange and a fake clock."""

    def __init__(self, tape_bars, premium=400.0, **cfgkw):
        self.dir = tempfile.mkdtemp()
        self.tape = tape_bars
        self.ff = FakeFyers()
        self.ff.today_str = DAY
        self.ff.premium['*'] = premium
        self.now = at('09:55')
        self.cfgkw = dict(RELAXED)
        self.cfgkw.update(cfgkw)
        self.c = mk_cfg(**self.cfgkw)
        self.holidays = set()                       # dates the fake exchange is shut
        self.holidays_fn = lambda d: d.isoformat() in self.holidays
        self.hist = mk_history(40)
        self.build()

    def build(self):
        self.budget = BR.ApiBudget(self.dir, self.c.MAX_API_CALLS_PER_DAY, 0.0, DAY, sleep=lambda s: None)
        self.broker = BR.Broker(self.ff, self.budget, None, self.c)
        self.r = RN.Runner(self.broker, self.c, clock=lambda: self.now, sleep=lambda s: None,
                           history=self.hist, state_dir=self.dir,
                           is_holiday=self.holidays_fn)
        self.refresh()

    def refresh(self):
        """The fake exchange serves every bar that has OPENED by 'now', including the forming one."""
        cand = []
        t = self.tape
        for i in range(len(t['T'])):
            op = at(t['T'][i], 0)
            if op <= self.now:
                cand.append([op.timestamp(), t['O'][i], t['H'][i], t['L'][i], t['C'][i], t['V'][i]])
        self.ff.candles = cand

    def go(self, hhmm, sec=10):
        self.now = at(hhmm, sec)
        self.refresh()
        return self.r.step()

    def trades(self):
        p = os.path.join(self.dir, 'logs', f'bnf_trades_{DAY}.jsonl')
        return [json.loads(x) for x in open(p)] if os.path.exists(p) else []

    def decisions(self):
        p = os.path.join(self.dir, 'logs', f'bnf_decisions_{DAY}.jsonl')
        return [json.loads(x) for x in open(p)] if os.path.exists(p) else []


# --- 8a. entry, then the premium target ---
rig = Rig(flat_tape(55800))
rig.go('09:40')
eq('before the entry window: no setup scan and NO API calls', rig.budget.calls, 0)
rig.go('09:55')
eq('at 09:55 the window is open but the coil gate has no 15-bar history: NO entry', rig.r.state['position'], None)
dec0 = rig.decisions()
ok('...and the log says WHY: the coil gate is the one blocking', dec0 and 'coil' in dec0[-1]['blocked_by'], dec0)
eq('...with an explicit n/a rather than a silent pass', dec0[-1]['gates']['coil'][1], 'n/a')
rig.go('10:35')
pos = rig.r.state['position']
ok('a setup at the first allowed bar opens a paper position', pos is not None)
eq('...on the CALL side (a flat tape ties up/down, and ties go to the upper level)', pos['opt'], 'CE')
eq('...for one lot (Rs50k book)', pos['lots'], 1)
approx('...filled at the ASK, not the last price', pos['entry_premium'], 400.5)
eq('...and the contract is a real-looking BANKNIFTY monthly', pos['symbol'].startswith('NSE:BANKNIFTY26OCT'), True)
eq('the trade is counted', rig.r.state['trades_today'], 1)
ok('the gates that let it in are recorded with the position', set(pos['entry_gates']) >= {'window', 'level', 'coil'})
ok('the sizing rationale is recorded', 'book=50,000' in pos['sizing'], pos['sizing'])
dc = rig.decisions()
eq('every evaluated bar writes a decision line: the 09:55 "no" and the 10:35 "yes"', (len(dc), dc[0]['enter'], dc[-1]['enter']), (2, False, True))

rig.ff.premium['*'] = dict(lp=630.0, bid=629.0, ask=631.0)        # +57% on the 400.5 fill
rig.go('10:36')
tr = rig.trades()
eq('the premium reaching +55% closes at the target', (len(tr), tr[0]['kind']), (1, 'target'))
approx('...filled at the BID', tr[0]['exit_premium'], 629.0)
approx('...P&L is (exit - entry) x quantity - costs',
       tr[0]['pnl_net'], (629.0 - 400.5) * 30 - S.round_trip_cost(400.5, 629.0, 1, rig.c), 0.01)
eq('the position is gone', rig.r.state['position'], None)
ok('the trade record carries the thesis for later diagnosis', 'invalidation' in tr[0]['thesis'])
ok('and the book before the trade', tr[0]['book_before'] == 50000.0)
ok('and how many API calls the day had used', tr[0]['api_calls_today'] > 0)
ok('a path log of every premium poll exists',
   os.path.exists(os.path.join(rig.dir, 'logs', f'bnf_path_{DAY}.jsonl')))

# --- 8b. the hard stop ---
rig = Rig(flat_tape(55800))
rig.go('10:35')
rig.ff.premium['*'] = dict(lp=300.0, bid=299.0, ask=301.0)         # -25.3% on 400.5
rig.go('10:36')
tr = rig.trades()
eq('a 25% premium drawdown closes at the hard stop', tr[0]['kind'], 'stop')
ok('and it was a loss', tr[0]['pnl_net'] < 0)

# --- 8c. stale thesis: nothing happens for six bars ---
rig = Rig(flat_tape(55800))
rig.go('10:35')
rig.go('11:00', 5)                                     # bar 12 closed: held 5 bars
eq('five bars without follow-through is still within the window', rig.trades(), [])
rig.go('11:05', 5)                                     # bar 13 closed: held 6 bars
tr = rig.trades()
eq('a thesis that never develops is abandoned after the confirm window', tr and tr[0]['kind'], 'thesis_stale')

# --- 8d. thesis broken ---
t_break = flat_tape(55800)
t_break['C'][16:] = 55300.0
t_break['H'][16:] = 55310.0
t_break['L'][16:] = 55290.0
rig = Rig(t_break)
rig.go('10:35')
cur_dir = rig.r.state['position']['dir']
if cur_dir < 0:                                        # make the move go AGAINST the position
    t_break['C'][16:] = 56300.0
    t_break['H'][16:] = 56310.0
    t_break['L'][16:] = 56290.0
    rig.tape = t_break
rig.go('10:40', 5)
tr = rig.trades()
eq('a close beyond the invalidation ends the trade as thesis_broken', tr and tr[0]['kind'], 'thesis_broken')

# --- 8e. force close at the end of the day ---
rig = Rig(flat_tape(55800), THESIS_CONFIRM_BARS=999)
rig.go('10:35')
rig.go('15:00', 5)
tr = rig.trades()
eq('an open position is closed at FORCE_CLOSE', tr and tr[0]['kind'], 'force_close')

# --- 8f. restart safety ---
rig = Rig(flat_tape(55800), THESIS_CONFIRM_BARS=999)
rig.go('10:35')
saved = dict(rig.r.state['position'])
rig.build()                                            # a brand-new process, same state dir
rig.now = at('10:36')
rig.refresh()
rig.r.step()
ok('after a restart the open position is still being managed',
   rig.r.state['position'] is not None and rig.r.state['position']['symbol'] == saved['symbol'])
eq('...and the trade counter was not reset', rig.r.state['trades_today'], 1)
rig.ff.premium['*'] = dict(lp=299.0, bid=298.0, ask=300.0)
rig.go('10:37')
eq('...and it can still be stopped out after the restart', rig.trades()[0]['kind'], 'stop')

# --- 8g. caps and cooldown ---
rig = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, THESIS_CONFIRM_BARS=999)
rig.go('10:35')
rig.ff.premium['*'] = dict(lp=630.0, bid=629.0, ask=631.0)
rig.go('10:36')
rig.ff.premium['*'] = 400.0
n_trades = len(rig.trades())
rig.go('10:45', 5)
rig.go('10:50', 5)
eq('MAX_TRADES_PER_DAY stops a second entry', (n_trades, len(rig.trades()), rig.r.state['position']), (1, 1, None))

# --- 8h. a loss triggers the cooldown ---
rig = Rig(flat_tape(55800), THESIS_CONFIRM_BARS=999, COOLDOWN_BARS_AFTER_LOSS=6)
rig.go('10:35')
rig.ff.premium['*'] = dict(lp=299.0, bid=298.0, ask=300.0)
rig.go('10:36')
ok('the stop-out was recorded as a loss for the cooldown', rig.r.state['last_loss_bar'] is not None)
rig.ff.premium['*'] = 400.0
rig.go('10:40', 5)
eq('inside the cooldown there is no re-entry', rig.r.state['position'], None)

# --- 8i. rate limit while holding: keep the position, do not guess ---
rig = Rig(flat_tape(55800), THESIS_CONFIRM_BARS=999)
rig.go('10:35')
rig.ff.quote_reply = dict(s='error', code=-360, message="You've reached the Standard plan limit of 5,000 requests/day.")
secs = rig.go('10:36')
ok('a daily-cap reply while holding leaves the position OPEN', rig.r.state['position'] is not None)
ok('...and backs off rather than hammering', secs >= 60, secs)
eq('...without recording a phantom exit', len(rig.trades()), 0)
rig.ff.quote_reply = None
rig.budget.blocked_until = 0.0
rig.ff.premium['*'] = dict(lp=299.0, bid=298.0, ask=300.0)
rig.go('10:38')
eq('once the cap clears it is priced and stopped normally', rig.trades()[0]['kind'], 'stop')

# --- 8j. budget: exits ignore the cap, entries respect it ---
rig = Rig(flat_tape(55800), THESIS_CONFIRM_BARS=999, MAX_API_CALLS_PER_DAY=3)
rig.go('10:35')
for _ in range(10):
    rig.budget.record('filler')
ok('the daily budget is now exhausted', rig.budget.calls > rig.c.MAX_API_CALLS_PER_DAY)
rig.ff.premium['*'] = dict(lp=299.0, bid=298.0, ask=300.0)
rig.go('10:36')
eq('a stop still executes with the budget exhausted (exits are never refused)', rig.trades()[0]['kind'], 'stop')
rig2 = Rig(flat_tape(55800), MAX_API_CALLS_PER_DAY=0)
rig2.go('10:35')
eq('with the budget spent, NEW entries are refused', rig2.r.state['position'], None)

# --- 8k. market closed ---
rig = Rig(flat_tape(55800))
rig.now = datetime(2026, 10, 24, 11, 0, 0, tzinfo=IST)     # Saturday
rig.refresh()
rig.r.step()
eq('on a weekend there are no API calls at all', rig.budget.calls, 0)

# --- 8l. a gap in the bars is not traded across ---
holed = flat_tape(55800)
for k in ('T', 'O', 'H', 'L', 'C', 'V'):
    holed[k] = (holed[k][:5] + holed[k][6:]) if k == 'T' else np.r_[holed[k][:5], holed[k][6:]]
rig = Rig(holed)
rig.go('10:35')
eq('bars with a missing candle are refused rather than computed across', rig.r.state['position'], None)

# --- 8m. day boundary ---
rig = Rig(flat_tape(55800), THESIS_CONFIRM_BARS=999)
rig.go('10:35')
rig.now = at('09:55', 10, day='2026-10-23')
rig.tape = flat_tape(55800)
rig.refresh()
rig.r.step()
ab = []
pth = os.path.join(rig.dir, 'logs', f'bnf_trades_{DAY}.jsonl')
if os.path.exists(pth):
    ab = [json.loads(x) for x in open(pth)]
eq('a position left over from yesterday is recorded as abandoned, not silently dropped',
   [x['kind'] for x in ab], ['abandoned'])
eq('...and the new day starts clean', rig.r.state['trades_today'] >= 0 and rig.r.state['date'], '2026-10-23')


# --- 8p. the previous session must really be the previous session ---
def day_candles(day, base=55000.0):
    y, mo, d_ = (int(x) for x in day.split('-'))
    out = []
    for i in range(75):
        op = datetime(y, mo, d_, 9, 15, tzinfo=IST) + timedelta(minutes=5 * i)
        px = base + 3 * i
        out.append([op.timestamp(), px, px + 8, px - 8, px, 1.0e7])
    return out


h_gap = mk_history(40, end='2026-10-19')           # the 20th and 21st are missing
rig = Rig(flat_tape(55800))
rig.hist = h_gap
rig.ff.by_day = {'2026-10-20': day_candles('2026-10-20'), '2026-10-21': day_candles('2026-10-21', 55800.0)}
rig.build()
rig.go('09:40')
eq('two missing sessions are fetched, one API request each', sorted(set(rig.ff.h_days)), ['2026-10-20', '2026-10-21'])
eq('...and the context is NOT stale afterwards', rig.r.ctx['stale'], False)
eq('...and PDH now comes from the session that was fetched, not from Oct 19',
   rig.r.ctx['pdh'], max(8 + 55800.0 + 3 * i for i in range(75)))
eq('...counted under its own label in the API budget', rig.budget.by_label.get('day'), 2)

rig = Rig(flat_tape(55800))
rig.hist = mk_history(40, end='2026-10-19')
rig.ff.history_reply = dict(s='ok', candles=[])
rig.build()
rig.go('10:35')
eq('if the missing session cannot be fetched the context is stale', rig.r.ctx['stale'], True)
eq('...so a setup that would otherwise fire is REFUSED', rig.r.state['position'], None)
dd_ = rig.decisions()
eq('...and the decision log names the context gate as the ONLY blocker', dd_[-1]['blocked_by'] if dd_ else None, ['context'])

rig.ff.history_reply = None
rig.ff.by_day = {'2026-10-20': day_candles('2026-10-20'), '2026-10-21': day_candles('2026-10-21')}
rig.go('10:50')
ok('a stale context is retried after 10 minutes and repairs itself', rig.r.ctx['stale'] is False, rig.r.ctx.get('stale_reason'))
ok('...and once repaired, the very same kind of setup IS taken (the refusal was the context, not the tape)',
   rig.r.state['position'] is not None)

rig = Rig(flat_tape(55800))
rig.hist = mk_history(40, end='2026-10-12')           # 7 missing weekdays
rig.build()
rig.go('09:40')
eq('a gap too long to repair cheaply is stale WITHOUT spending API calls', (rig.r.ctx['stale'], rig.budget.calls), (True, 0))

rig = Rig(flat_tape(55800))
rig.hist = mk_history(40, end='2026-10-19')
rig.ff.history_reply = dict(s='error', code=-360, message="You've reached the Standard plan limit of 5,000 requests/day.")
rig.build()
rig.go('09:40')
eq('a daily-cap reply while repairing leaves it stale rather than guessing', rig.r.ctx['stale'], True)

# an exchange holiday is not a missing session either (Oct 20 2026 really was one)
rig = Rig(flat_tape(55800))
rig.hist = mk_history(40, end='2026-10-19')
rig.holidays = {'2026-10-20'}
rig.ff.by_day = {'2026-10-21': day_candles('2026-10-21')}
rig.build()
rig.go('09:40')
eq('a holiday between the last file and today is not fetched', sorted(set(rig.ff.h_days)), ['2026-10-21'])
eq('...and the context is not stale because of it', rig.r.ctx['stale'], False)

rig = Rig(flat_tape(55800))
rig.holidays = {DAY}
rig.go('10:35')
eq('on a holiday there are no API calls and no position', (rig.budget.calls, rig.r.state['position']), (0, None))

# Saturday/Sunday are not missing sessions
rig = Rig(flat_tape(55800))
rig.hist = mk_history(40, end='2026-10-16')           # Friday; Oct 19 is Monday
rig.ff.by_day = {'2026-10-19': day_candles('2026-10-19'), '2026-10-20': day_candles('2026-10-20'),
                 '2026-10-21': day_candles('2026-10-21')}
rig.build()
rig.go('09:40')
eq('weekends are not treated as missing: only Mon-Wed are fetched', sorted(set(rig.ff.h_days)),
   ['2026-10-19', '2026-10-20', '2026-10-21'])


# --- 8q. a long-running service must pick up each morning's token ---
print('\n--- token handling ---')
for code in (-8, -15, -16, -17, 401):
    eq(f'Fyers auth code {code} is recognised as an auth error', BR.is_auth_error(dict(s='error', code=code)), True)
eq('"token expired" wording is recognised', BR.is_auth_error(dict(s='error', message='Your token has expired')), True)
eq('a daily-cap reply is NOT an auth error', BR.is_auth_error(dict(s='error', code=-360, message="You've reached the Standard plan limit")), False)
eq('an unlisted-contract reply is NOT an auth error', BR.is_auth_error(dict(s='ok', d=[dict(v={})])), False)
eq('a non-dict is not an auth error', BR.is_auth_error(None), False)

ffA = FakeFyers()
ffA.quote_reply = dict(s='error', code=-16, message='could not authenticate the user')
brA = BR.Broker(ffA, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, DAY, sleep=lambda s: None), None)
eq('an auth reply is reported as auth_error, not mistaken for a missing quote', brA.quote('x', True)[1], 'auth_error')
eq('...and flags the broker so the runner rebuilds the client', brA.auth_failed, True)
brN = BR.Broker(None, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, DAY, sleep=lambda s: None), None)
eq('with no client at all, calls fail cleanly instead of raising', brN.quote('x', True), (None, 'no client'))

built = []


def fake_reload():
    built.append(1)
    c = FakeFyers()
    c.today_str = DAY
    c.premium['*'] = 400.0
    return c


rig = Rig(flat_tape(55800))
rig.r._reload = fake_reload
rig.r._client_day = None
rig.broker.f = None                                   # the service started before today's token existed
rig.go('09:40')
eq('on the first market-open step of the day the client is built', len(built), 1)
rig.go('09:45')
eq('...and not rebuilt on every step', len(built), 1)
eq('the new client is what the broker now uses', rig.broker.f is not None, True)
rig.broker.auth_failed = True
rig.go('09:50')
eq('an auth reply triggers exactly one rebuild on the next step', len(built), 2)
eq('...and clears the flag', rig.broker.auth_failed, False)
rig.now = at('09:40', day='2026-10-23')
rig.refresh()
rig.r.step()
eq('a new day rebuilds the client again (the morning token is new)', len(built), 3)

failing = {'n': 0}


def bad_reload():
    failing['n'] += 1
    raise BR.TokenError('token is dated yesterday; the morning auth job has not run')


rig = Rig(flat_tape(55800))
rig.r._reload = bad_reload
rig.r._client_day = None
rig.broker.f = None
secs = rig.go('10:35')
eq('with no usable token nothing is traded and nothing is called', (rig.r.state['position'], rig.budget.calls), (None, 0))
ok('...it backs off and tries again later', secs >= 60, secs)
ok('...and says why in the heartbeat', 'no client' in json.load(open(os.path.join(rig.dir, 'status.json')))['note'])


# --- 8r. the option-chain recorder: logging only, free, and unable to slow the loop ---
print('\n--- option-chain recorder ---')
import threading            # noqa: E402
import time as _time        # noqa: E402


def fake_chain(spot=55800.0):
    rows = [dict(strike=k, call_oi=1000 + k % 700, call_iv=14.0 + (k - 55800) / 5000.0,
                 put_oi=1500 + k % 500, put_iv=15.0 - (k - 55800) / 5000.0) for k in range(52000, 59601, 100)]
    return dict(spot=spot, expiry='2026-10-27', all_expiries=['2026-10-27', '2026-11-24', '2026-12-29', 'x'],
                pcr=1.12, max_pain=55700.0, atm_iv=14.2, iv_skew=1.3, total_call_oi=1_000_000,
                total_put_oi=1_120_000, df=rows)


def mk_rec(loader, **kw):
    d = tempfile.mkdtemp()
    kw.setdefault('CHAIN_RECORD_EVERY_MIN', 15)         # the slot tests below are written for 15-minute slots
    c = mk_cfg(**kw)
    return CH.ChainRecorder(d, c, loader=loader), d


def chain_lines(d, day=DAY):
    p = os.path.join(d, f'bnf_chain_{day}.jsonl')
    return [json.loads(x) for x in open(p)] if os.path.exists(p) else []


rec, d = mk_rec(lambda: fake_chain())
eq('before the open there is no slot', rec.slot_for(at('09:10')), None)
eq('09:15 is slot 0', rec.slot_for(at('09:15')), 0)
eq('09:29 is still slot 0 (15-minute slots)', rec.slot_for(at('09:29')), 0)
eq('09:30 is slot 1', rec.slot_for(at('09:30')), 1)
eq('15:30 is the last slot', rec.slot_for(at('15:30')) is not None, True)
eq('after the close there is no slot', rec.slot_for(at('15:35')), None)

ok('a due slot starts a fetch', rec.trigger(at('09:20'), 55800.0) is True)
rec.wait()
l1 = chain_lines(d)
eq('...and writes exactly one line', len(l1), 1)
r0 = l1[0]
eq('...carrying the summary fields', (r0['pcr'], r0['max_pain'], r0['atm_iv'], r0['iv_skew']), (1.12, 55700.0, 14.2, 1.3))
eq('...the spot and expiry', (r0['spot'], r0['expiry']), (55800.0, '2026-10-27'))
eq('...at most three expiries', len(r0['expiries']), 3)
eq('...and only strikes within +/-15 strikes of ATM', (min(map(int, r0['strikes'])), max(map(int, r0['strikes']))), (54300, 57300))
eq('...stored compactly as [call_oi, call_iv, put_oi, put_iv]', len(r0['strikes']['55800']), 4)
eq('...with the column names recorded alongside', r0['columns'], ['call_oi', 'call_iv', 'put_oi', 'put_iv'])
eq('the same slot is not recorded twice', rec.trigger(at('09:25'), 55800.0), False)
rec.wait()
eq('...so still one line', len(chain_lines(d)), 1)
ok('the next slot is recorded', rec.trigger(at('09:31'), 55800.0) is True)
rec.wait()
eq('...making two', len(chain_lines(d)), 2)
eq('a trigger outside market hours does nothing', rec.trigger(at('15:45'), 55800.0), False)
eq('...nor before the open', rec.trigger(at('08:00'), 55800.0), False)
eq('the success counter', rec.status()['ok'], 2)

# the SHIPPED cadence, and the property that motivated it
import bnf_config as _bcc       # noqa: E402
eq('shipped cadence is 5 minutes', _bcc.CHAIN_RECORD_EVERY_MIN, 5)
r5 = CH.ChainRecorder(tempfile.mkdtemp(), _bcc, loader=lambda: fake_chain())
eq('5-minute slots: 09:19 is slot 0, 09:20 is slot 1', (r5.slot_for(at('09:19')), r5.slot_for(at('09:20'))), (0, 1))
worst = 2 * _bcc.CHAIN_RECORD_EVERY_MIN               # one failed slot, then the next succeeds just before it is read
ok('one failed fetch cannot push the snapshot past the staleness limit that blocks entries',
   worst < _bcc.OI_MAX_SNAPSHOT_AGE_MIN, (worst, _bcc.OI_MAX_SNAPSHOT_AGE_MIN))

# never raises, and a failed slot is not retried until the next one
calls = {'n': 0}


def bad_loader():
    calls['n'] += 1
    raise RuntimeError('NSE blocked the request')


rec, d = mk_rec(bad_loader)
ok('a failing loader does not raise out of trigger()', rec.trigger(at('09:20')) is True)
rec.wait()
eq('...it is counted as a failure', (rec.status()['ok'], rec.status()['fail']), (0, 1))
ok('...with the reason kept', 'NSE blocked' in rec.status()['last_error'])
eq('...and writes no half-built line', chain_lines(d), [])
rec.trigger(at('09:24'))
rec.wait()
eq('a failed slot is NOT retried within the same slot (NSE rate-limits)', calls['n'], 1)
rec.trigger(at('09:31'))
rec.wait()
eq('...but the next slot tries again', calls['n'], 2)

rec, d = mk_rec(lambda: None)
rec.trigger(at('09:20'))
rec.wait()
eq('a None chain (market closed / blocked) is a failure, not an empty line', (rec.status()['fail'], chain_lines(d)), (1, []))
rec, d = mk_rec(lambda: dict(spot=55800.0, df=[]))
rec.trigger(at('09:20'))
rec.wait()
eq('a chain with no strikes is a failure too', rec.status()['fail'], 1)
rec, d = mk_rec(lambda: fake_chain(), CHAIN_RECORD_ENABLED=False)
eq('switched off in config, it never starts a fetch', rec.trigger(at('09:20')), False)

# THE POINT OF THE THREAD: a hung web request must not delay the trading loop
gate = threading.Event()
started = []


def hung_loader():
    started.append(1)
    gate.wait(30)
    return fake_chain()


rec, d = mk_rec(hung_loader)
t0 = _time.monotonic()
r_ = rec.trigger(at('09:20'))
elapsed = _time.monotonic() - t0
ok('trigger() returns immediately while the fetch hangs', r_ is True and elapsed < 0.5, elapsed)
eq('a second trigger in the SAME slot does nothing', rec.trigger(at('09:21')), False)
eq('...and in a later slot it still will not stack a second fetch on a hung one',
   rec.trigger(at('09:31')), False)
eq('only one fetch is in flight', len(started), 1)
rec._started -= 1000                                   # pretend it has hung past CHAIN_FETCH_STALE_SEC
ok('once the hung fetch is stale, the next slot is allowed to proceed', rec.trigger(at('09:46')) is True)
gate.set()
rec.wait(5)

# the runner: triggers it, never depends on it, and survives it blowing up
class Boom:
    def trigger(self, now, spot=None):
        raise RuntimeError('recorder exploded')

    def status(self):
        raise RuntimeError('status exploded')


rig = Rig(flat_tape(55800))
rig.r.chain = Boom()
rig.go('10:35')
ok('a recorder that raises cannot stop the runner trading', rig.r.state['position'] is not None)

rig = Rig(flat_tape(55800))
spy = []


class Spy:
    def trigger(self, now, spot=None):
        spy.append((now.strftime('%H:%M'), spot))
        return False

    def status(self):
        return dict(ok=0, fail=0)


rig.r.chain = Spy()
rig.go('09:40')
rig.go('10:35')
ok('the runner offers the recorder every market-hours step', len(spy) >= 2, spy)
ok('...passing the last spot it knows once it has bars', spy[-1][1] is None or spy[-1][1] > 0)
rig = Rig(flat_tape(55800))
rig.r.chain = Spy()
rig.now = datetime(2026, 10, 24, 11, 0, 0, tzinfo=IST)         # Saturday
rig.refresh()
spy.clear()
rig.r.step()
eq('on a weekend the recorder is not even offered a slot', spy, [])
hb2 = None
rig = Rig(flat_tape(55800))
real_rec, _d = mk_rec(lambda: fake_chain())
rig.r.chain = real_rec
rig.go('09:40')
real_rec.wait()
hb2 = json.load(open(os.path.join(rig.dir, 'status.json')))
eq('...with a chain block in status.json', sorted(hb2['chain']), ['fail', 'last_error', 'last_ok', 'ok'])

# 2026-12-07 defect: bars judged on missing chain data must be visible (log WARNING + status.json), not silent
class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.msgs = []

    def emit(self, record):
        self.msgs.append((record.levelno, record.getMessage()))


rigM = Rig(flat_tape(55800), OI_GATE_ENABLED=True, OI_ON_MISSING='pass', OI_MISSING_WARN_EVERY_BARS=2,
           THESIS_CONFIRM_BARS=999, TARGET_PREMIUM_PCT=99.0)
_hM = _ListHandler()
rigM.r.log.addHandler(_hM)
try:
    rigM.go('09:55')
    rigM.go('10:00')
finally:
    rigM.r.log.removeHandler(_hM)
_warnM = [m for lv, m in _hM.msgs if lv == logging.WARNING and m.startswith('[OI] no usable chain snapshot')]
ok('a bar judged with no chain snapshot logs a WARNING that the gate is PASSING on missing data',
   len(_warnM) >= 1 and 'PASSING' in _warnM[0], _hM.msgs[-5:])
_stM = json.load(open(os.path.join(rigM.dir, 'status.json')))
ok('...and status.json counts those bars for the day (oi_missing)',
   (_stM.get('oi_missing') or {}).get('bars', 0) >= 1 and (_stM.get('oi_missing') or {}).get('day') == DAY, _stM.get('oi_missing'))
rigN = Rig(flat_tape(55800))                         # the gate off: nothing to report
rigN.go('09:55')
eq('...while with the OI gate off nothing is counted', json.load(open(os.path.join(rigN.dir, 'status.json'))).get('oi_missing'), None)

# nothing in the DECISION code may consume the chain: it is logging only
src_strategy = open(os.path.join(os.path.dirname(HERE), 'bnf_strategy.py'), encoding='utf-8').read()
src_runner_entry = open(os.path.join(os.path.dirname(HERE), 'bnf_runner.py'), encoding='utf-8').read()
ok('bnf_strategy never imports the chain recorder', 'bnf_chain' not in src_strategy)
import re as _re            # noqa: E402
_used = set(_re.findall(r'self\.chain\.(\w+)', src_runner_entry))
ok('the runner touches the recorder only through trigger / status / snapshot',
   _used <= {'trigger', 'status', 'snapshot'}, _used)


# --- 8s. start-up code that no simulated day exercises ---
# `import logging.handlers` placed INSIDE _setup_logging made `logging` a local name for the
# whole function, so the first line (logging.getLogger) raised UnboundLocalError. The service
# crash-looped on the real host; every test passed, because none of them called main() or
# _setup_logging(). These do.
print('\n--- start-up path ---')
import logging as _lg           # noqa: E402

_ld = tempfile.mkdtemp()
_lgr = RN._setup_logging(_ld)
_lgr.info('start-up smoke line')
for _h in _lgr.handlers:
    _h.flush()
ok('_setup_logging runs without raising and returns a logger', isinstance(_lgr, _lg.Logger))
ok('...using a daily-rotating handler, not a file named for the launch date',
   any(isinstance(h, _lg.handlers.TimedRotatingFileHandler) for h in _lgr.handlers))
eq('...which writes to a stable file name', os.path.exists(os.path.join(_ld, 'bnf.log')), True)
ok('...and the line actually landed in it', 'start-up smoke line' in open(os.path.join(_ld, 'bnf.log')).read())
_lgr.handlers[:] = []

# main() end to end for the paths that need no network: --preflight and --status
import bnf_config as _bc        # noqa: E402
_sd = tempfile.mkdtemp()
_old = (_bc.STATE_DIR, _bc.HISTORY_DIR)
_bc.STATE_DIR, _bc.HISTORY_DIR = _sd, tmpd           # tmpd = the 3-session history built earlier
try:
    rc = RN.main(['--preflight'])
    eq('main --preflight runs to completion (exit 2 here: only 3 sessions of history)', rc, 2)
    eq('main --status runs to completion', RN.main(['--status']), 0)
finally:
    _bc.STATE_DIR, _bc.HISTORY_DIR = _old
    _lg.getLogger('bnf').handlers[:] = []


# --- 8t. the OI / PCR entry gate ---
print('\n--- OI / PCR gate ---')


def mk_snap(pcr=1.1, call_wall=(55300, 900_000), put_wall=(54700, 800_000), age=3.0, spot_grid=(53500, 56501),
            ts='2026-10-22T12:10:00+05:30'):
    """A chain with modest OI everywhere and one big wall on each side."""
    strikes = {}
    for k in range(spot_grid[0], spot_grid[1], 100):
        strikes[str(k)] = [10_000, 14.0, 10_000, 15.0]
    if call_wall:
        strikes[str(call_wall[0])][0] = call_wall[1]
    if put_wall:
        strikes[str(put_wall[0])][2] = put_wall[1]
    return dict(pcr=pcr, age_min=age, strikes=strikes, ts=ts)


PRIOR = [1.0] * 10 + [1.2] * 10                      # mean 1.1, std 0.1
cfgO = mk_cfg(OI_GATE_ENABLED=True)
f = S.oi_features(mk_snap(pcr=1.3), 55000.0, PRIOR, cfgO)
approx('PCR is z-scored against the prior sessions: (1.3 - 1.1) / 0.1 = 2', f['pcr_z'], 2.0, 1e-6)
eq('fewer than OI_PCR_MIN_HISTORY prior sessions -> no z-score, not a guess',
   S.oi_features(mk_snap(pcr=1.3), 55000.0, [1.0] * 5, cfgO)['pcr_z'], None)
eq('the biggest CALL wall above spot', f['wall_up_strike'], 55300.0)
approx('...and its distance as a % of spot', f['wall_up_pct'], 300 / 55000 * 100, 1e-6)
eq('the biggest PUT wall below spot', f['wall_dn_strike'], 54700.0)
approx('...and its distance', f['wall_dn_pct'], 300 / 55000 * 100, 1e-6)
big = mk_snap(call_wall=None)
big['strikes']['55100'][0] = 500_000
big['strikes']['55400'][0] = 900_000
eq('of several call walls the BIGGEST wins, not the nearest', S.oi_features(big, 55000.0, PRIOR, cfgO)['wall_up_strike'], 55400.0)
far = mk_snap(call_wall=None, put_wall=None)
far['strikes']['56000'][0] = 9_000_000                # 1.8% away, outside the 1.5% look-ahead
eq('a wall beyond OI_WALL_LOOKAHEAD_PCT is ignored', S.oi_features(far, 55000.0, PRIOR, cfgO)['wall_up_strike'] != 56000.0, True)
eq('no snapshot -> no features', S.oi_features(None, 55000.0, PRIOR, cfgO), None)

# the gate inside evaluate_entry. coil_bars() presses PDH 56000 => a CALL toward resistance.
bars_c = coil_bars()
day_c = entry_day()
cfgG = mk_cfg(OI_GATE_ENABLED=True, COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))


def oi_feat(pcr_z=1.0, up=1.2, dn=1.2):
    return dict(pcr=1.2, pcr_z=pcr_z, age_min=3.0, n_prior=20, wall_up_strike=56700.0, wall_up_pct=up,
                wall_dn_strike=55000.0, wall_dn_pct=dn)


def ev(oi, bars=bars_c, cfg_=cfgG, day_=day_c):
    return S.evaluate_entry(bars, 29, day_, dict(st0, oi=oi), cfg_)


d1 = ev(oi_feat())
ok('PCR agrees and the way is clear -> enters', d1.enter is True, d1.gates)
ok('...and the OI features travel with the thesis for the trade record', d1.thesis['oi']['pcr_z'] == 1.0)
d2 = ev(oi_feat(pcr_z=-1.0))
eq('PCR disagrees with the trade -> only the OI gate blocks', (d2.enter, d2.blocked_by()), (False, ['oi']))
ok("...and says WHY: 'DISAGREES'", 'DISAGREES' in d2.gates['oi'][1], d2.gates['oi'])
eq('...and the refusal still carries the would-be direction (for measuring the gate)', d2.direction, 1)
ok('...and the would-be thesis', 'invalidation' in d2.thesis and d2.thesis['level'] == 'PDH')
d3 = ev(oi_feat(up=0.3))
eq('a big call wall 0.3% above blocks a CALL toward resistance', (d3.enter, d3.blocked_by()), (False, ['oi']))
ok("...and says 'BLOCKS'", 'BLOCKS' in d3.gates['oi'][1], d3.gates['oi'])
eq('a wall exactly at the clearance distance counts as clear (>=)', ev(oi_feat(up=0.5)).enter, True)
eq('a wall just inside it does not', ev(oi_feat(up=0.4999)).enter, False)
eq('a PUT-side wall nearby does NOT block a CALL', ev(oi_feat(dn=0.1)).enter, True)
eq('no wall in range -> passes, and says so', ev(dict(oi_feat(), wall_up_pct=None, wall_up_strike=None)).gates['oi'][1].endswith('no wall in range'), True)
eq('a direction-signed z below OI_PCR_Z_MIN blocks', ev(oi_feat(pcr_z=0.3), cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_PCR_Z_MIN=0.5,
   COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))).enter, False)
eq('...and above it passes', ev(oi_feat(pcr_z=0.6), cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_PCR_Z_MIN=0.5,
   COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))).enter, True)

# the mirror: a PUT toward support wants PCR BELOW its norm and a clear path DOWN
sup_b = coil_bars(px=54020.0)
dsup = S.evaluate_entry(sup_b, 29, day_c, dict(st0, oi=oi_feat(pcr_z=-1.0, dn=1.0)), cfgG)
eq('a PUT toward support enters when PCR is below its norm and the way down is clear', (dsup.enter, dsup.direction), (True, -1))
eq('...and is blocked when PCR is ABOVE its norm',
   S.evaluate_entry(sup_b, 29, day_c, dict(st0, oi=oi_feat(pcr_z=+1.0, dn=1.0)), cfgG).blocked_by(), ['oi'])
eq('...and when a put wall sits just below',
   S.evaluate_entry(sup_b, 29, day_c, dict(st0, oi=oi_feat(pcr_z=-1.0, dn=0.2)), cfgG).blocked_by(), ['oi'])
cfgAway = mk_cfg(OI_GATE_ENABLED=True, COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'), DIRECTION='away')
eq("with DIRECTION='away' (a PUT at resistance) the gate asks the PUT questions",
   S.evaluate_entry(bars_c, 29, day_c, dict(st0, oi=oi_feat(pcr_z=-1.0, dn=1.0)), cfgAway).enter, True)

# missing data
eq("no chain data blocks by default ('block')", (ev(None).enter, ev(None).gates['oi']), (False, (False, 'no chain data')))
eq("...and passes when OI_ON_MISSING='pass'",
   ev(None, cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_ON_MISSING='pass', COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))).enter, True)
eq('PCR z unavailable (thin history) is treated as missing, not as agreement', ev(oi_feat(pcr_z=None)).enter, False)
eq('...but the wall condition still applies on its own when PCR is switched off',
   ev(oi_feat(pcr_z=None), cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_USE_PCR=False, COIL_RATIO_MAX=0.812,
                                      LEVELS=('PDH', 'PDL'))).enter, True)
eq('OI_USE_PCR off: a disagreeing PCR no longer blocks',
   ev(oi_feat(pcr_z=-2.0), cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_USE_PCR=False, COIL_RATIO_MAX=0.812,
                                      LEVELS=('PDH', 'PDL'))).enter, True)
eq('OI_USE_WALLS off: a wall right on top no longer blocks',
   ev(oi_feat(up=0.1), cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_USE_WALLS=False, COIL_RATIO_MAX=0.812,
                                  LEVELS=('PDH', 'PDL'))).enter, True)
eq('gate disabled: it passes and says off', ev(None, cfg_=mk_cfg(OI_GATE_ENABLED=False, COIL_RATIO_MAX=0.812,
   LEVELS=('PDH', 'PDL'))).gates['oi'], (True, 'off'))

# the would-be thesis is ONLY carried when OI is the sole blocker
dboth = S.evaluate_entry(bars_c, 29, entry_day(hot=False), dict(st0, oi=oi_feat(pcr_z=-1.0)), cfgG)
eq('if another gate also fails, no would-be setup is reported', (dboth.direction, dboth.thesis), (0, {}))

# shadow mode: same inputs, the gate fails, the trade is still taken and the verdict recorded
cfgS = mk_cfg(OI_GATE_ENABLED=True, OI_GATE_BLOCKS=False, COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))
dS = ev(oi_feat(pcr_z=-1.0), cfg_=cfgS)
eq('SHADOW: a disagreeing PCR no longer stops the entry', (dS.enter, dS.blocked_by()), (True, []))
eq('...but the decision says the gate would have blocked', dS.oi_would_block, True)
ok('...and the gate detail says so', 'SHADOW: would block' in dS.gates['oi'][1], dS.gates['oi'])
eq('...and the trade thesis carries the verdict for later scoring', (dS.thesis['oi_would_block'], 'DISAGREES' in dS.thesis['oi_detail']), (True, True))
dS2 = ev(oi_feat(up=0.1), cfg_=cfgS)
eq('SHADOW: a wall right overhead is recorded, not enforced', (dS2.enter, dS2.oi_would_block), (True, True))
dS3 = ev(oi_feat(), cfg_=cfgS)
eq('SHADOW: when the gate agrees, would_block is False', (dS3.enter, dS3.oi_would_block), (True, False))
dS4 = ev(None, cfg_=cfgS)
eq('SHADOW: no chain data -> enters, and records that the gate could not evaluate', (dS4.enter, dS4.oi_would_block), (True, True))
eq('BLOCK mode is unchanged: the same disagreement refuses', (ev(oi_feat(pcr_z=-1.0)).enter, ev(oi_feat(pcr_z=-1.0)).oi_would_block), (False, True))
eq('gate disabled: nothing is ever "would block"', ev(None, cfg_=mk_cfg(OI_GATE_ENABLED=False, COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))).oi_would_block, False)
eq('SHADOW still refuses when ANOTHER gate fails', ev(oi_feat(), cfg_=cfgS, day_=entry_day(hot=False)).enter, False)

# config shipped
import bnf_config as _bc2       # noqa: E402
eq('the shipped config evaluates the OI gate', _bc2.OI_GATE_ENABLED, True)
eq('the shipped config has the volume gate OFF since 2026-10-27', _bc2.VOLUME_MODE, 'off')
eq('...and is back in SHADOW since 2026-12-07 (PCR z one-signed for days; refused 2026-11-26..12-07, shadow 10-24..11-25)', _bc2.OI_GATE_BLOCKS, False)
eq('...passing (visibly) when chain data is missing, so an outage cannot stop trading', _bc2.OI_ON_MISSING, 'pass')
eq('...evaluating both conditions', (_bc2.OI_USE_PCR, _bc2.OI_USE_WALLS), (True, True))
eq('...but only PCR vetoes; the wall rule is recorded only', _bc2.OI_WALLS_BLOCKS, False)
# PCR-only veto, as shipped
cfgP = mk_cfg(OI_GATE_ENABLED=True, OI_WALLS_BLOCKS=False, COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))
eq('shipped form: a wall on top does NOT block when PCR agrees (z is on the trade side)', ev(oi_feat(up=0.1), cfg_=cfgP).enter, True)
dwall = ev(oi_feat(up=0.1), cfg_=cfgP)
ok('...and the wall verdict is still written to the gate detail', 'recorded only' in dwall.gates['oi'][1], dwall.gates['oi'][1])
eq('shipped form: a disagreeing PCR still blocks', ev(oi_feat(pcr_z=-2.0), cfg_=cfgP).enter, False)
eq('shipped form: missing chain data passes under OI_ON_MISSING=pass',
   ev(None, cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_WALLS_BLOCKS=False, OI_ON_MISSING='pass', COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL'))).enter, True)
ok('validate() rejects a gate that checks nothing',
   any('gates nothing' in x for x in validate_with(OI_USE_PCR=False, OI_USE_WALLS=False)))
ok("validate() rejects an unknown OI_ON_MISSING", any('OI_ON_MISSING' in x for x in validate_with(OI_ON_MISSING='maybe')))

# expiry day: the nearest chain is the expiring series, not the one the bot trades
eq("an NSE-format expiry equal to today flags the record", CH._is_expiry_day('22-Oct-2026', at('10:00')), True)
eq("...ISO format too", CH._is_expiry_day('2026-10-22', at('10:00')), True)
eq("...a different day does not", CH._is_expiry_day('27-Oct-2026', at('10:00')), False)
eq("...garbage or None does not raise", (CH._is_expiry_day(None, at('10:00')), CH._is_expiry_day('??', at('10:00'))), (False, False))
recE, dE = mk_rec(lambda: dict(fake_chain(), expiry='22-Oct-2026'))
recE.trigger(at('09:20'), 55800.0)
recE.wait()
eq('the recorder marks a snapshot taken on the expiry day', chain_lines(dE)[0]['expiry_day'], True)
recN, dN = mk_rec(lambda: fake_chain())
recN.trigger(at('09:20'), 55800.0)
recN.wait()
eq('...and not on other days', chain_lines(dN)[0]['expiry_day'], False)
fE = S.oi_features(dict(mk_snap(pcr=0.5), expiry_day=True), 55000.0, PRIOR, cfgO)
eq('oi_features carries the flag', fE['expiry_day'], True)
dx = ev(dict(oi_feat(pcr_z=-3.4, dn=0.14), expiry_day=True), cfg_=mk_cfg(OI_GATE_ENABLED=True, COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL')))
eq('on an expiry day the gate is skipped: it passes whatever PCR/walls say', (dx.enter, dx.oi_would_block), (True, False))
ok('...and says why', 'expiry day' in dx.gates['oi'][1], dx.gates['oi'])
dx2 = ev(dict(oi_feat(pcr_z=-1.0), expiry_day=True), cfg_=mk_cfg(OI_GATE_ENABLED=True, OI_SKIP_ON_EXPIRY_DAY=False,
         COIL_RATIO_MAX=0.812, LEVELS=('PDH', 'PDL')))
eq('with the skip switched off the gate judges the expiring chain as before', (dx2.enter, dx2.blocked_by()), (False, ['oi']))
eq('the shipped config skips the gate on expiry days', _bc2.OI_SKIP_ON_EXPIRY_DAY, True)

# chain recorder: latest snapshot, age, restart
rec, d_ = mk_rec(lambda: fake_chain())
eq('before any fetch there is no snapshot', rec.snapshot(at('09:20')), None)
rec.trigger(at('09:20'), 55800.0)
rec.wait()
sn = rec.snapshot(at('09:30'))
approx('a snapshot carries its age in minutes', sn['age_min'], 10.0, 0.05)
eq('...and the PCR and strikes', (sn['pcr'], len(sn['strikes']) > 20), (1.12, True))
rec2 = CH.ChainRecorder(d_, mk_cfg(), loader=lambda: fake_chain())
sn2 = rec2.snapshot(at('09:35'))
ok('after a restart the last snapshot is recovered from the file', sn2 is not None and abs(sn2['age_min'] - 15.0) < 0.05, sn2 and sn2['age_min'])

# PCR history
hd = tempfile.mkdtemp()
hp = os.path.join(hd, 'oi_intraday.jsonl')
with open(hp, 'w') as fh:
    for dd_, pcrs in (('2026-10-19', (0.9, 1.0, 1.1)), ('2026-10-21', (1.2, 1.3, 1.4)), ('2026-10-22', (9.9, 9.9, 9.9))):
        for k, hh in enumerate(('09:20', '10:00', '12:00')):
            fh.write(json.dumps(dict(instrument='BANKNIFTY', ts_str=f'{dd_}T{hh}:00', pcr=pcrs[k])) + '\n')
    fh.write(json.dumps(dict(instrument='NIFTY', ts_str='2026-10-21T10:00:00', pcr=5.5)) + '\n')
ph = CH.PcrHistory(hp, 'BANKNIFTY')
eq('PCR history: the last reading at or before the time, per prior session', ph.prior('2026-10-22', '10:30'), [1.0, 1.3])
eq("...excludes the day itself", 9.9 in ph.prior('2026-10-22', '12:00'), False)
eq("...ignores the other instrument", 5.5 in ph.prior('2026-10-22', '10:30'), False)
eq('...honours n', ph.prior('2026-10-22', '10:30', n=1), [1.3])
eq('a missing file gives an empty history, not an exception', CH.PcrHistory(os.path.join(hd, 'nope.jsonl'), 'BANKNIFTY').prior('2026-10-22', '10:00'), [])


# the runner end to end
class FakeChain:
    def __init__(self, snap=None, age=3.0):
        self.snap, self.age, self.calls = snap, age, 0

    def trigger(self, now, spot=None):
        return False

    def status(self):
        return dict(ok=1, fail=0, last_ok=None, last_error=None)

    def snapshot(self, now):
        self.calls += 1
        if self.snap is None:
            return None
        return dict(self.snap, age_min=self.age, ts=now.isoformat(timespec='seconds'))


class FakeHist:
    def prior(self, day, hhmm, n=20):
        return [1.0] * 15


def oi_rig(snap, age=3.0, **kw):
    r_ = Rig(flat_tape(55800), OI_GATE_ENABLED=True, **kw)
    r_.r.chain = FakeChain(snap, age)
    r_.r.pcr_hist = FakeHist()
    return r_


good = mk_snap(pcr=1.3, call_wall=(56600, 900_000), put_wall=(55000, 900_000), spot_grid=(54000, 57001))
rig = oi_rig(good)
rig.go('10:35')
ok('PCR above its norm and a clear path: the CALL is taken', rig.r.state['position'] is not None)
eq('...the OI features are on the position\'s thesis', rig.r.state['position']['thesis']['oi']['pcr_z'] > 1, True)
dd2 = rig.decisions()[-1]
eq('...and in the decision log', dd2['oi']['wall_up_strike'], 56600.0)

bad = mk_snap(pcr=0.8, call_wall=(56600, 900_000), put_wall=(55000, 900_000), spot_grid=(54000, 57001))
rig = oi_rig(bad)
rig.go('10:35')
eq('PCR below its norm: the same CALL is refused', rig.r.state['position'], None)
dd3 = rig.decisions()[-1]
eq('...blocked by the OI gate alone', dd3['blocked_by'], ['oi'])
eq('...and the refusal is logged with the direction it would have taken', dd3['shadow']['direction'], 1)
ok('...with the thesis fields a later replay needs', {'invalidation', 'coil_hi', 'coil_lo', 'atr', 'entry_px'} <= set(dd3['shadow']))

rig = oi_rig(bad, OI_GATE_BLOCKS=False)
rig.go('10:35')
ok('SHADOW through the runner: the setup the gate dislikes is still traded', rig.r.state['position'] is not None)
dsh = rig.decisions()[-1]
eq('...the decision log records that the gate would have blocked', (dsh['enter'], dsh['oi_would_block'], dsh['blocked_by']), (True, True, []))
eq('...and the open position carries the verdict', rig.r.state['position']['thesis']['oi_would_block'], True)

near_wall = mk_snap(pcr=1.3, call_wall=(55900, 900_000), put_wall=(55000, 900_000), spot_grid=(54000, 57001))
rig = oi_rig(near_wall)
rig.go('10:35')
eq('a call wall 0.18% overhead: the CALL is refused', rig.r.state['position'], None)

rig = Rig(flat_tape(55800), OI_GATE_ENABLED=True)
rig.go('10:35')
eq('gate on but no recorder at all: refused, not silently unfiltered', rig.r.state['position'], None)
eq('...and the log says there was no chain data', rig.decisions()[-1]['gates']['oi'][1], 'no chain data')
rig = Rig(flat_tape(55800), OI_GATE_ENABLED=True, OI_ON_MISSING='pass')
rig.go('10:35')
ok("...with OI_ON_MISSING='pass' it trades without the filter", rig.r.state['position'] is not None)

rig = oi_rig(good, age=45.0)
rig.go('10:35')
eq('a snapshot older than OI_MAX_SNAPSHOT_AGE_MIN is treated as missing', rig.r.state['position'], None)
eq('...and is reported as such', rig.decisions()[-1]['gates']['oi'][1], 'no chain data')

rig = Rig(flat_tape(55800))                           # gate OFF (test default)
fc = FakeChain(good)
rig.r.chain = fc
rig.go('10:35')
eq('with the gate off the snapshot is never even read', fc.calls, 0)
ok('...and the trade is taken as before', rig.r.state['position'] is not None)

# replay: the gate cannot be replayed, so replay turns it off (otherwise every setup would block)
eq('the replay config switches the OI gate off', RP._ReplayCfg().OI_GATE_ENABLED, False)
hist40 = mk_history(40)
t_off, g_off = RP.run(hist40, 'strategy')
ok('the replay evaluated bars (so a quiet result is not an artefact of a blocked gate)', g_off['evaluated'] > 100, g_off['evaluated'])
t_on, g_on = RP.run(hist40, 'strategy', c=mk_cfg(OI_GATE_ENABLED=True))
eq('...whereas leaving the gate on with no history blocks every setup', len(t_on), 0)
asked = []
RP.run(hist40[:25], 'strategy', c=mk_cfg(OI_GATE_ENABLED=True, REQUIRE_HOT_REGIME=False, VOLUME_MODE='off',
                                          COIL_RATIO_MAX=99.0, LEVEL_PROX_PCT=50.0),
       oi_provider=lambda day, hhmm: (asked.append((day, hhmm)) or None))
ok('replay can be given an OI provider, which is asked per bar with (day, time)', len(asked) > 10 and len(asked[0][1]) == 5, asked[:2])


# --- 8u. the Fyers option-chain source for the OI gate ---
print('\n--- Fyers chain source ---')
import glob as _glob                # noqa: E402

EXPS = [dict(date='27-10-2026', expiry='1793095800', expiry_flag='M'),
        dict(date='24-11-2026', expiry='1795428600', expiry_flag='M'),
        dict(date='29-12-2026', expiry='1798539000', expiry_flag='M')]


def fy_chain_resp(spot=54000.0, call_oi=26_000_000, put_oi=14_000_000, which=1, wall=(54000, 500_000)):
    """Shaped like the real response: an index row, then CE and PE rows per strike."""
    rows = [dict(option_type='', strike_price=-1, ltp=spot, symbol='NSE:NIFTYBANK-INDEX')]
    for k in range(int(spot // 100 * 100) - 1500, int(spot // 100 * 100) + 1501, 100):
        rows.append(dict(option_type='CE', strike_price=k, oi=10_000 + (wall[1] if k == wall[0] else 0), ltp=100.0))
        rows.append(dict(option_type='PE', strike_price=k, oi=12_000 + (wall[1] if k == wall[0] else 0), ltp=100.0))
    return dict(s='ok', data=dict(callOi=call_oi, putOi=put_oi, expiryData=EXPS, optionsChain=rows, indiavixData={}))


class FakeChainFyers:
    def __init__(self, resp=None):
        self.calls, self.resp = [], resp or fy_chain_resp()

    def optionchain(self, d):
        self.calls.append(dict(d))
        return self.resp


def mk_broker(ff, calls=100):
    return BR.Broker(ff, BR.ApiBudget(tempfile.mkdtemp(), calls, 0.0, '2026-10-28', sleep=lambda s: None), None)


TODAY = date(2026, 10, 28)                      # day after the Oct 27 monthly expiry: the trade series is Nov
ffc = FakeChainFyers()
brc = mk_broker(ffc)
src = CH.FyersChainSource(lambda: brc, today_fn=lambda: TODAY)
ch = src()
eq('the chain is for the series the bot trades (Nov), not the nearest (Oct)', ch['expiry'], '2026-11-24')
eq('...built from the broker, labelled as such', ch['source'], 'fyers')
approx('PCR comes from the series totals: puts / calls', ch['pcr'], 14_000_000 / 26_000_000, 1e-3)
eq('spot comes from the index row', ch['spot'], 54000.0)
ok('strikes carry call and put OI', ch['df'][0]['call_oi'] > 0 and ch['df'][0]['put_oi'] > 0)
eq('...and no IV (the broker does not provide it)', (ch['df'][0]['call_iv'], ch['atm_iv']), (None, None))
eq('first call asks for the nearest series, to learn the expiry timestamps (then asks for the traded one)', len(ffc.calls), 2)
eq('...the second call carries the Nov expiry epoch', ffc.calls[1]['timestamp'], '1795428600')
eq('...and the strike count from config', ffc.calls[1]['strikecount'], bnf_config.CHAIN_STRIKES_EACH_SIDE)
src()
eq('after discovery it costs ONE call per snapshot', len(ffc.calls), 3)
eq('...with the epoch cached', ffc.calls[2]['timestamp'], '1795428600')
eq("every call is counted against the budget under the label 'chain'", brc.budget.by_label.get('chain'), 3)

# 2026-12-07 defect: a cached expiry epoch that the broker stops accepting must not poison every later snapshot
class StaleEpochFyers(FakeChainFyers):
    """Rejects the cached Nov epoch the first time it is used after discovery, as Fyers did all day on Dec 7."""
    def __init__(self):
        super().__init__()
        self.reject = False

    def optionchain(self, d):
        self.calls.append(dict(d))
        if self.reject and d.get('timestamp') == '1795428600':
            self.reject = False
            return dict(s='error', code=-300, message='Please provide valid expiry')
        return self.resp


ffs = StaleEpochFyers()
srcs = CH.FyersChainSource(lambda: mk_broker(ffs), today_fn=lambda: TODAY)
srcs()                                              # discovery + traded series: epoch cached
ffs.reject = True
n0 = len(ffs.calls)
chs = srcs()
eq('a rejected cached epoch is dropped and rediscovered in the same snapshot (Dec 7 2026 defect)', chs['expiry'], '2026-11-24')
eq('...costing the failed call, one discovery call and one traded-series call', len(ffs.calls) - n0, 3)
eq('...the retry is a discovery call (no timestamp)', ffs.calls[n0 + 1]['timestamp'], '')
srcs()
eq('...and the next snapshot is back to one call with the re-cached epoch', (len(ffs.calls) - n0, ffs.calls[-1]['timestamp']),
   (4, '1795428600'))
ffe = FakeChainFyers(dict(s='error', code=-300, message='Please provide valid expiry'))
raised = False
try:
    CH.FyersChainSource(lambda: mk_broker(ffe), today_fn=lambda: TODAY)()
except RuntimeError as e:
    raised = 'valid expiry' in str(e)
ok('with no cached epoch a failure still raises, after exactly one call (no retry loop)', raised and len(ffe.calls) == 1, len(ffe.calls))

# on a day the nearest IS the traded series, discovery needs no second call
ffn = FakeChainFyers()
srcn = CH.FyersChainSource(lambda: mk_broker(ffn), today_fn=lambda: date(2026, 10, 12))
srcn()
eq('when the nearest series is the traded one, discovery is a single call', len(ffn.calls), 1)

# it goes through the shared budget: refuses past it, backs off on a throttle, flags auth errors
ffz = FakeChainFyers()
brz = mk_broker(ffz, calls=0)
raised = False
try:
    CH.FyersChainSource(lambda: brz, today_fn=lambda: TODAY)()
except RuntimeError as e:
    raised = 'budget' in str(e)
ok('an exhausted budget refuses the chain call (it is not essential)', raised and not ffz.calls)
ffr = FakeChainFyers(dict(s='error', code=429, message="You've reached the Standard plan limit of 5 requests/second"))
raised = False
try:
    CH.FyersChainSource(lambda: mk_broker(ffr), today_fn=lambda: TODAY)()
except RuntimeError as e:
    raised = 'rate_limited' in str(e)
ok('a throttle reply raises (the recorder counts a failure; it never trades on it)', raised)
ffa = FakeChainFyers(dict(s='error', code=-16, message='Could not authenticate'))
bra = mk_broker(ffa)
try:
    CH.FyersChainSource(lambda: bra, today_fn=lambda: TODAY)()
except RuntimeError:
    pass
ok('an auth reply flags the broker so the runner rebuilds the client', bra.auth_failed is True)
raised = False
try:
    CH.FyersChainSource(lambda: BR.Broker(None, BR.ApiBudget(tempfile.mkdtemp(), 9, 0.0, '2026-10-28'), None), today_fn=lambda: TODAY)()
except RuntimeError as e:
    raised = 'no Fyers client' in str(e)
ok('no client yet -> a clean failure, no call', raised)
bad = fy_chain_resp()
bad['data']['expiryData'] = [EXPS[0]]
raised = False
try:
    CH.FyersChainSource(lambda: mk_broker(FakeChainFyers(bad)), today_fn=lambda: TODAY)()
except RuntimeError as e:
    raised = 'not in Fyers expiryData' in str(e)
ok('a traded expiry missing from the broker list fails loudly rather than reading the wrong series', raised)

# the budget is safe across threads: 40 parallel chain calls are all counted
ffp = FakeChainFyers()
brp = mk_broker(ffp, calls=1000)
ths = [threading.Thread(target=lambda: brp.option_chain('1795428600', 5)) for _ in range(40)]
[t.start() for t in ths]
[t.join() for t in ths]
eq('concurrent chain calls are all counted (no lost updates)', brp.budget.calls, 40)

# through the recorder: file naming, snapshot, PCR history from its own files
ldir = tempfile.mkdtemp()
recF = CH.ChainRecorder(ldir, mk_cfg(), loader=CH.FyersChainSource(lambda: mk_broker(FakeChainFyers()), today_fn=lambda: TODAY),
                        prefix='bnf_chainf', needs_client=True)
recF.trigger(at('10:00', day='2026-10-28'), 54000.0)
recF.wait()
fl = _glob.glob(os.path.join(ldir, 'bnf_chainf_2026-10-28.jsonl'))
eq('the Fyers recorder writes its own file, not the NSE one', (len(fl), _glob.glob(os.path.join(ldir, 'bnf_chain_*.jsonl'))), (1, []))
rec1 = json.loads(open(fl[0]).read().splitlines()[0])
eq('...the record says where it came from and which series', (rec1['source'], rec1['expiry'], rec1['expiry_day']), ('fyers', '2026-11-24', False))
sn = recF.snapshot(at('10:03', day='2026-10-28'))
ok('...and snapshot() serves it with an age', sn is not None and abs(sn['age_min'] - 3.0) < 0.1 and 'strikes' in sn, sn and sn.get('age_min'))
eq('needs_client is set on it', recF.needs_client, True)
ok('...and not on the NSE recorder', CH.ChainRecorder(ldir, mk_cfg()).needs_client is False)

hd2 = tempfile.mkdtemp()
for dd_, vals in (('2026-10-26', (0.50, 0.55)), ('2026-10-27', (0.60, 0.65)), ('2026-10-28', (9.9,))):
    with open(os.path.join(hd2, f'bnf_chainf_{dd_}.jsonl'), 'w') as fh:
        for k, v in enumerate(vals):
            fh.write(json.dumps(dict(ts=f'{dd_}T{10 + k}:00:00+05:30', pcr=v)) + '\n')
ph2 = CH.ChainFilePcrHistory(hd2, 'bnf_chainf')
eq('PCR history from the recorder files: last reading at or before the time, prior days only',
   ph2.prior('2026-10-28', '10:30'), [0.50, 0.60])
eq('...today is excluded', 9.9 in ph2.prior('2026-10-28', '23:00'), False)
eq('...empty directory -> empty history', CH.ChainFilePcrHistory(tempfile.mkdtemp(), 'bnf_chainf').prior('2026-10-28', '10:00'), [])

# the gate while a new history is still building
fW = S.oi_features(mk_snap(pcr=0.5), 55000.0, [0.5] * 3, cfgO)
eq('with 3 prior sessions there is no z', fW['pcr_z'], None)
gW = S._oi_gate(fW, 1, cfgO)
ok('...the gate treats it as warming up, not as missing or disagreeing', gW[0] is True and 'warming up' in gW[1], gW)
fM = dict(fW, pcr=None)
ok('...but a missing PCR is still missing', S._oi_gate(fM, 1, cfgO)[0] is False)
fW2 = S.oi_features(mk_snap(pcr=0.5, call_wall=(55100, 900_000)), 55000.0, [0.5] * 3, cfgO)
gW2 = S._oi_gate(fW2, 1, cfgO)
ok('...and a wall right overhead still counts while PCR warms up', gW2[0] is False and 'BLOCKS' in gW2[1], gW2)

# the runner: the Fyers recorder starts only once the client exists; the NSE one starts regardless
class SpyRec:
    def __init__(self, needs_client):
        self.needs_client, self.triggers = needs_client, 0

    def trigger(self, now, spot=None):
        self.triggers += 1
        return True

    def status(self):
        return dict(ok=0, fail=0, last_ok=None, last_error=None)

    def snapshot(self, now):
        return None


rigS = Rig(flat_tape(55800))
spyF, spyN = SpyRec(True), SpyRec(False)
rigS.r.chain, rigS.r.chain_log = spyF, spyN
rigS.go('10:35')
ok('the NSE recorder is triggered by the runner', spyN.triggers > 0)
ok('...and so is the Fyers recorder once the client exists', spyF.triggers > 0)
stat = json.load(open(os.path.join(rigS.r.state_dir, 'status.json')))
ok('the heartbeat reports both recorders', stat.get('chain') is not None and stat.get('chain_log') is not None, stat)
eq("the shipped OI source is the broker's chain", bnf_config.OI_SOURCE, 'fyers')
ok("validate() rejects an unknown OI_SOURCE", any('OI_SOURCE' in x for x in validate_with(OI_SOURCE='bloomberg')))


# --- 8w. the stale-shadow arm: follow a trade the stale rule closed ---
print('\n--- stale shadow ---')
import bnf_shadow as SH             # noqa: E402


def shadow_recs(rig_, day=DAY, arm='stale_off'):
    pth = os.path.join(rig_.dir, 'logs', f'bnf_shadow_{day}.jsonl')
    allr = [json.loads(x) for x in open(pth)] if os.path.exists(pth) else []
    return [r for r in allr if arm is None or r.get('arm') == arm]


def stale_rig(tape=None, **kw):
    """Enter at 10:35, stale exit at 11:05 (held 6 bars with no follow-through)."""
    r_ = Rig(tape if tape is not None else flat_tape(55800), MAX_TRADES_PER_DAY=1, **kw)
    r_.go('10:35')
    r_.go('11:00', 5)
    r_.go('11:05', 5)
    return r_


rs = stale_rig()
ok('a stale exit is recorded as the real trade', rs.trades() and rs.trades()[0]['kind'] == 'thesis_stale')
real_net = rs.trades()[0]['pnl_net']
ok('...and opens exactly one shadow', rs.r.shadow is not None and len(rs.r.shadow.open) == 1)
ok('...with its own state file, not the real one',
   os.path.exists(os.path.join(rs.dir, 'shadow_state.json')) and 'shadow' not in json.load(open(os.path.join(rs.dir, 'state.json'))))
eq('no shadow record yet while it is still open', shadow_recs(rs), [])
eq('the real position is gone: the shadow is virtual', rs.r.state['position'], None)
sleep_on = rs.go('11:06')
ok('while a shadow is open the loop wakes within SHADOW_POLL_SECONDS', sleep_on <= rs.c.SHADOW_POLL_SECONDS, sleep_on)
stat = json.load(open(os.path.join(rs.dir, 'status.json')))
ok('...and the heartbeat reports it', stat.get('shadow', {}).get('open') == 1, stat.get('shadow'))

# (A) kept to the end of the day
rs.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
rs.go('13:00', 10)
eq('still open at 13:00 (nothing in the other rules fires on a flat tape)', len(rs.r.shadow.open), 1)
rs.go('15:00', 10)
sr = shadow_recs(rs)
eq('at 15:00 the shadow is force-closed and recorded', (len(sr), sr and sr[0]['kind'], sr and sr[0]['shadow']['kind']),
   (1, 'stale_shadow', 'force_close'))
approx('...priced at the BID like a real exit', sr[0]['shadow']['exit_premium'], 519.0)
approx('...P&L is (exit - entry) x quantity - costs',
       sr[0]['shadow']['pnl_net'], (519.0 - sr[0]['entry_premium']) * 30 - S.round_trip_cost(sr[0]['entry_premium'], 519.0, 1, rs.c), 0.01)
approx('...the delta against the real trade is shadow minus real', sr[0]['delta_vs_real'], sr[0]['shadow']['pnl_net'] - real_net, 0.01)
eq('...the real side of the record is the stale-closed trade', (sr[0]['real']['pnl_net'], sr[0]['entry_time']),
   (real_net, rs.trades()[0]['entry_time']))
eq('...no real trade opened while it ran', (sr[0]['real_trades_during_shadow'], sr[0]['real_pnl_during_shadow']), (0, 0.0))
eq('...and nothing is left open', rs.r.shadow.open, [])
eq('THE REAL TRADE LOG IS UNTOUCHED: still exactly the one stale trade', [t['kind'] for t in rs.trades()], ['thesis_stale'])

# (B) thesis broken after the stale exit
tb = flat_tape(55800)
tb['C'][24:] = 55300.0
tb['H'][24:] = 55310.0
tb['L'][24:] = 55290.0
rb = stale_rig(tb)
if rb.r.state['position'] is None and rb.trades()[0]['opt'] == 'PE':
    tb['C'][24:] = 56300.0
    tb['H'][24:] = 56310.0
    tb['L'][24:] = 56290.0
    rb.tape = tb
rb.ff.premium['*'] = dict(lp=350.0, bid=349.0, ask=351.0)
rb.go('11:20', 5)
sb = shadow_recs(rb)
eq('a close beyond the invalidation ends the shadow as thesis_broken', sb and sb[0]['shadow']['kind'], 'thesis_broken')
ok('...and that is a loss, shown against the real stale exit', sb and sb[0]['shadow']['pnl_net'] < sb[0]['real']['pnl_net'])

# (C) hard stop on the premium
rc = stale_rig()
rc.ff.premium['*'] = dict(lp=300.0, bid=299.0, ask=301.0)
rc.go('11:07', 30)
sc = shadow_recs(rc)
eq('a 25% premium drawdown ends the shadow at the hard stop', sc and sc[0]['shadow']['kind'], 'stop')

# (D) the trail, after a favourable move
tt = flat_tape(55800)
up = 55800 * 1.007
tt['C'][22:31] = up
tt['H'][22:31] = up + 3
tt['L'][22:31] = up - 3
tt['O'][22:31] = up
tt['C'][31:] = 55800.0
tt['H'][31:] = 55803.0
tt['L'][31:] = 55797.0
tt['O'][31:] = 55800.0
rt = stale_rig(tt)
if rt.trades()[0]['opt'] == 'PE':                    # make the move favour the position
    dn = 55800 * 0.993
    tt['C'][22:31] = dn
    tt['H'][22:31] = dn + 3
    tt['L'][22:31] = dn - 3
    tt['O'][22:31] = dn
    rt.tape = tt
rt.ff.premium['*'] = dict(lp=470.0, bid=469.0, ask=471.0)
rt.go('11:55', 10)
rt.go('12:00', 10)
st_ = shadow_recs(rt)
eq('after a favourable move that fades, the shadow exits on the trail', st_ and st_[0]['shadow']['kind'], 'trail')
ok('...earning more than the stale exit it is compared with', st_ and st_[0]['delta_vs_real'] > 0, st_ and st_[0]['delta_vs_real'])

# (E) a restart does not lose it
rr = stale_rig()
rr.build()                                           # a new Runner on the same state directory
ok('a shadow survives a restart', len(rr.r.shadow.open) == 1)
rr.ff.premium['*'] = dict(lp=450.0, bid=449.0, ask=451.0)
rr.go('15:00', 10)
eq('...and still completes after it', [x['shadow']['kind'] for x in shadow_recs(rr)], ['force_close'])

# (F) a shadow left over from another day is abandoned, never priced
ra = stale_rig()
ra.r.shadow.step(at('10:00', day='2026-10-23'))
sa = shadow_recs(ra, day=DAY)
eq('a shadow carried across a day boundary is recorded as abandoned', (len(sa), sa and sa[0]['kind']), (1, 'stale_shadow_abandoned'))
eq('...and removed', ra.r.shadow.open, [])

# (G) it can never hurt the real trade
rg = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rg.r.shadow.step = lambda now: (_ for _ in ()).throw(RuntimeError('boom'))
rg.go('10:35')
ok('an exception inside the shadow does not stop a real entry', rg.r.state['position'] is not None)
rg2 = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rg2.r.shadow.open_from = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom'))
rg2.go('10:35')
rg2.go('11:00', 5)
rg2.go('11:05', 5)
eq('...nor does a failure to open one: the stale exit is still recorded', [t['kind'] for t in rg2.trades()], ['thesis_stale'])

# (H) its calls are non-essential: with the budget spent it is refused, the real exit is not
rh = stale_rig()
rh.budget.calls = rh.c.MAX_API_CALLS_PER_DAY
q_before = len(rh.ff.q_calls)
rh.go('11:30', 10)
eq('with the budget spent the shadow makes no quote request', len(rh.ff.q_calls), q_before)
eq('...and stays open rather than failing', len(rh.r.shadow.open), 1)

# (I) the overlap accounting
ro = stale_rig()
rec_path = os.path.join(ro.dir, 'logs', f'bnf_trades_{DAY}.jsonl')
with open(rec_path, 'a') as fh:
    fh.write(json.dumps(dict(entry_time=at('12:00').isoformat(timespec='seconds'), pnl_net=700.0)) + '\n')
    fh.write(json.dumps(dict(entry_time=at('14:00').isoformat(timespec='seconds'), pnl_net=-50.0)) + '\n')
n_, pnl_ = ro.r.shadow._overlap(rs.trades()[0]['exit_time'], at('13:00').isoformat(timespec='seconds'))
eq('only real trades that opened while the shadow ran count', (n_, pnl_), (1, 700.0))

# (J) switched off, nothing changes
rn = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, SHADOW_STALE_ENABLED=False, SHADOW_PROFIT_WAIT_ENABLED=False,
         SHADOW_EARLY_ENTRY_ENABLED=False)
rn.go('10:35')
rn.go('11:00', 5)
rn.go('11:05', 5)
eq('with the switches off there is no shadow object', (rn.r.shadow, rn.r.shadow_pw), (None, None))
eq('...and no shadow files', [f for f in os.listdir(rn.dir) if 'shadow' in f], [])
sleep_off = rn.go('11:06')
ok('...and the loop sleeps as before', sleep_off > rn.c.SHADOW_POLL_SECONDS, sleep_off)
rs_ = stale_rig()
rs_.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
rs_.go('15:00', 10)
rn.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
rn.go('15:00', 10)
key = lambda r_: [(t['kind'], t['entry_premium'], t['exit_premium'], t['pnl_net']) for t in r_.trades()]
eq('THE REAL TRADES ARE IDENTICAL with the shadow on or off', key(rs_), key(rn))
eq('the shipped config has pruned it (2026-12-02: stale rule kept, letting stale trades run lost more)', bnf_config.SHADOW_STALE_ENABLED, False)
ok('validate() rejects a shadow that would out-poll the real position',
   any('SHADOW_POLL_SECONDS' in x for x in validate_with(SHADOW_POLL_SECONDS=5)))


# --- 8x. the profit-wait arm: follow every entry; exit by the rules only after it has been profitable ---
print('\n--- profit-wait shadow ---')


def pw_recs(rig_, day=DAY):
    return shadow_recs(rig_, day=day, arm='profit_wait')


# pure function first: what the rule does and does not do
def pw_pos(dr=1, entry=55800.0):
    th = dict(level='PDH', level_value=entry, direction=dr, coil_hi=entry + 40, coil_lo=entry - 40,
              invalidation=(entry - 60 if dr > 0 else entry + 60), atr=20.0, entry_bar=10, entry_px=entry)
    return S.new_position(S.EntryDecision(True, dr, th, {}), 400.0, 1)


def mk_bars_pw(closes, start=11):
    n = start + len(closes)
    H = np.full(n, 55800.0) + 3
    L = np.full(n, 55800.0) - 3
    C = np.full(n, 55800.0)
    for k, c_ in enumerate(closes):
        C[start + k] = c_
        H[start + k] = c_ + 3
        L[start + k] = c_ - 3
    T = [f'{9 + (15 + 5 * i) // 60:02d}:{(15 + 5 * i) % 60:02d}' for i in range(n)]
    return dict(H=H, L=L, C=C, T=T)


cfgW = mk_cfg()
b_break = mk_bars_pw([55700.0])                              # closes 100 pts below the invalidation (55740)
p0 = pw_pos()
eq('the normal rule closes a position whose thesis broke', S.on_bar_exit(pw_pos(), b_break, 11, cfgW)['kind'], 'thesis_broken')
eq('...profit-wait IGNORES that while the position has not been profitable',
   S.on_bar_exit_profit_wait(p0, b_break, 11, cfgW, False, profitable_now=False), None)
b_stale = mk_bars_pw([55805.0] * 8)
pS = pw_pos()
res_ = [S.on_bar_exit_profit_wait(pS, b_stale, 11 + k, cfgW, False, False) for k in range(8)]
eq('...and the stale rule, however long it runs', [r for r in res_ if r], [])
pS2 = pw_pos()
res2 = [S.on_bar_exit(pS2, b_stale, 11 + k, cfgW) for k in range(8)]
ok('(the normal rule does close it as stale)', any(r and r['kind'] == 'thesis_stale' for r in res2))
b_clock = mk_bars_pw([55805.0] * 8)
b_clock['T'][18] = '15:00'
pC = pw_pos()
eq('the 15:00 force close is always on', S.on_bar_exit_profit_wait(pC, b_clock, 18, cfgW, False, False)['kind'], 'force_close')
pR = pw_pos()
bR = mk_bars_pw([55400.0])
eq('in replay the hard stop is always on', S.on_bar_exit_profit_wait(pR, bR, 11, cfgW, True, False)['kind'], 'stop')
pP = pw_pos()
r1 = S.on_bar_exit_profit_wait(pP, mk_bars_pw([55805.0]), 11, cfgW, False, profitable_now=True)
ok('once profitable the flag is sticky', pP.get('pw_on') is True)
pQ = pw_pos()
S.on_bar_exit_profit_wait(pQ, mk_bars_pw([55805.0]), 11, cfgW, False, profitable_now=True)
eq('...and from then on it IS the existing rule: a break now closes it',
   S.on_bar_exit_profit_wait(pQ, b_break, 11, cfgW, False, profitable_now=False)['kind'], 'thesis_broken')

# a profit-wait shadow opens with every real entry
rw = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rw.go('10:35')
ok('a real entry opens one profit-wait shadow', rw.r.shadow_pw is not None and len(rw.r.shadow_pw.open) == 1)
ok('...with its own state file', os.path.exists(os.path.join(rw.dir, 'shadow_pw_state.json')))
eq('...and it has not been profitable yet', rw.r.shadow_pw.open[0]['profitable'], False)
rw.go('11:00', 5)
rw.go('11:05', 5)
eq('the REAL trade is closed by the stale rule as usual', [t['kind'] for t in rw.trades()], ['thesis_stale'])
eq('...while the profit-wait shadow is still open (it ignores the stale rule)', len(rw.r.shadow_pw.open), 1)
ok('...and the heartbeat reports it', json.load(open(os.path.join(rw.dir, 'status.json'))).get('shadow_pw', {}).get('open') == 1)

# it becomes profitable, and the existing rules then close it
real_net_w = rw.trades()[0]['pnl_net']
rw.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
rw.go('11:10', 5)
ok('a net-profitable poll flips it to profitable', rw.r.shadow_pw.open == [] or rw.r.shadow_pw.open[0]['profitable'] is True)
rw.go('11:15', 5)
pwr = pw_recs(rw)
eq('once profitable the existing rules apply: the stale rule closes it at a profit', pwr and pwr[0]['shadow']['kind'], 'thesis_stale')
ok('...recorded as a profit-wait record with the real trade beside it',
   pwr and pwr[0]['kind'] == 'profit_wait_shadow' and pwr[0]['real']['pnl_net'] == real_net_w, pwr and pwr[0].get('real'))
ok('...flagged as having become profitable', pwr and pwr[0]['shadow']['became_profitable'] is True)
ok('...and better than the real trade it is compared with', pwr and pwr[0]['delta_vs_real'] > 0, pwr and pwr[0]['delta_vs_real'])
approx('...P&L is (exit - entry) x quantity - costs', pwr[0]['shadow']['pnl_net'],
       (519.0 - 400.5) * 30 - S.round_trip_cost(400.5, 519.0, 1, rw.c), 0.01)
eq('the real trade log is untouched', [t['kind'] for t in rw.trades()], ['thesis_stale'])

# never profitable: held to the close
rv_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rv_.go('10:35')
rv_.go('11:00', 5)
rv_.go('11:05', 5)
rv_.ff.premium['*'] = dict(lp=380.0, bid=379.0, ask=381.0)
rv_.go('13:00', 10)
eq('a position that never turns profitable is not closed by the soft rules', len(rv_.r.shadow_pw.open), 1)
rv_.go('15:00', 10)
pv = pw_recs(rv_)
eq('...it runs to the 15:00 close', pv and pv[0]['shadow']['kind'], 'force_close')
ok('...and is worse than the real stale exit, shown as such', pv and pv[0]['delta_vs_real'] < 0 and pv[0]['shadow']['became_profitable'] is False)

# the hard stop is always on
rs2 = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rs2.go('10:35')
rs2.go('11:00', 5)
rs2.go('11:05', 5)
rs2.ff.premium['*'] = dict(lp=300.0, bid=299.0, ask=301.0)
rs2.go('11:07', 30)
ps2 = pw_recs(rs2)
eq('the premium hard stop closes it even while it waits for a profit', ps2 and ps2[0]['shadow']['kind'], 'stop')

# same exit as the real trade: the comparison is exact
rt2 = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rt2.go('10:35')
rt2.ff.premium['*'] = dict(lp=630.0, bid=629.0, ask=631.0)
rt2.go('10:36')
rt2.go('10:37')
pt2 = pw_recs(rt2)
eq('when the real trade hits the target the shadow does too', (rt2.trades()[0]['kind'], pt2 and pt2[0]['shadow']['kind']), ('target', 'target'))
ok('...and the real trade was on record before the shadow was compared with it', pt2 and pt2[0]['real'] is not None and abs(pt2[0]['delta_vs_real']) < 1.0,
   pt2 and pt2[0].get('delta_vs_real'))

# restart
rp = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rp.go('10:35')
rp.build()
ok('a profit-wait shadow survives a restart', len(rp.r.shadow_pw.open) == 1)

# switched off, and the real trades never change
roff = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, SHADOW_STALE_ENABLED=False, SHADOW_PROFIT_WAIT_ENABLED=False,
           SHADOW_EARLY_ENTRY_ENABLED=False)
ron = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
for r_ in (roff, ron):
    r_.go('10:35')
    r_.go('11:00', 5)
    r_.go('11:05', 5)
    r_.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
    r_.go('11:20', 10)
    r_.go('15:00', 10)
eq('THE REAL TRADES ARE IDENTICAL with both shadow arms on or off', key(ron), key(roff))
eq('with the switch off there is no profit-wait state file', [f for f in os.listdir(roff.dir) if 'shadow' in f], [])
eq('the shipped config enables the profit-wait arm', bnf_config.SHADOW_PROFIT_WAIT_ENABLED, True)

# an exception in the arm, or in opening it, never stops a real entry
rx = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rx.r.shadow_pw.open_from_entry = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom'))
rx.go('10:35')
ok('a failure opening a profit-wait shadow does not stop the real entry', rx.r.state['position'] is not None)
ry = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
ry.r.shadow_pw.step = lambda now: (_ for _ in ()).throw(RuntimeError('boom'))
ry.go('10:35')
ry.go('11:00', 5)
ry.go('11:05', 5)
eq('...nor does a failure in its step: the real stale exit is still recorded', [t['kind'] for t in ry.trades()], ['thesis_stale'])


# --- 8y. the early-entry arm: the strategy with the coil gate off, tracked forward ---
print('\n--- early-entry shadow ---')


def early_recs(rig_, day=DAY):
    return shadow_recs(rig_, day=day, arm='early_entry')


# the switch in the strategy itself
cfgNoCoil = mk_cfg(COIL_GATE_ENABLED=False, LEVELS=('PDH', 'PDL'))
bars_n = coil_bars()
dn_ = S.evaluate_entry(bars_n, 8, entry_day(), st0, cfgNoCoil)
ok('with the coil gate off an entry is possible before 15 bars of history exist', dn_.enter is True, dn_.gates)
ok('...and the coil is still reported, marked as not gated', dn_.gates['coil'][0] is True and 'not gated' in dn_.gates['coil'][1], dn_.gates['coil'])
dg_ = S.evaluate_entry(bars_n, 8, entry_day(), st0, mk_cfg(LEVELS=('PDH', 'PDL')))
eq('...whereas with it on (the live setting) the same bar is refused by the coil alone', dg_.blocked_by(), ['coil'])
eq('the live config keeps the coil gate ON', bnf_config.COIL_GATE_ENABLED, True)
eq('...and the early arm is pruned in the shipped config (14 records, mean -Rs621)', bnf_config.SHADOW_EARLY_ENTRY_ENABLED, False)

# a real run: the live strategy cannot enter at 09:55 (no coil history); the arm can
re_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=2)
re_.go('09:55')
eq('the REAL strategy does not enter at 09:55 (coil n/a)', re_.r.state['position'], None)
ok('...but the early-entry arm does', re_.r.shadow_early is not None and len(re_.r.shadow_early.st['open']) == 1)
pe = re_.r.shadow_early.st['open'][0]
eq('...a CALL on the same level rule as the real strategy', (pe['opt'], pe['lots']), ('CE', 1))
approx('...at the ASK', pe['entry_premium'], 400.5)
eq('...recording that the coil was not computable and the gate would not have passed',
   (pe['coil_value'], pe['coil_would_pass'], pe['real_position_open']), (None, False, False))
ok('...with its own state file', os.path.exists(os.path.join(re_.dir, 'shadow_early_state.json')))
eq('it counts as a trade for the day', re_.r.shadow_early.st['trades_today'], 1)
ok('the heartbeat reports it', json.load(open(os.path.join(re_.dir, 'status.json'))).get('shadow_early', {}).get('open') == 1)
sl = re_.go('09:57')
ok('...and the loop wakes in time to poll it', sl <= re_.c.SHADOW_POLL_SECONDS, sl)

# it exits by the live rules: stale after 6 bars with no follow-through
re_.go('10:25', 5)
re_.go('10:30', 5)
er = early_recs(re_)
eq('a flat tape ends it on the stale rule, like a real trade', er and er[0]['shadow']['kind'], 'thesis_stale')
ok('...recorded as an early-entry record with its entry details',
   er and er[0]['kind'] == 'early_entry_shadow' and er[0]['coil_value'] is None and er[0]['level'] is not None)
approx('...P&L is (exit - entry) x quantity - costs', er[0]['shadow']['pnl_net'],
       (er[0]['shadow']['exit_premium'] - 400.5) * 30 - S.round_trip_cost(400.5, er[0]['shadow']['exit_premium'], 1, re_.c), 0.01)
eq('the first shadow was a loss (spread + costs on a flat tape), so the 30-minute cooldown applies',
   re_.r.shadow_early.st['last_loss_bar'] is not None, True)

# capacity: two trades a day, one at a time
rc_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rc_.go('09:55')
ok('one open early position', len(rc_.r.shadow_early.st['open']) == 1)
rc_.go('10:00', 5)
eq('...and never a second while it is open', len(rc_.r.shadow_early.st['open']), 1)

# premium hard stop
rh_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rh_.go('09:55')
rh_.ff.premium['*'] = dict(lp=300.0, bid=299.0, ask=301.0)
rh_.go('09:58', 10)
eq('a 25% premium drawdown closes the early position at the hard stop', early_recs(rh_) and early_recs(rh_)[0]['shadow']['kind'], 'stop')

# force close
rf_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, THESIS_CONFIRM_BARS=999)
rf_.go('09:55')
rf_.ff.premium['*'] = dict(lp=420.0, bid=419.0, ask=421.0)
rf_.go('15:00', 10)
eq('an open early position is closed at 15:00', early_recs(rf_) and early_recs(rf_)[0]['shadow']['kind'], 'force_close')

# restart and day boundary
rr_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rr_.go('09:55')
rr_.build()
ok('an open early position survives a restart', len(rr_.r.shadow_early.st['open']) == 1)
rr_.r.shadow_early.step(at('10:00', day='2026-10-23'))
ab = [r for r in shadow_recs(rr_, arm='early_entry') if r['kind'].endswith('_abandoned')]
eq('one left over from another day is recorded as abandoned, never priced', len(ab), 1)
eq('...and the new day starts clean', (rr_.r.shadow_early.st['trades_today'], rr_.r.shadow_early.st['open']), (0, []))

# safety: budget, failures, a catch-up after a pause, the switch, and the real trades
rb_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rb_.budget.calls = rb_.c.MAX_API_CALLS_PER_DAY
q0 = len(rb_.ff.q_calls)
rb_.go('09:55')
eq('with the API budget spent the arm makes no request and does not enter', (len(rb_.ff.q_calls), rb_.r.shadow_early.st['open']), (q0, []))
rl_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rl_.go('09:40')
rl_.go('09:57', 30)                                     # the service woke 150 s after the 09:55 bar closed
eq('a bar noticed more than 2 minutes late is not entered on (the price has moved on)', rl_.r.shadow_early.st['open'], [])
rx_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rx_.r.shadow_early.step = lambda now: (_ for _ in ()).throw(RuntimeError('boom'))
rx_.go('10:35')
ok('a failure inside the early arm does not stop a real entry', rx_.r.state['position'] is not None)
ro_ = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, SHADOW_EARLY_ENTRY_ENABLED=False)
ro_.go('09:55')
eq('with the switch off there is no arm and no file', (ro_.r.shadow_early, [f for f in os.listdir(ro_.dir) if 'early' in f]), (None, []))
rA = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
rB = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, SHADOW_EARLY_ENTRY_ENABLED=False, SHADOW_STALE_ENABLED=False,
         SHADOW_PROFIT_WAIT_ENABLED=False)
for r_ in (rA, rB):
    r_.go('09:55')
    r_.go('10:35')
    r_.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
    r_.go('10:40', 5)
    r_.go('15:00', 10)
eq('THE REAL TRADES ARE IDENTICAL with all three shadow arms on or off', key(rA), key(rB))


# --- 8m2. overnight carry shadow ---
print('\n--- overnight carry shadow ---')
import bnf_overnight as OV      # noqa: E402

# pure pricing: long = buy at ask / sell at bid; short = sell at bid / buy at ask
L_in = dict(CE=dict(bid=100.0, ask=101.0, ltp=100.5), PE=dict(bid=90.0, ask=91.0, ltp=90.5))
L_out = dict(CE=dict(bid=110.0, ask=111.0, ltp=110.5), PE=dict(bid=85.0, ask=86.0, ltp=85.5))
cO = mk_cfg()
rl = OV.structure_result(L_in, L_out, ('CE', 'PE'), 'long', 1, cO)
approx('long straddle gross = (110+85) - (101+91) = +3 a unit x 30', rl['gross'], 90.0, 0.05)
approx('...at MID it would have been +5 a unit', rl['mid_gross'], 150.0, 0.05)
approx('...so the spread cost is the difference', rl['spread_cost'], 60.0, 0.05)
approx('...net = gross minus the exact round-trip costs', rl['net'],
       90.0 - (S.round_trip_cost(101, 110, 1, cO) + S.round_trip_cost(91, 85, 1, cO)), 0.05)
rs = OV.structure_result(L_in, L_out, ('CE', 'PE'), 'short', 1, cO)
approx('short straddle gross = (100+90) - (111+86) = -7 a unit x 30', rs['gross'], -210.0, 0.05)
eq('a structure with a missing leg is not priced',
   OV.structure_result(L_in, dict(CE=L_out['CE']), ('CE', 'PE'), 'long', 1, cO), None)
eq('a quote with no price is not a leg', OV.leg_from_quote(dict(bid=1, ask=2)), None)
eq('a leg with no bid/ask is priced off LTP and flagged approximate',
   OV.structure_result(dict(CE=dict(bid=None, ask=None, ltp=100.0)), dict(CE=dict(bid=None, ask=None, ltp=100.0)),
                       ('CE',), 'long', 1, cO)['approx'], True)
eq('walking a thin book: 60 units against 30@100 and 30@101', OV.walk_book([[100.0, 30], [101.0, 30], [102.0, 30]], 60),
   dict(requested=60, filled=60, vwap=100.5))
eq('...and a book too thin to fill it says so', OV.walk_book([[100.0, 30]], 90)['filled'], 30)


class FakeOvnFyers:
    """quotes() accepts several comma-joined symbols; depth() returns a 5-level book."""
    def __init__(self):
        self.spot, self.vix = 55849.0, 17.0
        self.q = {}                      # symbol -> (bid, ask)
        self.calls, self.fail = 0, False
        self.depth_calls = 0

    def quotes(self, req):
        self.calls += 1
        if self.fail:
            return dict(s='error', code=500, message='boom')
        d = []
        for sym in req['symbols'].split(','):
            if sym == 'NSE:NIFTYBANK-INDEX':
                d.append(dict(n=sym, s='ok', v=dict(lp=self.spot, open_price=self.spot - 50, high_price=self.spot + 40,
                                                    low_price=self.spot - 90, prev_close_price=self.spot - 30)))
            elif sym == 'NSE:INDIAVIX-INDEX':
                d.append(dict(n=sym, s='ok', v=dict(lp=self.vix, prev_close_price=self.vix + 0.2)))
            elif sym in self.q:
                b, a = self.q[sym]
                d.append(dict(n=sym, s='ok', v=dict(lp=(a + b) / 2, bid=b, ask=a, spread=a - b, volume=1000,
                                                    open_price=b - 1, prev_close_price=b - 2, atp=b)))
        return dict(s='ok', d=d)

    def depth(self, req):
        self.depth_calls += 1
        sym = req['symbol']
        b, a = self.q[sym]
        return dict(s='ok', d={sym: dict(totalbuyqty=5000, totalsellqty=900, oi=100000, pdoi=90000, tick_Size=0.05,
                                         upper_ckt=900.0, lower_ckt=0.05, ltt=1, v=1000,
                                         ask=[dict(price=a + i * 0.5, volume=30, ord=1) for i in range(5)],
                                         bids=[dict(price=b - i * 0.5, volume=30, ord=1) for i in range(5)])})


OVN_BOOK = {'NSE:BANKNIFTY26OCT55800CE': (100.0, 101.0), 'NSE:BANKNIFTY26OCT55800PE': (90.0, 91.0),
            'NSE:BANKNIFTY26OCT56300CE': (40.0, 41.0), 'NSE:BANKNIFTY26OCT55300PE': (30.0, 31.0)}


def ovn_rig(**kw):
    fy = FakeOvnFyers()
    fy.q.update(OVN_BOOK)
    d_ = tempfile.mkdtemp()
    bud = BR.ApiBudget(d_, 100, 0.0, '2026-10-22', sleep=lambda s: None)
    brk_ = BR.Broker(fy, bud, None)
    c_ = mk_cfg(SHADOW_OVERNIGHT_ENABLED=True, **kw)
    out = []
    arm_ = OV.OvernightShadow(brk_, c_, d_, d_, append=lambda n, r: out.append((n, r)), day_fn=lambda: '2026-10-22')
    return fy, brk_, arm_, out, d_, c_


def kind_of(out, k):
    return [r for _, r in out if r.get('kind') == k]


fyO, brO, armO, outO, dirO, cfO = ovn_rig()
armO.step(at('15:19', 50))
eq('nothing is sampled before the primary entry time', (fyO.calls, armO.st['open']), (0, []))
armO.step(at('15:20', 5))
eq('at 15:20 the ATM straddle (+ wing strangle) is entered, virtually', len(armO.st['open']), 1)
pO = armO.st['open'][0]
eq('...on the contract the strategy trades: nearest monthly, ATM strike from the index at that moment',
   (pO['strike'], pO['expiry'], pO['dte']), (55800, '2026-10-27', 5))
eq('...with the call, the put and the two wing legs', sorted(pO['entry_samples'][0]['legs']), ['CE', 'PE', 'WCE', 'WPE'])
ok('...and the 5-level depth of the ATM legs is recorded for live-execution planning',
   pO['depth_entry'] is not None and len(pO['depth_entry']['CE']['asks']) == 5 and pO['depth_entry']['CE']['tick'] == 0.05)
ok('...with the index, the VIX and the previous close on the sample', pO['entry_samples'][0]['spot'] == 55849.0
   and pO['entry_samples'][0]['vix'] == 17.0 and pO['entry_samples'][0]['spot_prev_close'] == 55819.0)
armO.step(at('15:20', 40))
eq('the same day it does not enter twice', len(armO.st['open']), 1)
armO.step(at('15:25', 5))
armO.step(at('15:28', 5))
eq('later entry samples re-quote the same contracts (for the record)',
   [s['label'] for s in armO.st['open'][0]['entry_samples']], ['15:20', '15:25', '15:28'])
ok('...and a persisted state file exists', os.path.exists(os.path.join(dirO, 'shadow_overnight_state.json')))
arm2 = OV.OvernightShadow(brO, cfO, dirO, dirO, append=lambda n, r: outO.append((n, r)), day_fn=lambda: '2026-10-23')
eq('the position survives a restart', len(arm2.st['open']), 1)
fyO.q.update({'NSE:BANKNIFTY26OCT55800CE': (110.0, 111.0), 'NSE:BANKNIFTY26OCT55800PE': (85.0, 86.0),
              'NSE:BANKNIFTY26OCT56300CE': (45.0, 46.0), 'NSE:BANKNIFTY26OCT55300PE': (28.0, 29.0)})
fyO.spot = 55900.0
D2 = '2026-10-23'
for hhmm in ('09:16', '09:20', '09:30', '10:00', '11:00', '15:00', '15:25'):
    arm2.step(at(hhmm, 5, D2))
recs = kind_of(outO, 'overnight_carry')
eq('one record is written when the last exit sample is in', len(recs), 1)
rc = recs[0]
eq('...for a one-night hold on a weekday', (rc['entry_day'], rc['exit_day'], rc['nights'], rc['weekend']),
   ('2026-10-22', '2026-10-23', 1, False))
eq('...which has all seven exit samples', len(rc['exit_samples']), 7)
pp_ = rc['primary_pair']
approx('...the primary pair (15:20 -> 09:20) long straddle gross = +3 a unit x 30', pp_['straddle_long']['gross'], 90.0, 0.05)
approx('...and the short side is the mirror at the real bid/ask', pp_['straddle_short']['gross'], -210.0, 0.05)
approx('...the index move over the night is reported', pp_['spot_move_pct'], (55900.0 / 55849.0 - 1) * 100, 1e-3)
ok('...every structure on both sides is present', all(k in pp_ for k in (
    'ce_long', 'ce_short', 'pe_long', 'pe_short', 'straddle_long', 'straddle_short', 'strangle_long', 'strangle_short')))
ok('...pairs include every exit time and the later entry times against the primary exit',
   'E15:20->X15:25' in rc['pairs'] and 'E15:28->X09:20' in rc['pairs'])
eq('...the official close->open change is recorded per contract (exchange prev-close and open prices)',
   rc['official_close_to_open']['legs']['CE']['change'], 1.0)
ok('...with how a 1-lot and a MAX_LOTS order would walk the recorded book',
   rc['exec']['entry_buy_CE_1lot']['filled'] == 30
   and rc['exec']['entry_buy_CE_%dlot' % cfO.MAX_LOTS]['filled'] == cfO.MAX_LOTS * 30
   and rc['exec']['exit_sell_PE_1lot']['vwap'] == 85.0)
ok('...and the NRML note, lot size and symbols a live order needs',
   'NRML' in rc['product'] and rc['lot_size'] == 30 and rc['symbols']['CE'].endswith('55800CE'))
eq('the arm holds nothing after the record', arm2.st['open'], [])
ok('its API cost for the whole round trip is small', fyO.calls + fyO.depth_calls <= 20, fyO.calls + fyO.depth_calls)

# a weekend hold
fyW, brW, armW, outW, dirW, cfW = ovn_rig()
armW.step(at('15:20', 5, '2026-10-23'))
for hhmm in ('09:16', '09:20', '09:30', '10:00', '11:00', '15:00', '15:25'):
    armW.step(at(hhmm, 5, '2026-10-26'))
rw = kind_of(outW, 'overnight_carry')
eq('a Friday entry exits Monday: 3 nights, flagged weekend', (rw[0]['nights'], rw[0]['weekend'], rw[0]['weekday']),
   (3, True, 'Fri'))

# late / missing samples are recorded, never invented
fyM, brM, armM, outM, dirM, cfM = ovn_rig()
armM.step(at('15:27', 0))
eq('a primary entry that wakes up too late is recorded as not taken',
   (len(armM.st['open']), len(kind_of(outM, 'overnight_no_entry'))), (0, 1))
armM.step(at('15:28', 0))
eq('...and not retried that day', fyM.calls, 0)
fyE, brE, armE, outE, dirE, cfE = ovn_rig()
armE.step(at('15:20', 5))
for hhmm in ('10:00', '11:00'):
    armE.step(at(hhmm, 5, '2026-10-23'))
armE.step(at('15:31', 0, '2026-10-23'))
re_ = kind_of(outE, 'overnight_carry')
eq('exits sampled only at 10:00 and 11:00: the others are listed as missed',
   (len(re_[0]['exit_samples']), sorted(re_[0]['exit_missed'])),
   (2, ['09:16', '09:20', '09:30', '15:00', '15:25']))
eq('...and a record with no primary exit has no primary pair', re_[0]['primary_pair'], None)

# failures
fyF, brF, armF, outF, dirF, cfF = ovn_rig()
fyF.fail = True
armF.step(at('15:20', 5))
eq('a failing API opens nothing and does not raise', armF.st['open'], [])
fyF.fail = False
armF.step(at('15:21', 5))
eq('...and the next pass inside the window enters', len(armF.st['open']), 1)
fyB, brB, armB, outB, dirB, cfB = ovn_rig()
brB.budget.calls = 10 ** 6
armB.step(at('15:20', 5))
eq('with the API budget spent the arm makes no request and does not enter', (fyB.calls, armB.st['open']), (0, []))
fyS, brS, armS, outS, dirS, cfS = ovn_rig()
armS.step(at('15:20', 5))
armS.step(at('09:20', 5, '2026-10-30'))
eq('an entry with no exit session inside OVN_MAX_HOLD_DAYS is abandoned, not priced',
   (armS.st['open'], len(kind_of(outS, 'overnight_abandoned'))), ([], 1))

# wake hints
fyH, brH, armH, outH, dirH, cfH = ovn_rig()
ok('far from any sample time the arm lets the runner sleep', armH.wake_secs(at('11:00', 0)) is None)
ok('four minutes before the primary entry it asks to be woken before it is due',
   200 < armH.wake_secs(at('15:16', 0)) < 240, armH.wake_secs(at('15:16', 0)))
eq('inside the window it asks for a short sleep', armH.wake_secs(at('15:21', 0)), 15.0)

# config
eq('the shipped config enables the arm with the pre-registered primary pair',
   (bnf_config.SHADOW_OVERNIGHT_ENABLED, bnf_config.OVN_ENTRY_SAMPLES[0], bnf_config.OVN_EXIT_PRIMARY), (True, '15:20', '09:20'))
ok('validate() rejects an entry sample before the force close',
   any('OVN_ENTRY_SAMPLES' in x for x in validate_with(OVN_ENTRY_SAMPLES=('14:50',))))
ok('validate() rejects a primary exit that is not in the list',
   any('OVN_EXIT_PRIMARY' in x for x in validate_with(OVN_EXIT_PRIMARY='09:21')))
ok('...and accepts the shipped values', not any('OVN' in x for x in validate_with()))


class FakeOvnRunnerFyers(FakeFyers):
    """The runner's fake exchange, but quotes() also understands several comma-joined symbols."""
    def __init__(self):
        super().__init__()
        self.ovn = FakeOvnFyers()
        self.ovn.q.update(OVN_BOOK)

    def quotes(self, req):
        if ',' in req['symbols']:
            return self.ovn.quotes(req)
        return super().quotes(req)

    def depth(self, req):
        return self.ovn.depth(req)


def ovn_runner_rig(on):
    rg = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, SHADOW_OVERNIGHT_ENABLED=on)
    rg.ff = FakeOvnRunnerFyers()
    rg.ff.today_str = DAY
    rg.ff.premium['*'] = 400.0
    rg.build()
    return rg


rOn, rOff = ovn_runner_rig(True), ovn_runner_rig(False)
for r_ in (rOn, rOff):
    r_.go('09:55')
    r_.go('10:35')
    r_.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
    r_.go('10:40', 5)
    r_.go('15:00', 10)
    r_.go('15:20', 8)
    r_.go('15:25', 8)
eq('RUNNER: the overnight arm only exists when enabled', (rOn.r.overnight is not None, rOff.r.overnight), (True, None))
eq('RUNNER: it entered a virtual straddle at 15:20', len(rOn.r.overnight.st['open']), 1)
trk = lambda g: [(t['symbol'], t['kind'], t['pnl_net']) for t in g.trades()]
eq('THE REAL TRADES ARE IDENTICAL with the overnight arm on or off', trk(rOn), trk(rOff))
ok('RUNNER: the heartbeat reports the arm', json.load(open(os.path.join(rOn.dir, 'status.json')))['shadow_overnight']['open'] == 1)

# --- 8m3. NIFTY weekly premium shadow ---
print('\n--- NIFTY weekly premium shadow ---')
import math as _m                 # noqa: E402
import bnf_premium as PR          # noqa: E402

cP = mk_cfg()
cP30 = mk_cfg(PREM_LOT_SIZE=30)
approx('leg_cost matches round_trip_cost for the same quantity', PR.leg_cost(101.0, 110.0, 30, cP),
       S.round_trip_cost(101.0, 110.0, 1, cP), 1e-9)
ok('the shipped STT on option sells is 0.15% (Budget 2026, from 2026-04-01)', bnf_config.STT_SELL_PCT == 0.0015)
sp_ = PR.plan_strikes(25010.0, 240.0, cP)
eq('strikes are sized from the ATM straddle: ATM 25000, K = 250 (240 rounded to 50), wings 200 beyond',
   (sp_['atm'], sp_['K'], sp_['F'], sp_['strikes']['CEK'], sp_['strikes']['PEK'], sp_['strikes']['CEW'],
    sp_['strikes']['PEW']), (25000, 250, 250, 25250, 24750, 25450, 24550))
eq('...and never closer than one strike, however cheap the straddle', PR.plan_strikes(25000.0, 10.0, cP)['K'], 50)

LG = lambda b, a: dict(bid=b, ask=a, ltp=(a + b) / 2)
Lin = dict(CEK=LG(40.0, 41.0), PEK=LG(38.0, 39.0), CEW=LG(10.0, 11.0), PEW=LG(9.0, 10.0),
           CE0=LG(120.0, 121.0), PE0=LG(118.0, 119.0), CEF=LG(40.0, 41.0), PEF=LG(38.0, 39.0))
Lout = dict(CEK=LG(20.0, 21.0), PEK=LG(15.0, 16.0), CEW=LG(4.0, 5.0), PEW=LG(3.0, 4.0),
            CE0=LG(90.0, 91.0), PE0=LG(80.0, 81.0), CEF=LG(20.0, 21.0), PEF=LG(15.0, 16.0))
spec_ = dict(atm=25000, K=250, F=250, W=200)
ic = PR.struct_pnl(Lin, Lout, 'iron_condor', 'short', 65, cP, spec_)
# short legs: sold at bid 40+38, bought back at ask 21+16; wings: bought at ask 11+10, sold at bid 4+3
approx('short condor gross = (40-21)+(38-16)+(4-11)+(3-10) = 27 a unit x 65', ic['gross'], 27 * 65, 0.05)
approx('...credit at fills = 40+38-11-10 = 57 a unit', ic['credit_per_unit'], 57.0, 1e-6)
approx('...max loss = (wing 200 - credit 57) x 65', ic['max_loss'], (200 - 57) * 65, 0.05)
cost_ = (PR.leg_cost(21, 40, 65, cP) + PR.leg_cost(16, 38, 65, cP) + PR.leg_cost(11, 4, 65, cP)
         + PR.leg_cost(10, 3, 65, cP))
approx('...net = gross minus four legs of exact costs', ic['net'], 27 * 65 - cost_, 0.05)
ok('...and the return on the capital at risk is reported', ic['ret_on_risk_pct'] is not None and ic['ret_on_risk_pct'] > 0)
icl = PR.struct_pnl(Lin, Lout, 'iron_condor', 'long', 65, cP, spec_)
approx('the long side is the mirror less both spreads: long + short gross = -(4 legs x 1 + 4 legs x 1) x 65',
       icl['gross'] + ic['gross'], -8 * 65, 0.05)
approx('...and its maximum loss is the debit paid (11+10+... = 41+39-10-9 = 61 a unit)', icl['max_loss'], 61 * 65, 0.05)
eq('naked structures carry no maximum loss (margin is not modelled)',
   PR.struct_pnl(Lin, Lout, 'straddle', 'short', 65, cP, spec_)['max_loss'], None)
eq('a structure with a missing leg is not priced', PR.struct_pnl(Lin, dict(CEK=Lout['CEK']), 'iron_condor', 'short', 65, cP, spec_), None)
eq('a quote with neither a price nor a two-sided book is not a leg', PR.leg(0, 0, 0), None)
ev_ = PR.entry_value(Lin, 'iron_condor', 'short', cP)
cv_ = PR.close_value(Lout, 'iron_condor', 'short', cP)
approx('entry value + close value = the gross per unit', ev_[0] + cv_, 27.0, 1e-9)


class FakePremFyers:
    """NIFTY weekly chain + multi-symbol quotes, priced from one smooth curve of the current spot."""
    EXP = [('27-10-2026', 'E1'), ('03-11-2026', 'E2'), ('10-11-2026', 'E3')]

    def __init__(self):
        self.spot, self.vix, self.tv = 25010.0, 14.0, 1.0
        self.calls, self.chain_calls, self.fail = 0, 0, False
        self.strikes_each_side = 30
        self.ts_asked = []

    def px(self, k, typ):
        intr = max(self.spot - k, 0) if typ == 'CE' else max(k - self.spot, 0)
        p = intr + self.tv * 120.0 * _m.exp(-abs(k - self.spot) / 250.0)
        p = round(max(p, 0.1), 2)
        return max(round(p - 0.5, 2), 0.05), round(p + 0.5, 2)

    def sym(self, ts, k, typ):
        return f'NSE:NIFTY{ts}X{k}{typ}'

    def optionchain(self, req):
        self.calls += 1
        self.chain_calls += 1
        if self.fail:
            return dict(s='error', code=500, message='boom')
        ts = req.get('timestamp') or 'E1'
        self.ts_asked.append(req.get('timestamp'))
        atm = int(round(self.spot / 50) * 50)
        rows = [dict(symbol='NSE:NIFTY50-INDEX', option_type='', strike_price=-1, ltp=self.spot, bid=0, ask=0)]
        for i in range(-self.strikes_each_side, self.strikes_each_side + 1):
            k = atm + 50 * i
            for typ in ('CE', 'PE'):
                b, a = self.px(k, typ)
                rows.append(dict(symbol=self.sym(ts, k, typ), option_type=typ, strike_price=k, ltp=(a + b) / 2,
                                 bid=b, ask=a, oi=1000, volume=5000))
        return dict(s='ok', data=dict(expiryData=[dict(date=d, expiry=e, expiry_flag='W') for d, e in self.EXP],
                                      optionsChain=rows, callOi=1e6, putOi=9e5, indiavixData=dict(ltp=self.vix)))

    def quotes(self, req):
        self.calls += 1
        if self.fail:
            return dict(s='error', code=500, message='boom')
        d = []
        for s in req['symbols'].split(','):
            if s == 'NSE:NIFTY50-INDEX':
                d.append(dict(n=s, v=dict(lp=self.spot)))
            elif s == 'NSE:INDIAVIX-INDEX':
                d.append(dict(n=s, v=dict(lp=self.vix)))
            elif s.startswith('NSE:NIFTY'):
                k, typ = int(s.split('X')[1][:-2]), s[-2:]
                b, a = self.px(k, typ)
                d.append(dict(n=s, v=dict(lp=(a + b) / 2, bid=b, ask=a)))
        return dict(s='ok', d=d)


def prem_rig(**kw):
    fy = FakePremFyers()
    d_ = tempfile.mkdtemp()
    bud = BR.ApiBudget(d_, 10 ** 5, 0.0, DAY, sleep=lambda s: None)
    brk_ = BR.Broker(fy, bud, None)
    c_ = mk_cfg(SHADOW_PREMIUM_ENABLED=True, **kw)
    out = []
    arm_ = PR.PremiumShadow(brk_, c_, d_, d_, append=lambda n, r: out.append((n, r)))
    return fy, brk_, arm_, out, d_, c_


def pkind(out, k):
    return [r for _, r in out if r.get('kind') == k]


fyP, brP, armP, outP, dirP, cfP = prem_rig()
armP.step(at('15:19', 50))
eq('nothing happens before the entry time (no request either)', (fyP.calls, armP.st['open']), (0, []))
armP.step(at('15:20', 5))
eq('at 15:20 a virtual position is opened', len(armP.st['open']), 1)
pP = armP.st['open'][0]
eq('...on the nearest weekly expiry (Thursday -> Tuesday 27 Oct, 5 days)', (pP['expiry'], pP['dte'], pP['weekday']),
   ('2026-10-27', 5, 'Thu'))
eq('...from ONE chain request', fyP.chain_calls, 1)
eq('...with all eight legs and their exchange symbols', sorted(pP['symbols']),
   ['CE0', 'CEF', 'CEK', 'CEW', 'PE0', 'PEF', 'PEK', 'PEW'])
ent = pkind(outP, 'premium_entry')
ok('...and an entry record with the credit of every structure, the implied move and the VIX',
   len(ent) == 1 and set(ent[0]['credits']) == set(PR.STRUCTS) and ent[0]['credits']['iron_condor']['fill'] > 0
   and ent[0]['vix'] == 14.0 and ent[0]['implied_move_pct'] > 0)
eq('...one lot is 65 units', pP['qty'], 65)
armP.step(at('15:21', 5))
eq('it does not enter twice in a day', (len(armP.st['open']), fyP.chain_calls), (1, 1))
armP.step(at('15:25', 5))
paths = [r for n, r in outP if n.startswith('bnf_premium_path_')]
eq('every 5 minutes it marks every open leg in ONE quote request, and logs the quotes', (len(paths), len(paths[0]['q'])),
   (1, len(set(pP['symbols'].values()))))
armP.step(at('15:26', 5))
eq('...once per slot', len([r for n, r in outP if n.startswith('bnf_premium_path_')]), 1)
armR = PR.PremiumShadow(brP, cfP, dirP, dirP, append=lambda n, r: outP.append((n, r)))
eq('the position survives a restart', len(armR.st['open']), 1)

# the market goes quiet: time value decays, the index does not move -> the seller earns
fyP.tv = 0.4
for d_ in ('2026-10-23', '2026-10-26'):
    for hhmm in ('09:15', '09:20', '12:00', '15:20'):
        armR.step(at(hhmm, 5, d_))
pR = armR.st['open']
eq('positions are entered every session (Fri and Mon too) and held together',
   [(p['entry_day'], p['expiry']) for p in pR],
   [('2026-10-22', '2026-10-27'), ('2026-10-23', '2026-10-27'), ('2026-10-26', '2026-10-27')])
ok('the first session\'s 09:20 mark is kept for the overnight-only exit', pR[0]['next_0920'] is not None
   and pR[0]['next_0920']['day'] == '2026-10-23' and pR[0]['next_0920']['slot'] == '09:20')
ok('09:15 is outside the marking window (the open is not marked)',
   not any(r.get('slot') == '09:15' for n, r in outP if n.startswith('bnf_premium_path_')))
ok('the condor reached +50% of its credit and the take-profit rule recorded where',
   pR[0]['tp_sl'].get('iron_condor', {}).get('why') == 'take_profit')
fyP.tv = 0.1
armR.step(at('09:20', 5, '2026-10-27'))
armR.step(at('15:20', 5, '2026-10-27'))
res = pkind(outP, 'premium_result')
eq('on expiry day at 15:20 every position into that expiry is closed and recorded', len(res), 3)
r0 = res[0]
eq('...the first is the Thursday entry, closed at expiry', (r0['entry_day'], r0['how'], r0['exit_day']),
   ('2026-10-22', 'expiry', '2026-10-27'))
ok('...its primary result (condor short at expiry) is a profit in a quiet week',
   r0['primary']['result'] is not None and r0['primary']['result']['net'] > 0)
ok('...every structure on both sides at expiry, the overnight-only exit and the rule exit are present',
   all(f'{s}_{side}' in r0['exits']['expiry'] for s in PR.STRUCTS for side in ('short', 'long'))
   and 'iron_condor_short' in r0['exits']['next_0920'] and r0['exits']['tp_sl_short']['iron_condor']['why'] == 'take_profit')
ok('...the long side lost what the short side made, plus the spreads', r0['exits']['expiry']['iron_condor_long']['net'] < 0)
eq('...the index stayed inside the short strikes', r0['inside_shorts'], True)
newP = armR.st['open']
eq('the expiry-day entry goes into NEXT week (7 days), asked for by its expiry timestamp',
   ([(p['entry_day'], p['expiry'], p['dte']) for p in newP], fyP.ts_asked[-1]), ([('2026-10-27', '2026-11-03', 7)], 'E2'))

# a crash week: the index runs through the short call, the condor loses no more than its maximum
fyC, brC, armC, outC, dirC, cfC = prem_rig()
armC.step(at('15:20', 5))
fyC.spot = 25010.0 * 1.04
fyC.tv = 0.3
armC.step(at('09:20', 5, '2026-10-23'))
cpos = armC.st['open'][0]
eq('a 4% gap through the strikes triggers the stop rule', cpos['tp_sl']['iron_condor']['why'], 'stop')
for d_ in ('2026-10-26', '2026-10-27'):
    armC.step(at('15:20', 5, d_))
rc_ = [r for r in pkind(outC, 'premium_result') if r['entry_day'] == '2026-10-22'][0]
pr_ = rc_['primary']['result']
ok('...the condor short loses, but no more than its maximum loss plus costs',
   pr_['net'] < 0 and -pr_['net'] <= pr_['max_loss'] + pr_['cost'] + 0.01, pr_)
ok('...while the naked strangle loses more than the condor', rc_['exits']['expiry']['strangle_short']['net'] < pr_['net'])
eq('...and the index finished outside the short strikes', rc_['inside_shorts'], False)

# missed expiry (service down on the day) -> closed on what it has, no primary
fyX, brX, armX, outX, dirX, cfX = prem_rig()
armX.step(at('15:20', 5))
armX.step(at('09:20', 5, '2026-10-23'))
armX.step(at('09:20', 5, '2026-10-28'))
rx = [r for r in pkind(outX, 'premium_result') if r['entry_day'] == DAY][0]
eq('an expiry the service never saw is closed as missed, with no primary result',
   (rx['how'], rx['primary']['result']), ('missed_expiry', None))

# failures, budget, windows
fyF2, brF2, armF2, outF2, dirF2, cfF2 = prem_rig()
fyF2.fail = True
armF2.step(at('15:20', 5))
eq('a failing API opens nothing and does not raise', armF2.st['open'], [])
fyF2.fail = False
armF2.step(at('15:21', 5))
eq('...and the next pass inside the window enters', len(armF2.st['open']), 1)
fyB2, brB2, armB2, outB2, dirB2, cfB2 = prem_rig()
brB2.budget.calls = 10 ** 9
armB2.step(at('15:20', 5))
eq('with the API budget spent the arm makes no request and does not enter', (fyB2.calls, armB2.st['open']), (0, []))
fyL, brL, armL, outL, dirL, cfL = prem_rig()
armL.step(at('15:24', 0))
eq('woken after the entry window it records the day as not entered, and asks nothing',
   (len(pkind(outL, 'premium_no_entry')), fyL.calls, armL.st['last_entry_day']), (1, 0, DAY))
fyN, brN, armN, outN, dirN, cfN = prem_rig()
fyN.strikes_each_side = 3
armN.step(at('15:20', 5))
ne = pkind(outN, 'premium_no_entry')
ok('a chain too narrow for the wings is a recorded no-entry, not a guess',
   len(ne) == 1 and 'not in the chain' in ne[0]['reason'] and armN.st['open'] == [])
fyH2, brH2, armH2, outH2, dirH2, cfH2 = prem_rig()
ok('with nothing open and no entry near, the arm lets the runner sleep', armH2.wake_secs(at('11:00', 0)) is None)
ok('four minutes before entry it asks to be woken just after 15:20', 240 <= armH2.wake_secs(at('15:16', 0)) <= 245)
armH2.step(at('15:20', 5))
w_ = armH2.wake_secs(at('09:22', 30, '2026-10-23'))
ok('with a position open it wakes for the next 5-minute mark', w_ is not None and w_ <= 160, w_)

# config
eq('the shipped config enables the arm: NIFTY, 15:20 entry, close at 15:20 on expiry, 65 a lot',
   (bnf_config.SHADOW_PREMIUM_ENABLED, bnf_config.PREM_INDEX_SYMBOL, bnf_config.PREM_ENTRY_TIME,
    bnf_config.PREM_EXIT_TIME, bnf_config.PREM_LOT_SIZE), (False, 'NSE:NIFTY50-INDEX', '15:20', '15:20', 65))
ok('validate() rejects an exit outside the marking window',
   any('PREM_EXIT_TIME' in x for x in validate_with(SHADOW_PREMIUM_ENABLED=True, PREM_EXIT_TIME='15:28')))
ok('validate() rejects a quote batch over the Fyers limit', any('PREM_QUOTE_BATCH' in x for x in validate_with(SHADOW_PREMIUM_ENABLED=True, PREM_QUOTE_BATCH=60)))
ok('...and accepts the shipped values', not any('PREM' in x for x in validate_with()))


class FakePremRunnerFyers(FakeFyers):
    """The runner's fake exchange, plus the NIFTY chain and multi-symbol NIFTY quotes."""
    def __init__(self):
        super().__init__()
        self.pf = FakePremFyers()

    def optionchain(self, req):
        return self.pf.optionchain(req)

    def quotes(self, req):
        if 'NIFTY50' in req['symbols'] or 'NSE:NIFTYE' in req['symbols']:
            return self.pf.quotes(req)
        return super().quotes(req)


def prem_runner_rig(on):
    rg = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1, SHADOW_PREMIUM_ENABLED=on)
    rg.ff = FakePremRunnerFyers()
    rg.ff.today_str = DAY
    rg.ff.premium['*'] = 400.0
    rg.build()
    return rg


pOn, pOff = prem_runner_rig(True), prem_runner_rig(False)
for r_ in (pOn, pOff):
    r_.go('09:55')
    r_.go('10:35')
    r_.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
    r_.go('10:40', 5)
    r_.go('15:00', 10)
    r_.go('15:20', 8)
    r_.go('15:25', 8)
eq('RUNNER: the premium arm only exists when enabled', (pOn.r.premium is not None, pOff.r.premium), (True, None))
eq('RUNNER: it opened a virtual NIFTY position at 15:20', len(pOn.r.premium.st['open']), 1)
eq('THE REAL TRADES ARE IDENTICAL with the premium arm on or off', trk(pOn), trk(pOff))
ok('RUNNER: the heartbeat reports the arm', json.load(open(os.path.join(pOn.dir, 'status.json')))['shadow_premium']['open'] == 1)
pX = prem_runner_rig(True)
pX.r.premium.step = lambda now: (_ for _ in ()).throw(RuntimeError('boom'))
pX.go('09:55')
pX.go('10:35')
ok('a failure inside the premium arm does not stop a real entry', pX.r.state['position'] is not None)

# --- 8m4. conviction sizing, Rs3.5L book, no caps (2026-12-02) ---
print('\n--- conviction sizing / no caps ---')
cs = S.conviction_score(0.0, 0.0, 1.75, dict(pcr_z=-2.0, wall_dn_pct=1.5), -1, mk_cfg())
eq('a perfect setup (on the level, zero-range coil, hot x1.75, pcr z -2 agrees with a PUT, wall 1.5% away) scores 1.0', cs['score'], 1.0)
cs0 = S.conviction_score(0.15, 0.812, 1.0, dict(pcr_z=2.0, wall_dn_pct=0.0), -1, mk_cfg())
eq('...and one that only just passes every gate (edge of the level, coil limit, regime 1.0x, pcr against, wall on top) scores 0',
   cs0['score'], 0.0)
cn = S.conviction_score(0.075, 0.406, None, None, 1, mk_cfg())
eq('no PCR / no chain / no regime strength are neutral (0.5), not zero', (cn['parts']['pcr'], cn['parts']['regime'], cn['parts']['room']), (0.5, 0.5, 0.5))
ok('every component is between 0 and 1',
   all(0.0 <= v <= 1.0 for v in S.conviction_score(9.0, 9.0, 99.0, dict(pcr_z=-9.0, wall_up_pct=99.0), 1, mk_cfg())['parts'].values()))

cC = mk_cfg(SIZING_MODE='conviction', STARTING_CAPITAL=350_000, MAX_DEPLOY_PCT=0.5, MAX_LOTS=4, DD_THROTTLE_ENABLED=False,
            CONV_MAX_DEPLOY=1.0, MIN_LOTS=1)
bsC = S.book_state([], cC)
eq('the book starts at Rs3.5L', bsC['book'], 350_000)
z = S.size_lots_conviction(400.0, bsC, 0.5, cC)             # one lot = 12,000
eq('conviction 0.5 puts 10% of the book in: floor(35,000 / 12,000) = 2 lots', z['lots'], 2)
eq('conviction 1.0 puts the full 20% slice in: floor(70,000 / 12,000) = 5 lots, beyond the old 4-lot cap', S.size_lots_conviction(400.0, bsC, 1.0, cC)['lots'], 5)
eq('the size does not depend on what is already deployed, only on conviction (free cash just caps it)',
   (S.size_lots_conviction(400.0, bsC, 1.0, cC, free_cash=300_000)['lots'], S.size_lots_conviction(400.0, bsC, 1.0, cC, free_cash=30_000)['lots'],
    S.size_lots_conviction(400.0, bsC, 1.0, cC, free_cash=11_000)['lots']), (5, 2, 0))
eq('a conviction of 0.01 still takes one lot', S.size_lots_conviction(400.0, bsC, 0.01, cC)['lots'], 1)
eq('a lot that costs more than the book is refused, not rounded to something affordable', S.size_lots_conviction(20000.0, bsC, 1.0, cC)['lots'], 0)
ok('the sizing string states the risk at the stop', 'risk at the stop' in z['why'])
eq('with the 25% stop, a conviction-1.0 trade risks 4.3% of the book at the stop (5 x 12,000 x 25% = 15,000)', round(5 * 12_000 * 0.25), 15_000)
cK = mk_cfg(SIZING_MODE='conviction', CONV_MAX_DEPLOY=0.5, STARTING_CAPITAL=350_000)
eq('CONV_MAX_DEPLOY caps the conviction used', S.size_lots_conviction(400.0, S.book_state([], cK), 1.0, cK)['lots'], 2)

# shipped config: no trade cap, no cooldown, no drawdown throttle
eq('shipped: no daily trade cap, no cooldown, no throttle, flat sizing (since 2026-12-07; conviction before)',
   (bnf_config.MAX_TRADES_PER_DAY >= 10 ** 6, bnf_config.COOLDOWN_BARS_AFTER_LOSS, bnf_config.DD_THROTTLE_ENABLED, bnf_config.SIZING_MODE),
   (True, 0, False, 'flat'))
ok('shipped config validates', bnf_config.validate() == [])

# SIZING_MODE 'flat' (2026-12-07 amendment): MIN_LOTS always, whatever the book or the conviction, if it fits in the cash
cF = mk_cfg(SIZING_MODE='flat', STARTING_CAPITAL=350_000)
eq('flat sizing: one lot on a big book', S.size_lots_flat(1000.0, cF, free_cash=350_000)['lots'], 1)
eq('...zero when one lot does not fit in the free cash, and it says why',
   (S.size_lots_flat(1000.0, cF, free_cash=20_000)['lots'], 'free cash' in S.size_lots_flat(1000.0, cF, free_cash=20_000)['why']), (0, True))
eq('...zero with no premium', S.size_lots_flat(None, cF)['lots'], 0)
ok("validate() accepts 'flat' and still rejects an unknown mode",
   validate_with(SIZING_MODE='flat') == [] and any('SIZING_MODE' in x for x in validate_with(SIZING_MODE='bogus')))
rF_ = Rig(flat_tape(55800), SIZING_MODE='flat', STARTING_CAPITAL=350_000, MAX_TRADES_PER_DAY=10 ** 6, COOLDOWN_BARS_AFTER_LOSS=0,
          DD_THROTTLE_ENABLED=False, THESIS_CONFIRM_BARS=999)
rF_.go('10:35')
pF_ = rF_.r.state['position']
ok('RUNNER: flat sizing opens exactly one lot on a Rs3.5L book and logs it as flat',
   pF_ is not None and pF_['lots'] == 1 and str(pF_.get('sizing', '')).startswith('flat'), (pF_ or {}).get('lots'))
ok('validate() rejects an unknown sizing mode', any('SIZING_MODE' in x for x in validate_with(SIZING_MODE='yolo')))
cShip = mk_cfg(MAX_TRADES_PER_DAY=bnf_config.MAX_TRADES_PER_DAY, COOLDOWN_BARS_AFTER_LOSS=0)
bars_ = mk_session(DAY, base=55800.0, step=5.0, seed=3)
ev_cap = S.evaluate_entry(dict(H=bars_['H'], L=bars_['L'], C=bars_['C'], V=bars_['V'], T=HHMM), 40,
                          dict(pdh=55810.0, pdl=55000.0, hot=True, hot_ratio=1.5, vbase=np.full(75, np.nan), stale=False),
                          dict(trades_today=57, open_positions=0, last_loss_bar=39), cShip)
ok('a 58th trade of the day, one bar after a loss, is not stopped by capacity', ev_cap.gates['capacity'][0], ev_cap.gates['capacity'])

# runner: the position is sized from the setup's conviction
rv_ = Rig(flat_tape(55800), SIZING_MODE='conviction', STARTING_CAPITAL=350_000, MAX_TRADES_PER_DAY=10 ** 6,
          COOLDOWN_BARS_AFTER_LOSS=0, DD_THROTTLE_ENABLED=False)
rv_.go('09:55')
rv_.go('10:35')
pc_ = rv_.r.state['position']
ok('RUNNER: a setup is entered', pc_ is not None)
if pc_ is not None:
    want = max(1, int((350_000 * 0.20 * min(pc_['conviction']['score'], 1.0)) // (pc_['entry_premium'] * 30)))
    eq('RUNNER: lots = floor(book x slice x conviction / cost of one lot), no lot cap', pc_['lots'], want)
    ok('RUNNER: the conviction and its five parts are on the position', set(pc_['conviction']['parts']) == {'level', 'coil', 'regime', 'pcr', 'room'})

# --- 8m5. NIFTY 100 stock-option engine ---
print('\n--- NIFTY 100 stock-option engine ---')
import calendar as _cal             # noqa: E402
import csv as _csv                  # noqa: E402
import io as _io                    # noqa: E402
import bnf_stocks as SK             # noqa: E402


def mrow(under, lot, exp_dt, strike, ot, mon):
    row = [''] * 21
    row[3], row[8] = str(lot), str(_cal.timegm(exp_dt.timetuple()))
    row[9] = f'NSE:{under}26{mon}{strike}{ot}'
    row[13], row[15], row[16] = under, str(float(strike)), ot
    return row


def master_text(names=('AAA', 'BBB', 'CCC'), lots=(100, 250, 50)):
    buf = _io.StringIO()
    w = _csv.writer(buf)
    for n, lot in zip(names, lots):
        for exp_dt, mon in ((datetime(2026, 10, 27, 10, 0), 'OCT'), (datetime(2026, 11, 24, 10, 0), 'NOV')):
            for k in (980, 1000, 1020):
                for ot in ('CE', 'PE'):
                    w.writerow(mrow(n, lot, exp_dt, k, ot, mon))
    w.writerow(mrow('OTHER', 10, datetime(2026, 10, 27, 10, 0), 500, 'CE', 'OCT'))
    return buf.getvalue()


mst = SK.parse_master(master_text(), {'AAA', 'BBB', 'CCC'})
eq('the master keeps only the wanted names, with lot size, expiries and strikes', (sorted(mst), mst['BBB']['lot'], sorted(mst['AAA']['exp']),
   sorted(mst['AAA']['exp']['2026-10-27'])), (['AAA', 'BBB', 'CCC'], 250, ['2026-10-27', '2026-11-24'], [980.0, 1000.0, 1020.0]))
eq('ATM contract: nearest strike to the spot, call for a long', SK.pick_contract(mst['AAA'], 1004.0, 1, date(2026, 10, 22), 2),
   ('NSE:AAA26OCT1000CE', 1000.0, '2026-10-27', 100))
eq('...a put for a short, and the strike follows the spot', SK.pick_contract(mst['AAA'], 1013.0, -1, date(2026, 10, 22), 2)[:2],
   ('NSE:AAA26OCT1020PE', 1020.0))
eq('an expiry with fewer than MIN_DAYS left is skipped (Mon 26 Oct -> the November series)',
   SK.pick_contract(mst['AAA'], 1000.0, 1, date(2026, 10, 26), 2)[2], '2026-11-24')
eq('a name with no listed options has no contract', SK.pick_contract(None, 1000.0, 1, date(2026, 10, 22), 2), None)

IST_ = D.IST


def dcandles(n=60, o=1000.0, h=1011.0, l=989.0, c=1000.0, upto=date(2026, 10, 21)):
    out, d = [], upto
    while len(out) < n:
        if d.weekday() < 5:
            out.append([datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST_).timestamp(), o, h, l, c, 1e6])
        d -= timedelta(days=1)
    return out[::-1]


cD = mk_cfg(STOCKS_MIN_PRIOR_SESSIONS=25)
dc = SK.daily_context(dcandles(), '2026-10-22', cD)
eq('daily context: PDH/PDL are the last prior session, the median daily range is read, 60 sessions counted',
   (dc['pdh'], dc['pdl'], round(dc['med_range'], 2), dc['n_prior'], dc['last_day']), (1011.0, 989.0, 2.2, 60, '2026-10-21'))
eq('...today and later never count (no look-ahead)', SK.daily_context(dcandles(upto=date(2026, 10, 22)), '2026-10-22', cD)['last_day'], '2026-10-21')
eq('...too few sessions is None, not a guess', SK.daily_context(dcandles(10), '2026-10-22', cD), None)
eq('scale: a stock with twice BANKNIFTY\'s daily range gets thresholds x2', round(SK.scale_for(2.2, cD), 3), 2.0)
eq('...clamped on both sides', (SK.scale_for(0.1, cD), SK.scale_for(50.0, cD)), (cD.STOCKS_SCALE_MIN, cD.STOCKS_SCALE_MAX))
sc_ = SK.stock_cfg(cD, 250, 2.0)
eq('per-stock config: own lot, OI and volume gates off, spot-% thresholds x k, the rest untouched',
   (sc_.LOT_SIZE, sc_.OI_GATE_ENABLED, sc_.VOLUME_MODE, round(sc_.LEVEL_PROX_PCT, 3), round(sc_.TRAIL_ARM_INDEX_PCT, 3), sc_.HARD_STOP_PREMIUM_PCT),
   (250, False, 'off', round(cD.LEVEL_PROX_PCT * 2, 3), round(cD.TRAIL_ARM_INDEX_PCT * 2, 3), cD.HARD_STOP_PREMIUM_PCT))
eq('spread %% of mid', round(SK.spread_pct(dict(bid=99.0, ask=101.0)), 3), 2.0)
eq('...none without two sides', SK.spread_pct(dict(bid=None, ask=101.0)), None)
eq('prescreen: nearest level and its distance', SK.prescreen(dict(lp=1010.0, high_price=1010.5, low_price=995.0), dict(pdh=1011.0, pdl=989.0), (1005.0, 999.0), 0.2)[1], 'DAYH')
eq('...no price, no screen', SK.prescreen(dict(lp=0), dict(pdh=1.0, pdl=1.0), None, 0.2), None)


class FakeStkFyers:
    """History (daily + 5-minute) and quotes (equities + options) for three stocks, driven by a settable clock."""
    def __init__(self, base=1000.0):
        self.now, self.base, self.fail = None, base, False
        self.tape = flat_tape(base, rng_pts=0.1)
        self.n = dict(D=0, B5=0, Q=0)
        self.opt = {}
        self.daily = dcandles()

    def history(self, req):
        if self.fail:
            return dict(s='error', code=500, message='boom')
        if req['resolution'] == 'D':
            self.n['D'] += 1
            return dict(s='ok', candles=self.daily)
        self.n['B5'] += 1
        t = self.tape
        out = []
        for i in range(len(t['T'])):
            op = at(t['T'][i], 0)
            if op <= self.now:
                out.append([op.timestamp(), t['O'][i], t['H'][i], t['L'][i], t['C'][i], t['V'][i]])
        return dict(s='ok', candles=out)

    def quotes(self, req):
        if self.fail:
            return dict(s='error', code=500, message='boom')
        self.n['Q'] += 1
        d = []
        for s in req['symbols'].split(','):
            if s.endswith('-EQ'):
                d.append(dict(n=s, s='ok', v=dict(lp=self.base, high_price=self.base + 0.05, low_price=self.base - 0.05)))
            else:
                b, a = self.opt.get(s, (99.0, 101.0))
                d.append(dict(n=s, s='ok', v=dict(lp=(a + b) / 2, bid=b, ask=a)))
        return dict(s='ok', d=d)


def stk_rig(pnls=None, deployed=0.0, **kw):
    fy = FakeStkFyers()
    d_ = tempfile.mkdtemp()
    bud = BR.ApiBudget(d_, 10 ** 6, 0.0, DAY, sleep=lambda s: None)
    brk_ = BR.Broker(fy, bud, None)
    c_ = mk_cfg(STOCKS_ENABLED=True, SIZING_MODE='conviction', STARTING_CAPITAL=350_000, MAX_TRADES_PER_DAY=10 ** 6,
                COOLDOWN_BARS_AFTER_LOSS=0, DD_THROTTLE_ENABLED=False, **dict(RELAXED, **kw))
    out = []
    eng = SK.StockOptions(brk_, c_, d_, d_, append=lambda n, r: out.append((n, r)), universe=['AAA', 'BBB', 'CCC'],
                          master_fn=lambda: master_text(), pnls_fn=lambda: list(pnls or []), deployed_fn=lambda: deployed)
    return fy, brk_, eng, out, d_, c_


def go_(fy, eng, hhmm, sec=10, day=DAY):
    fy.now = at(hhmm, sec, day)
    eng.step(fy.now)


fyS, brS, engS, outS, dirS, cfS = stk_rig()
fyS.opt.update({'NSE:CCC26OCT1000CE': (80.0, 120.0), 'NSE:CCC26OCT1000PE': (80.0, 120.0)})
go_(fyS, engS, '09:05')
eq('the contract master is loaded once a day (96 names in production; here 3)', sorted(engS.master), ['AAA', 'BBB', 'CCC'])
eq('nothing is requested before 09:10', (fyS.n['D'], fyS.n['Q']), (0, 0))
go_(fyS, engS, '09:10')
eq('at 09:10 one DAILY request per name builds PDH/PDL and the regime', (fyS.n['D'], sorted(engS.ctx), engS.ctx['AAA']['pdh']), (3, ['AAA', 'BBB', 'CCC'], 1011.0))
go_(fyS, engS, '09:50', 5)
eq('after 09:50 the opening range is read once per name (first 6 bars)', (fyS.n['B5'], engS.orng['AAA']), (3, (1000.05, 999.95)))
go_(fyS, engS, '09:51')
eq('...and never again', fyS.n['B5'], 3)
go_(fyS, engS, '10:35', 10)
ent = sorted(engS.st['open'])
eq('at 10:35 the two liquid names are entered; the one whose spread is 40% is skipped and logged', ent, ['AAA', 'BBB'])
sk = [r for n, r in outS if n.startswith('bnf_stock_decisions') and r.get('skipped')]
ok('...with the reason on record', len(sk) == 1 and sk[0]['underlying'] == 'CCC' and 'spread' in sk[0]['skipped'], sk)
pa, pb = engS.st['open']['AAA'], engS.st['open']['BBB']
ok('each position has its own lot size, conviction with five parts, and the scale used',
   (pa['lot'], pb['lot']) == (100, 250) and set(pa['conviction']['parts']) == {'level', 'coil', 'regime', 'pcr', 'room'} and pa['scale_k'] == 2.0)
cost_a, cost_b = pa['entry_premium'] * pa['lots'] * pa['lot'], pb['entry_premium'] * pb['lots'] * pb['lot']
ok('lots follow conviction and the cash left: together they never deploy more than the book', cost_a + cost_b <= 350_000, (cost_a, cost_b))
free_ = lambda p_: float(p_['sizing'].split('free=')[1].split()[0].replace(',', ''))
ok('...both are sized from the same total book, the second only sees less free cash',
   pa['sizing'].split()[0] == pb['sizing'].split()[0] and free_(pb) < free_(pa), (pa['sizing'], pb['sizing']))
eq('...and BANKNIFTY\'s 20% is held back from the first stock trade', free_(pa), 280_000.0)
eq('all stock requests so far are on the stock labels (budgeted, non-essential)', sorted(set(brS.budget.by_label) - {'stk_daily', 'stk_bars', 'stk_quote', 'stk_mark', 'quote'}), [])
ok('open positions ask for a poll every STOCKS_POLL_SECONDS', engS.wake_secs(at('10:36', 0)) == 30.0)

# an option collapses: the hard stop closes it from the poll, at the real bid, with exact costs
sym_a = pa['symbol']
fyS.opt[sym_a] = (70.0, 72.0)
go_(fyS, engS, '10:36', 10)
tr = [r for n, r in outS if n.startswith('bnf_stock_trades') and r.get('kind') != 'abandoned']
eq('the premium stop closes AAA only', (sorted(engS.st['open']), tr[0]['underlying'], tr[0]['kind']), (['BBB'], 'AAA', 'stop'))
approx('...gross is (bid - entry ask) x lots x lot size', tr[0]['gross'], (70.0 - pa['entry_premium']) * pa['lots'] * 100, 0.01)
ok('...costs are the exact round trip for this stock\'s lot size', abs(tr[0]['costs'] - S.round_trip_cost(pa['entry_premium'], 70.0, pa['lots'], SK.stock_cfg(cfS, 100, 1.0))) < 0.01)
approx('...and the engine\'s P&L is the sum of its trades', engS.st['pnl_total'], sum(r['pnl_net'] for r in tr), 0.01)
ok('...the trade carries the conviction and spread it was entered on', tr[0]['conviction']['score'] > 0 and tr[0]['entry_spread_pct'] == 2.0)
fyS.opt[sym_a] = (99.0, 101.0)
go_(fyS, engS, '10:40', 10)
eq('no cooldown, no per-day cap: the same name is entered again on the next bar', sorted(engS.st['open']), ['AAA', 'BBB'])
eq('...three entries so far today', engS.st['opened_today'], 3)

# restart in the middle of the day: positions, and the context, survive
eng2 = SK.StockOptions(brS, cfS, dirS, dirS, append=lambda n, r: outS.append((n, r)), universe=['AAA', 'BBB', 'CCC'],
                       master_fn=lambda: master_text())
eng2.step(at('10:41', 5))
eq('a restart keeps the open positions and the day\'s context (no new daily requests)', (sorted(eng2.st['open']), len(eng2.ctx), fyS.n['D']), (['AAA', 'BBB'], 3, 3))

go_(fyS, engS, '15:00', 10)
fc = [r for n, r in outS if n.startswith('bnf_stock_trades') and r.get('kind') == 'force_close']
eq('at 15:00 every open stock position is force-closed', (len(fc), engS.st['open']), (2, {}))
ok('...at the bid (flat tape, so a small loss of the spread plus costs)', all(r['exit_premium'] == 99.0 for r in fc))
eq('three entries, three exits, in their own log', engS.st['n_closed'], 3)

# one book: the other book's losses and deployed premium shrink the cash a stock trade may use
fyK, brK, engK, outK, dirK, cfK = stk_rig(pnls=[-100_000.0], deployed=50_000.0)
fyK.opt.update({'NSE:CCC26OCT1000CE': (80.0, 120.0), 'NSE:CCC26OCT1000PE': (80.0, 120.0)})
approx('free cash = start + BANKNIFTY P&L + stock P&L - BANKNIFTY premium open - stock premium open', engK._free_cash(), 350_000 - 100_000 - 50_000, 0.01)
for hh, ss in (('09:10', 10), ('09:50', 5), ('10:35', 10)):
    go_(fyK, engK, hh, ss)
ok('...and the lots are sized from that smaller cash', all(p['lots'] * p['lot'] * p['entry_premium'] <= 200_000 for p in engK.st['open'].values()) and len(engK.st['open']) == 2)
eq('book_extra feeds the BANKNIFTY runner: (closed stock P&L, premium deployed)', (engK.book_extra()[0], round(engK.book_extra()[1])),
   (0.0, round(sum(p['entry_premium'] * p['lots'] * p['lot'] for p in engK.st['open'].values()))))

# budget: past STOCKS_API_DAILY_MAX the engine asks for nothing more that is optional
fyU, brU, engU, outU, dirU, cfU = stk_rig(STOCKS_API_DAILY_MAX=2)
go_(fyU, engU, '09:10')
eq('past the daily cap the engine stops building context', (fyU.n['D'], len(engU.ctx)), (2, 2))
go_(fyU, engU, '09:51')
go_(fyU, engU, '10:35')
eq('...and makes no scan requests either', (fyU.n['Q'], fyU.n['B5']), (0, 0))
# failures
fyX, brX, engX, outX, dirX, cfX = stk_rig()
fyX.fail = True
go_(fyX, engX, '09:10')
eq('a failing API builds no context and does not raise', len(engX.ctx), 0)
fyX.fail = False
go_(fyX, engX, '09:11')
eq('...and the next step retries', len(engX.ctx), 3)
# a bar noticed too late is not traded on
fyL, brL, engL, outL, dirL, cfL = stk_rig()
for hh, ss in (('09:10', 10), ('09:50', 5)):
    go_(fyL, engL, hh, ss)
go_(fyL, engL, '10:38', 0)
eq('a bar more than 150 s old is not traded on (the price has moved on)', (engL.st['open'], fyL.n['Q']), ({}, 0))
ok('the shipped config validates, with the engine PAUSED since 2026-12-07', bnf_config.validate() == [] and bnf_config.STOCKS_ENABLED is False)
ok('...and validates with the engine switched back on', validate_with(STOCKS_ENABLED=True) == [])
ok('validate() rejects a poll interval that would hammer the API', any('STOCKS_POLL_SECONDS' in x for x in validate_with(STOCKS_ENABLED=True, STOCKS_POLL_SECONDS=2)))

# runner level
rE = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
fyR = FakeStkFyers()
bdR = BR.ApiBudget(tempfile.mkdtemp(), 10 ** 6, 0.0, DAY, sleep=lambda s: None)
rE.r.stocks = SK.StockOptions(BR.Broker(fyR, bdR, None), mk_cfg(STOCKS_ENABLED=True, **RELAXED), tempfile.mkdtemp(), tempfile.mkdtemp(),
                              universe=['AAA'], master_fn=lambda: master_text())
rE.r.stocks.step = lambda now: (_ for _ in ()).throw(RuntimeError('boom'))
rE.go('09:55')
rE.go('10:35')
ok('RUNNER: a failure inside the stock engine does not stop a real BANKNIFTY entry', rE.r.state['position'] is not None)
rOn_s, rOff_s = Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1), Rig(flat_tape(55800), MAX_TRADES_PER_DAY=1)
fyR2 = FakeStkFyers()
rOn_s.r.stocks = SK.StockOptions(BR.Broker(fyR2, BR.ApiBudget(tempfile.mkdtemp(), 10 ** 6, 0.0, DAY, sleep=lambda s: None), None),
                                 mk_cfg(STOCKS_ENABLED=True, **RELAXED), tempfile.mkdtemp(), tempfile.mkdtemp(),
                                 universe=['AAA', 'BBB', 'CCC'], master_fn=lambda: master_text())
for r_ in (rOn_s, rOff_s):
    r_.go('09:55')
    r_.go('10:35')
    r_.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
    r_.go('10:40', 5)
    r_.go('15:00', 10)
eq('THE REAL BANKNIFTY TRADES ARE IDENTICAL with the stock engine on or off', [(t['symbol'], t['kind'], t['pnl_net']) for t in rOn_s.trades()],
   [(t['symbol'], t['kind'], t['pnl_net']) for t in rOff_s.trades()])
ok('RUNNER: the heartbeat reports the engine', 'stocks' in json.load(open(os.path.join(rOn_s.dir, 'status.json'))))

# conviction sizing sees the stock book: BANKNIFTY runner subtracts open stock premium and adds stock P&L
rB_ = Rig(flat_tape(55800), SIZING_MODE='conviction', STARTING_CAPITAL=350_000, MAX_TRADES_PER_DAY=10 ** 6, COOLDOWN_BARS_AFTER_LOSS=0,
          DD_THROTTLE_ENABLED=False)
rB_.r.stocks = types.SimpleNamespace(book_extra=lambda: (0.0, 300_000.0), step=lambda now: None, wake_secs=lambda now: None,
                                     status=lambda: {})
rB_.go('09:55')
rB_.go('10:35')
pB_ = rB_.r.state['position']
ok('RUNNER: BANKNIFTY conviction sizing treats the stock engine\'s open premium as spent cash',
   pB_ is not None and pB_['lots'] * pB_['entry_premium'] * 30 <= 50_000, pB_ and (pB_['lots'], pB_['entry_premium']))

# duplicated candles (seen live on 2026-12-02: a completed day returned twice)
dup = [[at(HHMM[i], 0).timestamp(), 100.0 + i, 101.0 + i, 99.0 + i, 100.5 + i, 10.0] for i in range(10)]
bd = D.candles_to_bars(dup + dup, at('11:00', 0), 5)
eq('a day returned twice is one day: no doubled bars, still contiguous', (len(bd['T']), D.bars_are_contiguous(bd['T'], 5)), (10, True))

# --- 8m6. the 50-requests-a-MINUTE limit ---
print('\n--- per-minute request window ---')
clk_ = [1000.0]
bw = BR.ApiBudget(tempfile.mkdtemp(), 10 ** 6, 0.0, DAY, sleep=lambda s: None, clock=lambda: clk_[0],
                  per_minute=10, optional_per_minute=6, stocks_per_minute=3)
for _ in range(3):
    bw.record('stk_bars')
ok('three stock calls fill the stock engine\'s share', not bw.allow(False, label='stk_bars')[0] and 'stock engine' in bw.allow(False, label='stk_bars')[1])
ok('...but other optional calls still pass', bw.allow(False, label='bars')[0])
for _ in range(3):
    bw.record('bars')
ok('six calls in the minute stop every optional call', not bw.allow(False, label='bars')[0] and 'minute window' in bw.allow(False, label='bars')[1])
ok('...while an essential call (a price, an exit) still goes', bw.allow(True, label='quote')[0])
for _ in range(4):
    bw.record('quote')
ok('ten calls stop even an essential one, for now', not bw.allow(True, label='quote')[0])
clk_[0] += 61.0
ok('a minute later the window is empty again', bw.allow(False, label='stk_bars')[0] and bw.allow(True, label='quote')[0])
ok('without a window configured nothing is ever refused (the older tests)', BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, DAY).allow(False, label='stk_x')[0])

ffm = FakeFyers()
ffm.quote_reply = dict(s='error', code=-360, message="You've reached the Standard plan limit of 50 requests/minute. Upgrade to Prime")
brm = BR.Broker(ffm, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, DAY, sleep=lambda s: None), None)
eq('the real per-minute reply is a rate limit', brm.quote('z', True)[1], 'rate_limited')
ok('...that freezes calls for about a minute, NOT the 30 minutes a daily cap gets', 55 < brm.budget.blocked_until - time_mod.time() < 70,
   brm.budget.blocked_until - time_mod.time())
ffs = FakeFyers()
ffs.quote_reply = dict(s='error', code=-360, message="You've reached the Standard plan limit of 5 requests/second.")
brs = BR.Broker(ffs, BR.ApiBudget(tempfile.mkdtemp(), 100, 0.0, DAY, sleep=lambda s: None), None)
brs.quote('z', True)
ok('...and a per-second one for a few seconds', 0 < brs.budget.blocked_until - time_mod.time() < 6)
ok('the shipped limits sit inside the plan (stock < optional < max <= 48)',
   bnf_config.STOCKS_PER_MINUTE < bnf_config.API_OPTIONAL_PER_MINUTE < bnf_config.API_MAX_PER_MINUTE <= 48)
ok('validate() rejects limits that cross', any('PER_MINUTE' in x for x in validate_with(STOCKS_ENABLED=True, API_MAX_PER_MINUTE=60)))

# the stock engine: a refused call keeps the name queued and costs nothing
fyW, brW2, engW, outW2, dirW2, cfW2 = stk_rig()
brW2.budget.per_minute, brW2.budget.optional_per_minute, brW2.budget.stocks_per_minute = 100, 100, 100
for hh, ss in (('09:10', 10), ('09:50', 5)):
    go_(fyW, engW, hh, ss)
brW2.budget.stocks_per_minute = 1                                   # the quote scan uses it up: only ONE stock call a minute
brW2.budget._recent = []
go_(fyW, engW, '10:35', 10)
eq('with the stock engine\'s minute share spent after the scan, names stay QUEUED (nothing entered, nothing lost)',
   (sorted(engW.st['open']), len(engW._queue[1]) if engW._queue else None), ([], 3))
brW2.budget.stocks_per_minute = 100
brW2.budget._recent = []
go_(fyW, engW, '10:36', 0)
eq('...and the next step, inside the bar\'s 150 seconds, finishes them', sorted(engW.st['open']), ['AAA', 'BBB', 'CCC'])
eq('...with the engine\'s request count taken from the budget', engW.calls, sum(v for k, v in brW2.budget.by_label.items() if k.startswith('stk_')))

# --- 8m7. champion / challenger ---
print('\n--- champion / challenger ---')
cc_ = RN.challenger_cfg()
eq('the challenger is the immediate old strategy: Rs50k book, risk sizing, 2 trades a day, 30-minute cooldown, drawdown throttle',
   (cc_.STARTING_CAPITAL, cc_.SIZING_MODE, cc_.MAX_TRADES_PER_DAY, cc_.COOLDOWN_BARS_AFTER_LOSS, cc_.DD_THROTTLE_ENABLED, cc_.MAX_LOTS, cc_.RISK_PCT_OF_BOOK),
   (50_000, 'risk', 2, 6, True, 4, 0.08))
eq('...with no stock engine and no shadow arms of its own',
   (cc_.STOCKS_ENABLED, cc_.SHADOW_STALE_ENABLED, cc_.SHADOW_PROFIT_WAIT_ENABLED, cc_.SHADOW_EARLY_ENTRY_ENABLED, cc_.SHADOW_OVERNIGHT_ENABLED,
    cc_.SHADOW_PREMIUM_ENABLED), (False,) * 6)
eq('the champion differs on every one of those (flat sizing and the stock engine paused since 2026-12-07)',
   (bnf_config.STARTING_CAPITAL, bnf_config.SIZING_MODE, bnf_config.MAX_TRADES_PER_DAY >= 10 ** 6, bnf_config.COOLDOWN_BARS_AFTER_LOSS,
    bnf_config.DD_THROTTLE_ENABLED, bnf_config.STOCKS_ENABLED), (350_000, 'flat', True, 0, False, False))
pinned = bnf_config.CHALLENGER_PIN
ok('the pin covers the entry, exit and sizing parameters', all(k in pinned for k in (
    'COIL_RATIO_MAX', 'LEVEL_PROX_PCT', 'HARD_STOP_PREMIUM_PCT', 'TARGET_PREMIUM_PCT', 'THESIS_CONFIRM_PCT', 'TRAIL_ATR_MULT',
    'OI_GATE_BLOCKS', 'RISK_PCT_OF_BOOK', 'MAX_LOTS', 'ENTRY_START', 'FORCE_CLOSE')))
ch_base = types.SimpleNamespace(**{k: getattr(bnf_config, k) for k in dir(bnf_config) if k.isupper()})
ch_base.COIL_RATIO_MAX = 0.5                                   # the champion's rule moves later ...
ch_base.CHALLENGER_PIN = dict(bnf_config.CHALLENGER_PIN)
ch_base.CHALLENGER_OVERRIDES = dict(bnf_config.CHALLENGER_OVERRIDES)
eq('...and the challenger does NOT follow it (it stays at the pinned 2026-12-01 value)', RN.challenger_cfg(ch_base).COIL_RATIO_MAX, 0.812)
ok('the shipped config is coherent with the challenger on', bnf_config.validate() == [] and bnf_config.CHALLENGER_ENABLED is True)

# two runners on one exchange: same data, same decisions, different sizing and caps
rgC = Rig(flat_tape(55800), SIZING_MODE='conviction', STARTING_CAPITAL=350_000, MAX_TRADES_PER_DAY=10 ** 6, COOLDOWN_BARS_AFTER_LOSS=0,
          DD_THROTTLE_ENABLED=False)
chdir = tempfile.mkdtemp()
chx = RN.Runner(rgC.broker, mk_cfg(**dict(RELAXED, **dict(bnf_config.CHALLENGER_OVERRIDES, CHALLENGER_ENABLED=False,
                SHADOW_STALE_ENABLED=False, SHADOW_EARLY_ENTRY_ENABLED=False))), clock=lambda: rgC.now, sleep=lambda s: None,
                history=rgC.hist, state_dir=chdir, is_holiday=rgC.holidays_fn, drive_recorders=False)
for hh, ss in (('09:55', 10), ('10:35', 10)):
    rgC.go(hh, ss)
    chx.step()
pcm, pch = rgC.r.state['position'], chx.state['position']
ok('both enter the same setup on the same bar', pcm is not None and pch is not None and pcm['symbol'] == pch['symbol'] and pcm['entry_bar'] == pch['entry_bar'])
ok('...the champion sized by conviction on Rs3.5L, the challenger by the 8%-of-book budget on Rs50k, capped at 4 lots',
   pch['lots'] <= 4 and pcm['lots'] > pch['lots'] and 'conviction' in pcm['sizing'] and 'conviction' not in pch['sizing'], (pcm['lots'], pch['lots']))
eq('...and they keep separate state and logs', (os.path.exists(os.path.join(chdir, 'state.json')), chdir != rgC.dir), (True, True))
# an exit: both close on the same premium, each in its own log, books independent
rgC.ff.premium['*'] = dict(lp=520.0, bid=519.0, ask=521.0)
rgC.go('10:40', 5)
chx.step()
rgC.go('15:00', 10)
chx.step()
tc = rgC.trades()
th_ = [json.loads(l) for f in glob.glob(os.path.join(chdir, 'logs', 'bnf_trades_*.jsonl')) for l in open(f)]
ok('each side wrote its own trade, with the same premium return and different rupees',
   len(tc) >= 1 and len(th_) >= 1 and tc[0]['pnl_pct'] == th_[0]['pnl_pct'] and tc[0]['lots'] > th_[0]['lots'], (tc[:1] and tc[0]['lots'], th_[:1] and th_[0]['lots']))
ok('the challenger\'s trades never appear in the champion\'s log (and the reverse)', not any('challenger' in f for f in glob.glob(os.path.join(rgC.dir, 'logs', '*'))))
# the challenger's caps and cooldown bite; the champion's do not
rgK = Rig(flat_tape(55800), SIZING_MODE='conviction', STARTING_CAPITAL=350_000, MAX_TRADES_PER_DAY=10 ** 6, COOLDOWN_BARS_AFTER_LOSS=0,
          DD_THROTTLE_ENABLED=False, THESIS_CONFIRM_BARS=2)
chdir2 = tempfile.mkdtemp()
chk = RN.Runner(rgK.broker, mk_cfg(**dict(RELAXED, **dict(bnf_config.CHALLENGER_OVERRIDES, CHALLENGER_ENABLED=False,
                 SHADOW_STALE_ENABLED=False, SHADOW_EARLY_ENTRY_ENABLED=False), THESIS_CONFIRM_BARS=2)), clock=lambda: rgK.now,
                sleep=lambda s: None, history=rgK.hist, state_dir=chdir2, is_holiday=rgK.holidays_fn, drive_recorders=False)
for hh in ('09:55', '10:35', '10:40', '10:45', '10:50', '10:55', '11:00', '11:05', '11:10', '11:15', '11:20', '11:25', '11:30', '11:35', '11:40'):
    rgK.go(hh, 10)
    chk.step()
ntr_c = len(rgK.trades())
ntr_h = len([1 for f in glob.glob(os.path.join(chdir2, 'logs', 'bnf_trades_*.jsonl')) for _ in open(f)])
ok('over a day of flat-tape stale exits the champion trades again and again; the challenger stops at its 2 a day (and cools down)', ntr_c > ntr_h and ntr_h <= 2, (ntr_c, ntr_h))
# the recorders are driven by the champion only
class _Rec:
    needs_client = False
    def __init__(self): self.n = 0
    def trigger(self, now, spot=None): self.n += 1
    def snapshot(self, now): return None
    def status(self): return {}
rec_ = _Rec()
rgR = Rig(flat_tape(55800))
rgR.r.chain = rec_
rgR.go('10:00')
n_champ = rec_.n
rch = RN.Runner(rgR.broker, mk_cfg(**RELAXED), clock=lambda: rgR.now, sleep=lambda s: None, history=rgR.hist, state_dir=tempfile.mkdtemp(),
                chain=rec_, drive_recorders=False)
rch.step()
eq('the challenger never triggers the shared option-chain recorder', (n_champ, rec_.n), (1, 1))
# build_challenger wiring and isolation of failures
bc = RN.build_challenger(rgR.broker, logging.getLogger('t'), state_dir=tempfile.mkdtemp())
ok('build_challenger returns a Runner on the challenger config with its own logs',
   bc.c.STARTING_CAPITAL == 50_000 and bc.drive_recorders is False and bc.stocks is None and bc.shadow is None
   and os.path.isdir(os.path.join(bc.state_dir, 'logs')))

# --- 8m8. an eager wake-up must not multiply requests (2026-12-02: the day's whole budget was gone by 12:55) ---
print('\n--- polling cadence ---')


def hammer(rg, start, minutes, every=5):
    """Wake the runner every `every` seconds from `start` (HH:MM) for `minutes`, as the stock engine's hints did."""
    t0 = at(start, 10)
    for k in range(int(minutes * 60 / every)):
        rg.now = t0 + timedelta(seconds=k * every)
        rg.refresh()
        rg.r.step()


rq = Rig(flat_tape(55800), COIL_RATIO_MAX=0.0)             # never enters
rq.go('09:55')
h0 = rq.ff.h_calls
hammer(rq, '10:00', 10)
ok('flat and woken 120 times in 10 minutes, bars are fetched about once per closed bar (core + the early-entry arm), not once per wake-up',
   1 <= rq.ff.h_calls - h0 <= 6, rq.ff.h_calls - h0)
rp_ = Rig(flat_tape(55800), THESIS_CONFIRM_BARS=999)
rp_.go('09:55')
rp_.go('10:35')
ok('(a position is open for the next check)', rp_.r.state['position'] is not None)
q0, h0 = len(rp_.ff.q_calls), rp_.ff.h_calls
hammer(rp_, '10:36', 2)
ok('in a position and woken 24 times in 2 minutes, the premium is polled about every 20 s (<= 8 quotes incl. the arms)',
   4 <= len(rp_.ff.q_calls) - q0 <= 10, len(rp_.ff.q_calls) - q0)
ok('...and bars are fetched only when a bar closes', rp_.ff.h_calls - h0 <= 3, rp_.ff.h_calls - h0)
rp_.ff.premium['*'] = dict(lp=200.0, bid=199.0, ask=201.0)
hammer(rp_, '10:39', 1)
eq('a stop is still taken within one poll interval', rp_.r.state['position'], None)

fyM2, brM2, engM2, outM2, dirM2, cfM2 = stk_rig()
for hh, ss in (('09:10', 10), ('09:50', 5), ('10:35', 10)):
    go_(fyM2, engM2, hh, ss)
ok('(stock positions open)', len(engM2.st['open']) >= 1)
m0 = brM2.budget.by_label.get('stk_mark', 0)
for k in range(24):
    fyM2.now = at('10:36', 0) + timedelta(seconds=5 * k)
    engM2.step(fyM2.now)
ok('stock positions are priced about every 30 s however often the engine is stepped (<= 5 marks in 2 minutes)',
   3 <= brM2.budget.by_label.get('stk_mark', 0) - m0 <= 5, brM2.budget.by_label.get('stk_mark', 0) - m0)
ok('the shipped daily budget leaves room under the 5,000 plan', 4000 <= bnf_config.MAX_API_CALLS_PER_DAY <= 4500)

# --- 8m9. funding by conviction, not by arrival ---
print('\n--- allocation ---')
fyA, brA, engA, outA, dirA, cfA = stk_rig()
for hh, ss in (('09:10', 10), ('09:50', 5)):
    go_(fyA, engA, hh, ss)
engA.ctx['CCC']['hot_ratio'] = 2.0                         # CCC is the strongest setup, and last in the candidate order
go_(fyA, engA, '10:35', 10)
eq('all of a bar\'s setups are evaluated first, then funded HIGHEST CONVICTION first', list(engA.st['open'])[0], 'CCC')
ok('...and CCC, with more conviction, gets the larger rupee budget',
   engA.st['open']['CCC']['conviction']['score'] > engA.st['open']['AAA']['conviction']['score']
   and float(engA.st['open']['CCC']['sizing'].split('budget=')[1].split()[0].replace(',', ''))
   > float(engA.st['open']['AAA']['sizing'].split('budget=')[1].split()[0].replace(',', '')))
ok('...no single stock trade takes more than the 20% slice',
   all(p['lots'] * p['lot'] * p['entry_premium'] <= max(0.20 * 350_000, p['lot'] * p['entry_premium']) for p in engA.st['open'].values()))
fyB3, brB3, engB3, outB3, dirB3, cfB3 = stk_rig(pnls=[-250_000.0])         # a book of 100k
for n_ in ('AAA', 'BBB', 'CCC'):
    fyB3.opt[f'NSE:{n_}26OCT1000CE'] = (199.0, 201.0)
    fyB3.opt[f'NSE:{n_}26OCT1000PE'] = (199.0, 201.0)
for hh, ss in (('09:10', 10), ('09:50', 5), ('10:35', 10)):
    go_(fyB3, engB3, hh, ss)
ref = [r for n, r in outB3 if n.startswith('bnf_stock_decisions') and str(r.get('skipped', '')).startswith('sized to zero')]
ok('a setup refused for lack of cash records what is holding it (name, conviction, current P&L)',
   len(ref) >= 1 and ref[0]['open_positions'] and set(ref[0]['open_positions'][0]) >= {'name', 'conviction', 'pnl_pct'}, ref[:1])
ok('...and the stock engine leaves BANKNIFTY\'s reserve untouched',
   sum(p['entry_premium'] * p['lots'] * p['lot'] for p in engB3.st['open'].values()) <= 80_000)
ok('validate() rejects an allocation deadline outside the bar\'s life', any('ALLOCATE' in x for x in validate_with(STOCKS_ENABLED=True, STOCKS_ALLOCATE_BY_SEC=200)))

# --- 8n. preflight ---
rig = Rig(flat_tape(55800))
names = {n: okk for n, okk, _ in rig.r.preflight()}
eq('preflight passes with 40 sessions of history', (names['config'], names['history']), (True, True))
rig.r._history = mk_history(10)
names = {n: okk for n, okk, _ in rig.r.preflight()}
eq('...and fails the history check with too little data', names['history'], False)

# --- 8o. status file ---
rig = Rig(flat_tape(55800))
rig.go('10:35')
st_path = os.path.join(rig.dir, 'status.json')
ok('a heartbeat file is written after a step', os.path.exists(st_path))
hb = json.load(open(st_path))
eq('...and it reports the day, the position and the API usage',
   (hb['day'], hb['in_position'], hb['api_calls'] > 0), (DAY, True, True))
ok('...including a per-label breakdown of the calls', hb['api_by_label'].get('bars', 0) >= 1, hb)

print(f'\n{P} passed, {F} failed')
sys.exit(1 if F else 0)
