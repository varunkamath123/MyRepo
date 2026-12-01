# -*- coding: utf-8 -*-
"""NIFTY weekly premium shadow: is SELLING index options (defined risk) worth anything? Forward, virtual, no orders.

THE QUESTION. Every long-premium study in this project hit the same wall: the option price implies a bigger move
than the index delivers (90.7% of the old bot's entries bought volatility that never came, a median 34% over-
payment). The seller is paid that difference. Whether the payment survives the real bid/ask, exact costs and the
occasional large move is an empirical question, and Fyers delists expired contracts, so it can only be measured
forward. This arm measures it on NIFTY weekly options (the deepest index-option market in India; the side that
scales with capital), every session, and records both sides of every structure.

WHAT IT DOES (independent of the BANKNIFTY strategy; never touches its position, state or trade log; places no
order: there is no order path anywhere in this package).
  ENTRY   once a day at PREM_ENTRY_TIME (15:20) it reads the NIFTY option chain for the nearest weekly expiry that is
          at least PREM_MIN_DTE calendar days away (on expiry day itself: next week's). From the ATM straddle's mid
          price S (the market's own estimate of the move to expiry) it builds, with real bid/ask:
            straddle     ATM call + ATM put                                   (naked; margin not modelled)
            strangle     call/put at ATM +- K, K = S x PREM_SHORT_MULT        (naked; margin not modelled)
            iron_fly     ATM straddle + wings at ATM +- S                     (defined risk)
            iron_condor  strangle + wings PREM_WING_POINTS beyond it          (defined risk)  <- PRIMARY
  MARKS   every PREM_MARK_EVERY_MIN minutes while anything is open, ONE request quotes every open leg; the full
          quote set goes to bnf_premium_path_<date>.jsonl so any exit rule can be replayed later.
  EXITS   recorded per position, each priced at the real bid/ask with exact costs, BOTH sides:
            expiry      the mark at PREM_EXIT_TIME on expiry day (closing before settlement avoids exercise STT)
                        <- PRIMARY, pre-registered
            next_0920   the first mark at or after 09:20 on the next session (the overnight piece alone)
            tp_sl       exploratory: short side closed at the first mark where it is up PREM_TP_FRAC of the credit
                        or down PREM_SL_FRAC of it (else at expiry). Evaluated on 5-minute marks, so a stop can be
                        filled worse than its level: that gap is real and is recorded.
  One 'premium_result' record per position, plus path extremes and whether the index stayed inside the strikes.

THE PRE-REGISTERED RULE (EVALUATION.md, amendment 2026-12-01; judged by research/premium_review.py).
  Only iron_condor SHORT, entry 15:20 -> expiry 15:20 is judged. Evaluable at >= 60 entries over >= 12 expiries.
  "Worth a small live test" only if the 95% CI of the mean net P&L per entry (bootstrap that resamples whole
  EXPIRY WEEKS, because entries into the same expiry share its fate) is above 0 AND both chronological halves
  (by expiry) are above 0. Everything else is descriptive.

WHAT IT CANNOT SAY. Margin is not modelled (for the defined-risk structures the maximum loss is recorded instead).
A 60-entry sample will rarely contain a crash week; the defined-risk structures cap that loss by construction,
the naked ones do not, and nothing here makes the naked ones safe.

HOW IT STAYS SAFE (same rules as the other arms). Every request is non-essential: past the API budget it is
refused first. The runner wraps every entry point, so an exception here is logged and swallowed. State in its own
file. About 80 requests a day.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime

import bnf_config as cfg
import bnf_data

# structure -> [(leg, sign on the SHORT side)]; -1 = sold, +1 = bought. The LONG side flips every sign.
STRUCTS = {
    'straddle':    (('CE0', -1), ('PE0', -1)),
    'strangle':    (('CEK', -1), ('PEK', -1)),
    'iron_fly':    (('CE0', -1), ('PE0', -1), ('CEF', +1), ('PEF', +1)),
    'iron_condor': (('CEK', -1), ('PEK', -1), ('CEW', +1), ('PEW', +1)),
}
DEFINED = ('iron_fly', 'iron_condor')
PRIMARY = ('iron_condor', 'short', 'expiry')


def _hm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:5])


def _secs(now: datetime) -> int:
    return now.hour * 3600 + now.minute * 60 + now.second


def _num(x):
    try:
        v = float(x)
    except Exception:
        return None
    return v if v > 0 else None


# ── pure helpers (unit-tested) ──────────────────────────────────────────────
def leg_cost(buy_px: float, sell_px: float, qty: int, c=cfg) -> float:
    """Exact round-trip cost of one option leg (one buy + one sell order), same schedule as round_trip_cost."""
    buy_v, sell_v = buy_px * qty, sell_px * qty
    exch = c.EXCH_TXN_PCT * (buy_v + sell_v)
    return (2 * c.BROKERAGE_PER_ORDER + c.STT_SELL_PCT * sell_v + exch
            + c.GST_PCT * (2 * c.BROKERAGE_PER_ORDER + exch) + c.STAMP_BUY_PCT * buy_v)


def leg(bid, ask, ltp, **extra):
    """A priced leg, or None when there is no traded price."""
    lp = _num(ltp)
    if lp is None and not (_num(bid) and _num(ask)):
        return None
    d = dict(bid=_num(bid), ask=_num(ask), ltp=lp)
    d.update({k: v for k, v in extra.items() if v is not None})
    return d


def _mid(l: dict) -> float:
    return (l['bid'] + l['ask']) / 2.0 if l.get('bid') and l.get('ask') else l['ltp']


def _buy(l: dict, c=cfg):
    return (l['ask'], False) if l.get('ask') else (l['ltp'] * (1 + c.SLIPPAGE_PCT), True)


def _sell(l: dict, c=cfg):
    return (l['bid'], False) if l.get('bid') else (l['ltp'] * (1 - c.SLIPPAGE_PCT), True)


def round_gap(x: float, gap: int) -> int:
    return max(gap, int(round(x / gap)) * gap)


def plan_strikes(spot: float, straddle_mid: float, c=cfg) -> dict:
    """The strikes of every leg, from the index and the ATM straddle's mid price."""
    g = int(c.PREM_STRIKE_GAP)
    atm = int(round(spot / g) * g)
    K = round_gap(straddle_mid * float(c.PREM_SHORT_MULT), g)
    F = round_gap(straddle_mid, g)
    W = int(c.PREM_WING_POINTS)
    return dict(atm=atm, K=K, F=F, W=W,
                strikes=dict(CE0=atm, PE0=atm, CEK=atm + K, PEK=atm - K, CEF=atm + F, PEF=atm - F,
                             CEW=atm + K + W, PEW=atm - K - W))


