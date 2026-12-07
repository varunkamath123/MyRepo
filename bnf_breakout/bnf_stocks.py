# -*- coding: utf-8 -*-
"""NIFTY 100 stock-option engine: the SAME strategy on the monthly options of the NIFTY 100 stocks. PAPER trades, no orders.

WHAT IT IS. Owner's call (2026-12-02): "open trades into NIFTY 100 option trading too". Every decision, gate, exit and
sizing rule is the BANKNIFTY strategy's own code (bnf_strategy), run per stock with a per-stock copy of the config. It
writes real paper trades to bnf_stock_trades_<date>.jsonl (fills at the real ask in / bid out, exact costs), shares the
BANKNIFTY book (start capital + every closed P&L, minus premium already deployed) and uses the conviction sizing, with
no cap on trades or lots: one position per name, any number of names, bounded by cash only.

WHAT DIFFERS FROM BANKNIFTY (stated, because each is an untested assumption)
  * no OI/PCR gate and no volume gate: there is no per-stock chain history, so conviction's pcr/room parts are neutral (0.5);
  * the spot-% thresholds (level proximity, thesis buffer, confirm distance, trail arm) were calibrated on BANKNIFTY. They are
    multiplied by k = the stock's own median daily range / STOCKS_REF_DAILY_RANGE_PCT, clamped to [SCALE_MIN, SCALE_MAX];
  * premium stop/target (25% / 55%) are premium-%, unchanged. Stock options are monthly only, so ~28 days to expiry, and their
    ATM spread is wider (median ~2%): an entry whose spread exceeds STOCKS_MAX_SPREAD_PCT is skipped and logged.

HOW IT STAYS WITHIN THE API BUDGET (96 names x every bar would be ~7,000 requests a day against a plan of 5,000):
  * once a day: one DAILY-candle request per name for PDH/PDL and the regime (~96), one 5-minute request per name at ~09:50
    for the opening range (~96);
  * every closed bar: ONE batched quote request per 50 names to see which names are within reach of a level; only the closest
    STOCKS_MAX_CANDIDATES_PER_BAR get an intraday history request for the full decision;
  * open positions: one batched quote per poll for all of them, one history request per position per closed bar.
  Everything is non-essential except pricing and closing an open position, and the engine stops asking past STOCKS_API_DAILY_MAX.

ISOLATION (same rules as the other arms). The runner wraps every entry point; an exception here is logged and swallowed. State
in its own file. One step never works longer than STOCKS_STEP_SOFT_SECONDS, so the BANKNIFTY loop is never starved.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import types
import urllib.request
from datetime import date, datetime, timedelta

import numpy as np

import bnf_config as cfg_default
import bnf_data
import bnf_strategy as S

MASTER_URL = 'https://public.fyers.in/sym_details/NSE_FO.csv'
_SCALED = ('LEVEL_PROX_PCT', 'THESIS_BREAK_BUFFER_PCT', 'THESIS_CONFIRM_PCT', 'TRAIL_ARM_INDEX_PCT')


def _hm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:5])


def _secs(now: datetime) -> int:
    return now.hour * 3600 + now.minute * 60 + now.second


def eq_symbol(name: str) -> str:
    return f'NSE:{name}-EQ'


# ── pure helpers (unit-tested) ──────────────────────────────────────────────
def parse_master(text: str, names: set) -> dict:
    """Fyers NSE_FO symbol master -> {name: {'lot': int, 'exp': {iso_date: {strike: {'CE': sym, 'PE': sym}}}}} for `names`."""
    out = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 17 or row[16] not in ('CE', 'PE') or row[13] not in names:
            continue
        try:
            lot, strike = int(float(row[3])), float(row[15])
            exp = (datetime.utcfromtimestamp(int(row[8])) + timedelta(hours=5, minutes=30)).date().isoformat()
        except Exception:
            continue
        d = out.setdefault(row[13], dict(lot=lot, exp={}))
        d['exp'].setdefault(exp, {}).setdefault(strike, {})[row[16]] = row[9]
    return out


def pick_contract(entry: dict, spot: float, direction: int, today: date, min_days: int):
    """(symbol, strike, expiry_iso, lot) for the ATM option of the nearest expiry with >= min_days left, or None."""
    if not entry:
        return None
    for e in sorted(entry['exp']):
        if (date.fromisoformat(e) - today).days < min_days:
            continue
        strikes = sorted(k for k, v in entry['exp'][e].items() if 'CE' in v and 'PE' in v)
        if not strikes:
            continue
        k = min(strikes, key=lambda x: abs(x - spot))
        return entry['exp'][e][k]['CE' if direction > 0 else 'PE'], k, e, int(entry['lot'])
    return None


def daily_context(candles: list, today: str, c=cfg_default):
    """PDH, PDL, hot, hot_ratio, median daily range % from daily candles [[epoch,o,h,l,c,v],...] (oldest first).
    Only sessions BEFORE today count. None when there is not enough history."""
    rows = []
    for x in candles or []:
        try:
            d = datetime.fromtimestamp(float(x[0]), bnf_data.IST).strftime('%Y-%m-%d')
            if d < today and float(x[2]) > 0 and float(x[3]) > 0:
                rows.append((d, float(x[1]), float(x[2]), float(x[3])))
        except Exception:
            continue
    rows = sorted(set(rows))
    if len(rows) < int(c.STOCKS_MIN_PRIOR_SESSIONS):
        return None
    rv = [math.log(h / l) for _, _, h, l in rows]                # same daily proxy as research/long_history_review.py
    rng = [(h - l) / o * 100 for _, o, h, l in rows if o > 0]
    return dict(pdh=rows[-1][2], pdl=rows[-1][3], hot=S.hot_regime(rv, c), hot_ratio=S.hot_ratio(rv, c),
                med_range=float(np.median(rng[-60:])), n_prior=len(rows), last_day=rows[-1][0])


def scale_for(med_range_pct: float, c=cfg_default) -> float:
    return float(min(max(med_range_pct / float(c.STOCKS_REF_DAILY_RANGE_PCT), c.STOCKS_SCALE_MIN), c.STOCKS_SCALE_MAX))


def stock_cfg(base, lot: int, k: float):
    """A copy of the config for ONE stock: its lot size, the OI/volume gates off, the spot-% thresholds scaled by k."""
    ns = types.SimpleNamespace(**{n: getattr(base, n) for n in dir(base) if n.isupper()})
    ns.validate = lambda: []
    ns.LOT_SIZE = int(lot)
    ns.OI_GATE_ENABLED = False
    ns.VOLUME_MODE = 'off'
    for n in _SCALED:
        setattr(ns, n, float(getattr(base, n)) * k)
    return ns


def spread_pct(q: dict):
    b, a = q.get('bid'), q.get('ask')
    return (a - b) / ((a + b) / 2) * 100 if b and a and a > 0 else None


def prescreen(quote: dict, ctx: dict, orng, prox_pct: float):
    """Distance in % to the nearest level for a quote {lp, high_price, low_price}; None if no price. (dist, level_name)"""
    lp = float(quote.get('lp') or 0)
    if lp <= 0:
        return None
    lv = {}
    if ctx.get('pdh'):
        lv['PDH'] = ctx['pdh']
    if ctx.get('pdl'):
        lv['PDL'] = ctx['pdl']
    if orng:
        lv['ORH'], lv['ORL'] = orng
    if quote.get('high_price'):
        lv['DAYH'] = float(quote['high_price'])
    if quote.get('low_price'):
        lv['DAYL'] = float(quote['low_price'])
    best = min(((abs(v - lp) / lp * 100, n) for n, v in lv.items()), default=None)
    return best


# ── the engine ──────────────────────────────────────────────────────────────
class StockOptions:
    STATE = 'stocks_state.json'

    def __init__(self, broker, c=cfg_default, state_dir: str | None = None, log_dir: str | None = None, append=None,
                 logger=None, universe: list | None = None, master_fn=None, pnls_fn=None, deployed_fn=None,
                 clock_fn=None):
        self.b, self.c, self.log = broker, c, logger
        self.state_dir = state_dir or c.STATE_DIR
        self.log_dir = log_dir or os.path.join(self.state_dir, 'logs')
        self._append = append
        self._pnls_fn = pnls_fn or (lambda: [])                    # the BANKNIFTY runner's closed P&Ls
        self._deployed_fn = deployed_fn or (lambda: 0.0)           # premium BANKNIFTY has open right now
        self._master_fn = master_fn
        self._clock = clock_fn
        self.names = list(universe) if universe is not None else self._load_universe()
        self.day = None
        self._queue = None                                         # (bar index, [names still to evaluate])
        self._marked = None                                        # when open positions were last priced
        self._ready = []                                           # this bar's setups, waiting to be funded by conviction
        self.ctx, self.orng, self.master, self.cfgs = {}, {}, {}, {}
        self._warned = 0.0
        self.st = dict(day=None, last_bar=-1, open={}, pnl_total=0.0, n_closed=0, opened_today=0, quotes_last=None)
        self._load()

    # persistence / helpers
    @property
    def _path(self):
        return os.path.join(self.state_dir, self.STATE)

    def _load(self):
        try:
            with open(self._path, encoding='utf-8') as fh:
                st = json.load(fh)
            self.st.update({k: st[k] for k in self.st if k in st})
        except Exception:
            pass

    def _save(self):
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            tmp = self._path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump(self.st, fh, default=str)
            os.replace(tmp, self._path)
        except Exception as e:
            self._say('warning', f'[STK] could not save state: {e}')

    def _say(self, level, msg):
        if self.log:
            getattr(self.log, level)(msg)

    def _write(self, name: str, day: str, rec: dict):
        if self._append:
            self._append(f'{name}_{day}.jsonl', rec)

    def _load_universe(self) -> list:
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, self.c.STOCKS_UNIVERSE_FILE), encoding='utf-8') as fh:
            return [u['symbol'] for u in json.load(fh)]

    def status(self) -> dict:
        return dict(open=len(self.st['open']), closed=self.st['n_closed'], opened_today=self.st['opened_today'],
                    pnl_total=round(self.st['pnl_total'], 1), calls=self.calls, ctx=len(self.ctx), orng=len(self.orng),
                    names=len(self.names), last_bar=self.st['last_bar'], queue=len(self._queue[1]) if self._queue else 0)

    # book shared with BANKNIFTY
    def book_extra(self):
        """(closed stock P&L, premium deployed in open stock positions): the runner adds them to its own book."""
        dep = sum(p['entry_premium'] * p['lots'] * p['lot'] for p in self.st['open'].values())
        return float(self.st['pnl_total']), float(dep)

    def _book(self) -> float:
        """The one book: start capital + every closed P&L, BANKNIFTY's and the stocks'."""
        return float(self.c.STARTING_CAPITAL) + sum(self._pnls_fn()) + self.st['pnl_total']

    def _free_cash(self) -> float:
        """Cash a stock trade may use: the book less all open premium, less whatever of BANKNIFTY's reserve it is not using."""
        book = self._book()
        _, dep = self.book_extra()
        bnf = float(self._deployed_fn())
        held_back = max(book * float(self.c.CONV_BNF_RESERVE_PCT) - bnf, 0.0)
        return book - dep - bnf - held_back

    @property
    def calls(self) -> int:
        """Requests the engine has actually spent today (the budget's own count of stk_ labels)."""
        bl = getattr(getattr(self.b, 'budget', None), 'by_label', {}) or {}
        return sum(v for k, v in bl.items() if str(k).startswith('stk_'))

    def _budget_ok(self) -> bool:
        return self.calls < int(self.c.STOCKS_API_DAILY_MAX)

    # ── step ──────────────────────────────────────────────────────────────
    def wake_secs(self, now: datetime):
        try:
            if self.st['open']:
                return float(self.c.STOCKS_POLL_SECONDS)
            s = _secs(now)
            if s < _hm('09:10') * 60 or s > _hm('13:50') * 60:
                return None
            if self.day != now.strftime('%Y-%m-%d') or len(self.ctx) < len(self.names) or (
                    now.strftime('%H:%M') >= self.c.STOCKS_OR_FETCH_AT and len(self.orng) < len(self.ctx)):
                return 5.0
            nxt = (math.floor((s - 9 * 3600 - 15 * 60) / 300) + 1) * 300 + 9 * 3600 + 15 * 60 + 8
            return float(max(nxt - s, 1.0))
        except Exception:
            return None

    def step(self, now: datetime):
        import time as _t
        deadline = _t.monotonic() + float(self.c.STOCKS_STEP_SOFT_SECONDS)
        today = now.strftime('%Y-%m-%d')
        try:
            if self.day != today:
                self._new_day(now, today)
            if self.st['open'] and (self._marked is None
                                    or (now - self._marked).total_seconds() >= float(self.c.STOCKS_POLL_SECONDS) - 1.5):
                self._marked = now                                 # at its own cadence, however often the loop wakes
                self._manage(now, today, deadline)
            hhmm = now.strftime('%H:%M')
            if hhmm >= '09:10' and len(self.ctx) < len(self.names) and _t.monotonic() < deadline:
                self._build_ctx(now, today, deadline)
            if hhmm >= self.c.STOCKS_OR_FETCH_AT and len(self.orng) < len(self.ctx) and _t.monotonic() < deadline:
                self._fetch_or(now, today, deadline)
            if self.c.ENTRY_START <= hhmm <= S._hhmm_add(self.c.ENTRY_END, self.c.BAR_MINUTES) and _t.monotonic() < deadline:
                self._scan(now, today, deadline)
        except Exception as e:
            if _t.time() - self._warned > 600:
                self._warned = _t.time()
                self._say('warning', f'[STK] step: {e}')
        self._save()

    def _new_day(self, now, today):
        keep = self.st['open'] if self.st.get('day') == today else {}
        for name, p in self.st['open'].items():
            if self.st.get('day') != today:
                self._write('bnf_stock_trades', self.st.get('day') or today,
                            dict(kind='abandoned', underlying=name, symbol=p.get('symbol'),
                                 note='carried across a day boundary; not priced', pnl_net=0.0))
        self.st.update(day=today, last_bar=-1, open=keep, opened_today=0)
        self.day = today
        self.ctx, self.orng, self.cfgs = {}, {}, {}
        self._queue = None
        self._ready = []
        self._load_ctx_cache(today)
        self._load_master(today)

    # ── master and context ────────────────────────────────────────────────
    def _load_master(self, today):
        cache = os.path.join(self.state_dir, f'stocks_master_{today}.json')
        try:
            with open(cache, encoding='utf-8') as fh:
                raw = json.load(fh)
            self.master = {n: dict(lot=v['lot'], exp={e: {float(k): s for k, s in ks.items()} for e, ks in v['exp'].items()})
                           for n, v in raw.items()}
            return
        except Exception:
            pass
        try:
            text = self._master_fn() if self._master_fn else urllib.request.urlopen(MASTER_URL, timeout=60).read().decode()
            self.master = parse_master(text, set(self.names))
            with open(cache, 'w', encoding='utf-8') as fh:
                json.dump({n: dict(lot=v['lot'], exp={e: {str(k): s for k, s in ks.items()} for e, ks in v['exp'].items()})
                           for n, v in self.master.items()}, fh)
        except Exception as e:
            self.master = {}
            self._say('warning', f'[STK] contract master unavailable: {e}')

    def _ctx_cache_path(self, today):
        return os.path.join(self.state_dir, f'stocks_ctx_{today}.json')

    def _load_ctx_cache(self, today):
        try:
            with open(self._ctx_cache_path(today), encoding='utf-8') as fh:
                raw = json.load(fh)
            self.ctx, self.orng = raw.get('ctx', {}), {k: tuple(v) for k, v in raw.get('orng', {}).items()}
        except Exception:
            pass

    def _save_ctx_cache(self, today):
        try:
            with open(self._ctx_cache_path(today), 'w', encoding='utf-8') as fh:
                json.dump(dict(ctx=self.ctx, orng=self.orng), fh)
        except Exception:
            pass

    def _build_ctx(self, now, today, deadline):
        import time as _t
        start = (date.fromisoformat(today) - timedelta(days=int(self.c.STOCKS_CTX_DAYS))).isoformat()
        for n in self.names:
            if n in self.ctx or _t.monotonic() >= deadline or not self._budget_ok():
                continue
            if n not in self.master:
                self.ctx[n] = dict(skip='no listed options')
                continue
            cs, st = self.b.get_daily_symbol(eq_symbol(n), start, today, essential=False)
            if cs is None:
                break                                                # refused or failed: retried on a later step
            d = daily_context(cs, today, self.c)
            self.ctx[n] = d if d else dict(skip='not enough daily history')
        self._save_ctx_cache(today)

    def _fetch_or(self, now, today, deadline):
        import time as _t
        for n, d in self.ctx.items():
            if n in self.orng or d.get('skip') or _t.monotonic() >= deadline or not self._budget_ok():
                continue
            bars, st = self.b.get_bars_symbol(eq_symbol(n), today, now, essential=False)
            if bars is None:
                break
            if len(bars['T']) >= 6 and bnf_data.bars_are_contiguous(bars['T'], self.c.BAR_MINUTES):
                self.orng[n] = (float(np.max(bars['H'][:6])), float(np.min(bars['L'][:6])))
        self._save_ctx_cache(today)

    def _cfg(self, n):
        if n not in self.cfgs:
            k = scale_for(self.ctx[n]['med_range'], self.c)
            self.cfgs[n] = (stock_cfg(self.c, self.master[n]['lot'], k), k)
        return self.cfgs[n]

    # ── scanning ──────────────────────────────────────────────────────────
    def _closed_bar(self, now):
        """Index of the newest CLOSED 5-minute bar (bar i opens 09:15 + 5i), valid for 150 s after it closed, else None."""
        secs = _secs(now) - (9 * 3600 + 15 * 60) - 2
        if secs < 0:
            return None
        i = secs // (self.c.BAR_MINUTES * 60) - 1
        late = secs - (i + 1) * self.c.BAR_MINUTES * 60
        return i if i >= 0 and late <= 150 else None

    def _quotes(self, symbols):
        out = {}
        for j in range(0, len(symbols), 50):
            q, st = self.b.quotes_multi(symbols[j:j + 50], essential=False, label='stk_quote')
            if q is None:
                return None
            out.update(q)
        return out

    def _scan(self, now, today, deadline):
        import time as _t
        i = self._closed_bar(now)
        if i is None:
            self._expire_ready(now, today)
            self._queue = None
            return
        if i > self.st['last_bar'] and self._budget_ok():
            names = [n for n, d in self.ctx.items() if not d.get('skip') and n not in self.st['open']]
            if not names:
                return
            qs = self._quotes([eq_symbol(n) for n in names])
            if qs is None:
                return                                               # refused or failed: the same bar is retried next step
            self.st['last_bar'] = i
            self._expire_ready(now, today)
            cands = []
            for n in names:
                q = qs.get(eq_symbol(n)) or {}
                cf, k = self._cfg(n)
                lim = cf.LEVEL_PROX_PCT + float(self.c.STOCKS_PRESCREEN_SLACK_PCT) * k
                pr = prescreen(q, self.ctx[n], self.orng.get(n), lim)
                if pr and pr[0] <= lim:
                    cands.append((pr[0] / cf.LEVEL_PROX_PCT, n, pr[1]))
            cands.sort()
            self._write('bnf_stock_decisions', today, dict(
                ts=now.isoformat(timespec='seconds'), bar=i, names=len(names), candidates=len(cands),
                top=[(n, lv, round(r, 2)) for r, n, lv in cands[:10]]))
            self._queue = (i, [n for _, n, _ in cands[:int(self.c.STOCKS_MAX_CANDIDATES_PER_BAR)]])
        if not self._queue or self._queue[0] != i:
            return
        todo = self._queue[1]
        while todo and _t.monotonic() < deadline and self._budget_ok():
            n = todo[0]
            if n in self.st['open']:
                todo.pop(0)
                continue
            if self._consider(now, today, n, i) is False:
                break                                                # refused by the minute window: the rest waits for the next step
            todo.pop(0)
        late = _secs(now) - (9 * 3600 + 15 * 60) - 2 - (i + 1) * self.c.BAR_MINUTES * 60
        if self._ready and (not todo or late >= int(self.c.STOCKS_ALLOCATE_BY_SEC)):
            self._allocate(now, today, deadline)

    def _expire_ready(self, now, today):
        """Setups of an older bar that were never funded (refused requests, no time) are recorded and dropped."""
        for r in self._ready:
            self._skip(now, today, r['n'], r['d'], 'bar expired before it could be funded')
        self._ready = []

    def _consider(self, now, today, n, i):
        """Evaluate one name at bar i. Returns False when the API refused (the caller keeps the name queued)."""
        cf, k = self._cfg(n)
        bars, st = self.b.get_bars_symbol(eq_symbol(n), today, now, essential=False)
        if bars is None:
            return False
        if not bars['T'] or not bnf_data.bars_are_contiguous(bars['T'], self.c.BAR_MINUTES):
            return True
        j = len(bars['T']) - 1
        if j != i:
            return True                                              # the bar we meant is not the newest closed one
        d = S.evaluate_entry(bars, j, dict(self.ctx[n], vbase=np.full(75, np.nan), stale=False),
                             dict(trades_today=0, open_positions=0, last_loss_bar=None, oi=None), cf)
        if not d.enter:
            return True
        spot = float(bars['C'][j])
        pc = pick_contract(self.master.get(n), spot, d.direction, date.fromisoformat(today), int(self.c.MIN_DAYS_TO_EXPIRY))
        if pc is None:
            self._skip(now, today, n, d, 'no contract')
            return True
        self._ready.append(dict(n=n, d=d, pc=pc, k=k, bar=j))
        return True

    def _allocate(self, now, today, deadline):
        """Fund the waiting setups, HIGHEST CONVICTION FIRST, each with a slice of the total book (bnf_config, conviction)."""
        import time as _t
        self._ready.sort(key=lambda r: -r['d'].conviction.get('score', 0.0))
        while self._ready and _t.monotonic() < deadline:
            r = self._ready[0]
            if r['n'] in self.st['open'] or self._fund(now, today, r) is not False:
                self._ready.pop(0)
            else:
                break                                                # refused by the minute window: next step

    def _fund(self, now, today, r):
        n, d, k, j = r['n'], r['d'], r['k'], r['bar']
        cf = self._cfg(n)[0]
        sym, strike, exp, lot = r['pc']
        q, st = self.b.quote(sym, essential=False)
        if q is None and st.startswith('minute window'):
            return False                                             # refused, not unquotable: try again
        if q is None or not q.get('ask') or not q.get('bid'):
            self._skip(now, today, n, d, f'no two-sided quote ({st})')
            return True
        sp = spread_pct(q)
        if sp > float(self.c.STOCKS_MAX_SPREAD_PCT):
            self._skip(now, today, n, d, f'spread {sp:.2f}% > {self.c.STOCKS_MAX_SPREAD_PCT}%', spread=sp, quote=q)
            return True
        fill = float(q['ask'])
        bs = dict(book=self._book(), risk_mult=1.0, drawdown=0.0)
        if getattr(self.c, 'SIZING_MODE', 'conviction') == 'flat':
            sz = S.size_lots_flat(fill, cf, free_cash=self._free_cash())
        else:
            sz = S.size_lots_conviction(fill, bs, d.conviction.get('score', 0.0), cf, free_cash=self._free_cash())
        if sz['lots'] < 1:
            # what is holding the cash, so that 'close a weaker position for a stronger setup' can be judged on real cases
            held = [dict(name=m, conviction=(p.get('conviction') or {}).get('score'), pnl_pct=p.get('last_pct'),
                         entry_time=p.get('entry_time')) for m, p in self.st['open'].items()]
            self._skip(now, today, n, d, f"sized to zero: {sz['why']}", symbol=sym, ask=fill, lot_size=lot, open_positions=held)
            return True
        pos = S.new_position(d, fill, sz['lots'])
        pos.update(underlying=n, symbol=sym, strike=strike, expiry=exp, lot=lot, opt='CE' if d.direction > 0 else 'PE',
                   entry_time=now.isoformat(timespec='seconds'), entry_quote=q, entry_spread_pct=round(sp, 3),
                   sizing=sz['why'], conviction=d.conviction, scale_k=round(k, 3),
                   entry_gates={g: [bool(ok), det] for g, (ok, det) in d.gates.items()},
                   prem_best=0.0, prem_worst=0.0, polls=0, last_bar=j)
        self.st['open'][n] = pos
        self.st['opened_today'] += 1
        self._say('info', f"[STK] ENTRY {n} {pos['opt']} {sym} {sz['lots']} lot(s) x{lot} @ {fill:.2f} (spread {sp:.2f}%) | {sz['why']}")
        return True

    def _skip(self, now, today, n, d, why, **extra):
        self._write('bnf_stock_decisions', today, dict(
            ts=now.isoformat(timespec='seconds'), underlying=n, skipped=why, direction=int(d.direction),
            level=d.thesis.get('level'), conviction=d.conviction.get('score'), **{k: v for k, v in extra.items() if k != 'quote'}))

    # ── managing open positions ───────────────────────────────────────────
    def _manage(self, now, today, deadline):
        import time as _t
        hhmm = now.strftime('%H:%M')
        syms = [p['symbol'] for p in self.st['open'].values()]
        qs, st = self.b.quotes_multi(syms, essential=True, label='stk_mark')
        if qs is None:
            return
        for n in list(self.st['open']):
            p = self.st['open'][n]
            v = qs.get(p['symbol']) or {}
            bid, ask, lp = v.get('bid'), v.get('ask'), v.get('lp')
            mark = float(bid) if bid else (float(lp) * (1 - self.c.SLIPPAGE_PCT) if lp else None)
            if mark is None:
                continue
            pct = (mark - p['entry_premium']) / p['entry_premium']
            p['polls'] += 1
            p['prem_best'], p['prem_worst'] = max(p['prem_best'], pct), min(p['prem_worst'], pct)
            p['last_pct'] = round(pct * 100, 2)
            cf, _ = self._cfg(n) if n in self.ctx and n in self.master else (stock_cfg(self.c, p['lot'], 1.0), 1.0)
            dec = None
            if hhmm >= self.c.FORCE_CLOSE:
                dec = dict(kind='force_close', reason=f'end of day {self.c.FORCE_CLOSE}')
            else:
                dec = S.check_premium(p, pct, cf)
            if dec is None and _t.monotonic() < deadline:
                dec = self._bar_exit(now, today, n, p, cf)
            if dec:
                self._close(now, today, n, p, dec, mark)

    def _bar_exit(self, now, today, n, p, cf):
        secs = _secs(now) - (9 * 3600 + 15 * 60) - 2
        closed = secs // (self.c.BAR_MINUTES * 60) - 1
        if closed <= p['last_bar']:
            return None
        bars, st = self.b.get_bars_symbol(eq_symbol(n), today, now, essential=True)
        if bars is None or not bnf_data.bars_are_contiguous(bars['T'], self.c.BAR_MINUTES):
            return None
        last = len(bars['T']) - 1
        for idx in range(p['last_bar'] + 1, last + 1):
            view = {k: v[:idx + 1] for k, v in bars.items()}
            dec = S.on_bar_exit(p, view, idx, cf, replay=False)
            p['last_bar'] = idx
            if dec:
                return dec
        return None

    def _close(self, now, today, n, p, dec, fill):
        lots, lot = p['lots'], p['lot']
        cf = stock_cfg(self.c, lot, 1.0)
        gross = (fill - p['entry_premium']) * lots * lot
        cost = S.round_trip_cost(p['entry_premium'], fill, lots, cf)
        net = gross - cost
        held = (now - datetime.fromisoformat(p['entry_time'])).total_seconds() / 60
        rec = dict(kind=dec['kind'], reason=dec['reason'], underlying=n, symbol=p['symbol'], opt=p['opt'], strike=p['strike'],
                   expiry=p['expiry'], lots=lots, lot_size=lot, entry_time=p['entry_time'],
                   exit_time=now.isoformat(timespec='seconds'), held_min=round(held, 1),
                   entry_premium=round(p['entry_premium'], 2), exit_premium=round(fill, 2),
                   pnl_pct=round((fill / p['entry_premium'] - 1) * 100, 2), max_pnl_pct=round(p['prem_best'] * 100, 2),
                   min_pnl_pct=round(p['prem_worst'] * 100, 2), index_best_fav=round(p['best_fav'], 3),
                   index_worst_adv=round(p['worst_adv'], 3), gross=round(gross, 2), costs=round(cost, 2), pnl_net=round(net, 2),
                   entry_spread_pct=p.get('entry_spread_pct'), scale_k=p.get('scale_k'), conviction=p.get('conviction'),
                   sizing=p.get('sizing'), thesis=p['thesis'], entry_gates=p.get('entry_gates'), polls=p['polls'])
        self._write('bnf_stock_trades', today, rec)
        self.st['pnl_total'] += net
        self.st['n_closed'] += 1
        del self.st['open'][n]
        self._say('info', f"[STK] EXIT {n} {dec['kind']}: {dec['reason']} | {fill:.2f} ({rec['pnl_pct']:+.1f}%) net Rs{net:+,.0f}")