def entry_value(legs: dict, struct: str, side: str, c=cfg):
    """(net premium per unit at fills, at mid). Positive = credit received. None if a leg is missing."""
    fl = md = 0.0
    for name, sgn in STRUCTS[struct]:
        l = legs.get(name)
        if l is None:
            return None
        s = sgn if side == 'short' else -sgn
        if s < 0:
            fl += _sell(l, c)[0]
        else:
            fl -= _buy(l, c)[0]
        md += -s * _mid(l)
    return fl, md


def close_value(legs: dict, struct: str, side: str, c=cfg):
    """Per-unit cash to CLOSE the position at fills (negative = pay). None if a leg is missing."""
    v = 0.0
    for name, sgn in STRUCTS[struct]:
        l = legs.get(name)
        if l is None:
            return None
        s = sgn if side == 'short' else -sgn
        v += (-_buy(l, c)[0]) if s < 0 else _sell(l, c)[0]
    return v


def struct_pnl(legs_in: dict, legs_out: dict, struct: str, side: str, qty: int, c=cfg, spec=None):
    """One structure, one side, entry legs -> exit legs, real fills and exact costs. None if any leg is missing."""
    names = STRUCTS[struct]
    if any(n not in legs_in or n not in legs_out for n, _ in names):
        return None
    gross = cost = mid_gross = 0.0
    approx = False
    credit = 0.0
    for name, sgn in names:
        e, x = legs_in[name], legs_out[name]
        s = sgn if side == 'short' else -sgn
        if s < 0:                                              # sold first, bought back
            pe_, a1 = _sell(e, c)
            px_, a2 = _buy(x, c)
            gross += (pe_ - px_) * qty
            cost += leg_cost(px_, pe_, qty, c)
            mid_gross += (_mid(e) - _mid(x)) * qty
            credit += pe_
        else:                                                  # bought first, sold
            pe_, a1 = _buy(e, c)
            px_, a2 = _sell(x, c)
            gross += (px_ - pe_) * qty
            cost += leg_cost(pe_, px_, qty, c)
            mid_gross += (_mid(x) - _mid(e)) * qty
            credit -= pe_
        approx = approx or a1 or a2
    net = gross - cost
    max_loss = None
    if struct in DEFINED and spec:
        width = spec['F'] if struct == 'iron_fly' else spec['W']
        max_loss = (width - credit) * qty if side == 'short' else -credit * qty    # long side: the debit paid
    return dict(gross=round(gross, 1), cost=round(cost, 1), net=round(net, 1), mid_gross=round(mid_gross, 1),
                spread_cost=round(mid_gross - gross, 1), credit_per_unit=round(credit, 2),
                max_loss=(round(max_loss, 1) if max_loss is not None else None),
                ret_on_risk_pct=(round(net / max_loss * 100, 2) if max_loss and max_loss > 0 else None),
                approx=bool(approx))


def all_pnls(legs_in, legs_out, qty, c=cfg, spec=None) -> dict:
    out = {}
    for s in STRUCTS:
        for side in ('short', 'long'):
            r = struct_pnl(legs_in, legs_out, s, side, qty, c, spec)
            if r is not None:
                out[f'{s}_{side}'] = r
    return out


def chain_rows(data: dict) -> tuple:
    """(spot, vix, {strike: {'CE': row, 'PE': row}}) from a Fyers optionchain 'data' block."""
    spot, by = None, {}
    for r in data.get('optionsChain') or []:
        ot = r.get('option_type')
        if ot not in ('CE', 'PE'):
            if spot is None:
                spot = _num(r.get('ltp'))
            continue
        try:
            k = int(float(r.get('strike_price')))
        except Exception:
            continue
        by.setdefault(k, {})[ot] = r
    vx = data.get('indiavixData') or {}
    vix = _num(vx.get('ltp')) if isinstance(vx, dict) else None
    return spot, vix, by


def parse_expiries(expiry_data) -> list:
    out = []
    for e in expiry_data or []:
        try:
            out.append((datetime.strptime(str(e.get('date')), '%d-%m-%Y').date(), str(e.get('expiry'))))
        except Exception:
            continue
    return sorted(out)


# ── the arm ─────────────────────────────────────────────────────────────────
class PremiumShadow:
    ARM = 'premium'
    STATE = 'shadow_premium_state.json'

    def __init__(self, broker, c=cfg, state_dir: str | None = None, log_dir: str | None = None,
                 append=None, day_fn=None, logger=None):
        self.b, self.c, self.log = broker, c, logger
        self.state_dir = state_dir or c.STATE_DIR
        self.log_dir = log_dir or os.path.join(self.state_dir, 'logs')
        self._append = append
        self.calls = 0
        self.closed_today = 0
        self._count_day = None
        self._warned = 0.0
        self.st = dict(last_entry_day=None, last_mark=None, open=[])
        self._load()

    # persistence
    @property
    def _path(self):
        return os.path.join(self.state_dir, self.STATE)

    def _load(self):
        try:
            with open(self._path, encoding='utf-8') as fh:
                st = json.load(fh)
            self.st = dict(last_entry_day=st.get('last_entry_day'), last_mark=st.get('last_mark'),
                           open=st.get('open', []))
        except Exception:
            self.st = dict(last_entry_day=None, last_mark=None, open=[])

    def _save(self):
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            tmp = self._path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump(self.st, fh)
            os.replace(tmp, self._path)
        except Exception as e:
            self._say('warning', f'[PREM] could not save state: {e}')

    def _say(self, level, msg):
        if self.log:
            getattr(self.log, level)(msg)

    def _write(self, name: str, day: str, rec: dict):
        if self._append:
            self._append(f'{name}_{day}.jsonl', rec)

    def status(self) -> dict:
        return dict(open=len(self.st['open']), closed_today=self.closed_today, calls=self.calls,
                    last_entry_day=self.st.get('last_entry_day'), last_mark=self.st.get('last_mark'))

    # ── timing ────────────────────────────────────────────────────────────
    def _bucket(self, now: datetime):
        """The mark slot this moment belongs to ('HH:MM'), or None outside the marking window."""
        step = int(self.c.PREM_MARK_EVERY_MIN)
        m = now.hour * 60 + now.minute
        b = (m // step) * step
        if b < _hm(self.c.PREM_FIRST_MARK) or b > _hm(self.c.PREM_LAST_MARK):
            return None
        if m - b > int(self.c.PREM_MARK_TOLERANCE_MIN):
            return None
        return f'{b // 60:02d}:{b % 60:02d}'

    def _entry_due(self, now: datetime, today: str) -> bool:
        if self.st.get('last_entry_day') == today:
            return False
        t = _hm(self.c.PREM_ENTRY_TIME) * 60
        return t <= _secs(now) <= t + int(self.c.PREM_ENTRY_TOLERANCE_MIN) * 60

    def wake_secs(self, now: datetime):
        """Seconds the runner may sleep before this arm next needs a look, or None."""
        try:
            today = now.strftime('%Y-%m-%d')
            s = _secs(now)
            step = int(self.c.PREM_MARK_EVERY_MIN) * 60
            cands = []
            if self.st['open']:
                nxt = (s // step + 1) * step
                if _hm(self.c.PREM_FIRST_MARK) * 60 - step <= s <= _hm(self.c.PREM_LAST_MARK) * 60:
                    cands.append(max(nxt - s + 5.0, 1.0))
                    if self._bucket(now) and self.st.get('last_mark') != f'{today} {self._bucket(now)}':
                        cands.append(5.0)
            if self.st.get('last_entry_day') != today:
                t = _hm(self.c.PREM_ENTRY_TIME) * 60
                if t <= s <= t + int(self.c.PREM_ENTRY_TOLERANCE_MIN) * 60:
                    cands.append(10.0)
                elif 0 < t - s <= 600:
                    cands.append(max(t - s + 2.0, 1.0))
            return min(cands) if cands else None
        except Exception:
            return None

    # ── one pass ──────────────────────────────────────────────────────────
    def step(self, now: datetime):
        today = now.strftime('%Y-%m-%d')
        if self._count_day != today:
            self._count_day, self.closed_today = today, 0
        try:
            self._expire_stale(now, today)
            b = self._bucket(now)
            if b and self.st['open'] and self.st.get('last_mark') != f'{today} {b}':
                self._mark(now, today, b)
            if self._entry_due(now, today):
                self._open(now, today)
            elif (self.st.get('last_entry_day') != today
                  and _secs(now) > (_hm(self.c.PREM_ENTRY_TIME) + int(self.c.PREM_ENTRY_TOLERANCE_MIN)) * 60):
                self.st['last_entry_day'] = today
                self._write('bnf_premium', today, dict(kind='premium_no_entry', day=today,
                                                       reason='entry time not reached in time',
                                                       ts=now.isoformat(timespec='seconds')))
        except Exception as e:
            import time as _t
            if _t.time() - self._warned > 600:
                self._warned = _t.time()
                self._say('warning', f'[PREM] step: {e}')
        self._save()

    # ── entry ─────────────────────────────────────────────────────────────
    def _open(self, now: datetime, today: str):
        c = self.c
        d0 = date.fromisoformat(today)
        self.calls += 1
        data, st = self.b.option_chain_for(c.PREM_INDEX_SYMBOL, '', int(c.PREM_CHAIN_STRIKES), label='prem_chain')
        if data is None:
            return                                                   # retried while the window is open
        exps = parse_expiries(data.get('expiryData'))
        pick = next(((d, ts) for d, ts in exps if (d - d0).days >= int(c.PREM_MIN_DTE)), None)
        if pick is None:
            self._no_entry(today, now, 'no expiry far enough away in the chain')
            return
        if exps and exps[0][0] != pick[0]:
            self.calls += 1
            data, st = self.b.option_chain_for(c.PREM_INDEX_SYMBOL, pick[1], int(c.PREM_CHAIN_STRIKES),
                                               label='prem_chain')
            if data is None:
                return
        spot, vix, rows = chain_rows(data)
        if not spot or not rows:
            return
        atm = int(round(spot / c.PREM_STRIKE_GAP) * c.PREM_STRIKE_GAP)
        a = rows.get(atm, {})
        ce0 = self._leg_from_row(a.get('CE'))
        pe0 = self._leg_from_row(a.get('PE'))
        if not ce0 or not pe0:
            self._no_entry(today, now, f'ATM {atm} not priced')
            return
        smid = _mid(ce0) + _mid(pe0)
        spec = plan_strikes(spot, smid, c)
        legs, symbols = {}, {}
        for name, k in spec['strikes'].items():
            r = rows.get(k, {}).get(name[:2])
            l = self._leg_from_row(r)
            if l is None:
                self._no_entry(today, now, f'leg {name} strike {k} not in the chain (strikecount {c.PREM_CHAIN_STRIKES})')
                return
            legs[name], symbols[name] = l, r['symbol']
        qty = int(c.PREM_LOTS) * int(c.PREM_LOT_SIZE)
        pos = dict(entry_day=today, entry_ts=now.isoformat(timespec='seconds'), weekday=now.strftime('%a'),
                   expiry=pick[0].isoformat(), dte=(pick[0] - d0).days, spec=spec, qty=qty, symbols=symbols,
                   entry=dict(ts=now.isoformat(timespec='seconds'), spot=spot, vix=vix, legs=legs),
                   straddle_mid=round(smid, 2), implied_move_pct=round(smid / spot * 100, 3),
                   path=dict(n=0, spot_min=spot, spot_max=spot, worst={}, best={}),
                   tp_sl={}, next_0920=None, nights=0)
        self.st['open'].append(pos)
        self.st['last_entry_day'] = today
        b = self._bucket(now)
        if b:
            self.st['last_mark'] = f'{today} {b}'                     # the entry IS this slot's mark
        credits = {}
        for s in STRUCTS:
            ev = entry_value(legs, s, 'short', c)
            if ev:
                credits[s] = dict(fill=round(ev[0], 2), mid=round(ev[1], 2))
        self._write('bnf_premium', today, dict(
            kind='premium_entry', day=today, ts=pos['entry_ts'], expiry=pos['expiry'], dte=pos['dte'],
            weekday=pos['weekday'], spot=spot, vix=vix, straddle_mid=pos['straddle_mid'],
            implied_move_pct=pos['implied_move_pct'], spec=spec, symbols=symbols, legs=legs, credits=credits,
            oi=dict(call=data.get('callOi'), put=data.get('putOi'))))
        ic = credits.get('iron_condor', {}).get('fill')
        self._say('info', f'[PREM] entered NIFTY {pos["expiry"]} (dte {pos["dte"]}) ATM {atm} straddle {smid:.1f} '
                          f'({pos["implied_move_pct"]:.2f}%), condor {atm - spec["K"]}/{atm + spec["K"]} '
                          f'wings +{spec["W"]}, credit {ic} (virtual)')

    def _no_entry(self, today, now, why):
        self.st['last_entry_day'] = today
        self._write('bnf_premium', today, dict(kind='premium_no_entry', day=today, reason=why,
                                               ts=now.isoformat(timespec='seconds')))

    @staticmethod
    def _leg_from_row(r):
        if not r:
            return None
        return leg(r.get('bid'), r.get('ask'), r.get('ltp'), oi=r.get('oi'), volume=r.get('volume'))

    # ── marks ─────────────────────────────────────────────────────────────
    def _mark(self, now: datetime, today: str, bucket: str):
        c = self.c
        syms = sorted({s for p in self.st['open'] for s in p['symbols'].values()})
        allq = {}
        base = [c.PREM_INDEX_SYMBOL, c.VIX_SYMBOL]
        per = max(1, int(c.PREM_QUOTE_BATCH) - len(base))
        for i in range(0, max(len(syms), 1), per):
            self.calls += 1
            qs, st = self.b.quotes_multi(syms[i:i + per] + base, essential=False, label='prem_quote')
            if qs is None:
                return                                               # retried within the slot's tolerance
            allq.update(qs)
        spot = _num((allq.get(c.PREM_INDEX_SYMBOL) or {}).get('lp'))
        vix = _num((allq.get(c.VIX_SYMBOL) or {}).get('lp'))
        if not spot:
            return
        self.st['last_mark'] = f'{today} {bucket}'
        quotes = {}
        for s in syms:
            v = allq.get(s) or {}
            l = leg(v.get('bid'), v.get('ask'), v.get('lp'))
            if l:
                quotes[s] = l
        self._write('bnf_premium_path', today, dict(ts=now.isoformat(timespec='seconds'), slot=bucket, spot=spot,
                                                    vix=vix, q={k: [v.get('bid'), v.get('ask'), v.get('ltp')]
                                                                for k, v in quotes.items()}))
        smp = dict(ts=now.isoformat(timespec='seconds'), slot=bucket, day=today, spot=spot, vix=vix)
        for pos in list(self.st['open']):
            legs = {n: quotes[s] for n, s in pos['symbols'].items() if s in quotes}
            self._update(pos, legs, smp, today)
            if today == pos['expiry'] and bucket >= c.PREM_EXIT_TIME:
                self._finalize(pos, legs, smp, today, 'expiry')

    def _update(self, pos, legs, smp, today):
        c = self.c
        p = pos['path']
        p['n'] += 1
        p['spot_min'] = min(p['spot_min'], smp['spot'])
        p['spot_max'] = max(p['spot_max'], smp['spot'])
        if today != pos['entry_day']:
            pos['nights'] = max(pos['nights'], 1)
            if pos['next_0920'] is None and smp['slot'] >= '09:20':
                pos['next_0920'] = dict(smp, legs=legs)
        ein = pos['entry']['legs']
        for s in STRUCTS:
            ev = entry_value(ein, s, 'short', c)
            cv = close_value(legs, s, 'short', c)
            if ev is None or cv is None:
                continue
            unreal = ev[0] + cv                                       # per unit, before costs
            if s not in p['worst'] or unreal < p['worst'][s][0]:
                p['worst'][s] = [round(unreal, 2), smp['ts']]
            if s not in p['best'] or unreal > p['best'][s][0]:
                p['best'][s] = [round(unreal, 2), smp['ts']]
            cr = ev[0]
            if s not in pos['tp_sl'] and cr > 0:
                if unreal >= float(c.PREM_TP_FRAC) * cr:
                    pos['tp_sl'][s] = dict(smp, legs={n: legs[n] for n, _ in STRUCTS[s]}, why='take_profit')
                elif unreal <= -float(c.PREM_SL_FRAC) * cr:
                    pos['tp_sl'][s] = dict(smp, legs={n: legs[n] for n, _ in STRUCTS[s]}, why='stop')

    # ── finishing ─────────────────────────────────────────────────────────
    def _expire_stale(self, now, today):
        """A position whose expiry passed without an exit mark (bot down, holiday) is closed on what it has."""
        for pos in list(self.st['open']):
            if today > pos['expiry']:
                self._finalize(pos, None, None, today, 'missed_expiry')

    def _finalize(self, pos, legs, smp, today, how):
        c = self.c
        ein, qty, spec = pos['entry']['legs'], pos['qty'], pos['spec']
        exits = {}
        if legs is not None and smp is not None:
            exits['expiry'] = all_pnls(ein, legs, qty, c, spec)
        nx = pos.get('next_0920')
        if nx:
            exits['next_0920'] = all_pnls(ein, nx['legs'], qty, c, spec)
        tp = {}
        for s in STRUCTS:
            hit = pos['tp_sl'].get(s)
            if hit:
                r = struct_pnl(ein, hit['legs'], s, 'short', qty, c, spec)
                if r:
                    tp[s] = dict(r, why=hit['why'], at=hit['ts'])
            elif legs is not None:
                r = struct_pnl(ein, legs, s, 'short', qty, c, spec)
                if r:
                    tp[s] = dict(r, why='held_to_expiry', at=smp['ts'])
        exits['tp_sl_short'] = tp
        spot_x = smp['spot'] if smp else None
        a, K = spec['atm'], spec['K']
        prim = (exits.get('expiry') or {}).get('iron_condor_short')
        rec = dict(
            kind='premium_result', entry_day=pos['entry_day'], exit_day=today, how=how, weekday=pos['weekday'],
            expiry=pos['expiry'], dte=pos['dte'], spec=spec, qty=qty, lot_size=int(c.PREM_LOT_SIZE),
            symbols=pos['symbols'], spot_entry=pos['entry']['spot'], spot_exit=spot_x,
            vix_entry=pos['entry']['vix'], vix_exit=(smp or {}).get('vix'),
            straddle_mid=pos['straddle_mid'], implied_move_pct=pos['implied_move_pct'],
            realised_move_pct=(round(abs(spot_x / pos['entry']['spot'] - 1) * 100, 3) if spot_x else None),
            inside_shorts=(a - K < spot_x < a + K) if spot_x else None,
            path=pos['path'], primary=dict(structure='iron_condor', side='short', exit='expiry', result=prim),
            exits=exits, entry_legs=ein, exit_legs=legs,
            product='NRML; closed before settlement at PREM_EXIT_TIME',
            note='margin not modelled; max_loss given for defined-risk structures; naked ones have no cap')
        self._write('bnf_premium', today, rec)
        self.st['open'].remove(pos)
        self.closed_today += 1
        self._say('info', f"[PREM] {pos['entry_day']}->{today} ({how}) NIFTY {pos['expiry']} condor short net "
                          f"{(prim or {}).get('net')}")
