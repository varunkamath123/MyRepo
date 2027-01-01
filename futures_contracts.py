"""Real futures contracts for the paper books (since Jan 1 2027): which contract a position holds, when it rolls, and what it is worth.

Signals, stops and trails stay on the underlying (cash stock / index), as in the research and the Futures Game. P&L, margin and costs use the futures CONTRACT:
  * a new position takes the nearest contract with more than ROLL_DAYS calendar days to expiry;
  * at ROLL_DAYS or fewer the position rolls: the held leg is closed at its price, the next contract is opened at its price, and each leg pays its own round-trip cost
    (NSE stock futures settle by delivery and brokers raise margins in the last days, so a paper trade does not ride into expiry);
  * a position opened before this module has no contract: on its next run it is moved onto one and carries its cash-price P&L up to that day (earlier rolls and the
    futures premium are not reconstructed).
A closed leg's P&L stays with its trade (carry_gross / carry_cost): it is part of the open P&L and is booked as realised when the TRADE closes.

A position is a plain dict; `lot_key` is "lot" (stock book) or "lot_size" (index book). side = +1 long, -1 short.
"""
from __future__ import annotations

import gzip
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote

import requests

log = logging.getLogger("futures_contracts")
IST = timezone(timedelta(hours=5, minutes=30))
ROLL_DAYS = 5                     # calendar days to expiry at which a position leaves the contract (about 3 sessions)
MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
QUOTE_URL = "https://api.upstox.com/v2/market-quote/quotes?instrument_key="


# ── Which contract ────────────────────────────────────────────────────────────

def chains(master: list, symbols) -> dict:
    """{underlying symbol: [{"key", "symbol", "expiry", "lot"}, ...] sorted by expiry} for stock and index futures."""
    want = set(symbols); out: dict = {}
    for x in master:
        if x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT" and x.get("underlying_symbol") in want:
            exp = datetime.fromtimestamp(x["expiry"] / 1000, IST).date().isoformat()
            out.setdefault(x["underlying_symbol"], []).append(
                {"key": x["instrument_key"], "symbol": x["trading_symbol"], "expiry": exp, "lot": int(x["lot_size"])})
    for v in out.values():
        v.sort(key=lambda c: c["expiry"])
    return out


def days_left(contract: dict, today: str) -> int:
    return (date.fromisoformat(contract["expiry"]) - date.fromisoformat(today)).days


def due_to_roll(contract: dict, today: str) -> bool:
    return days_left(contract, today) <= ROLL_DAYS


def tradable(chain: Optional[list], today: str) -> Optional[dict]:
    """The nearest contract a position may be opened in today."""
    return next((c for c in (chain or []) if days_left(c, today) > ROLL_DAYS), None)


# ── Money ─────────────────────────────────────────────────────────────────────

def leg_entry(p: dict) -> float:
    """Entry price of the CURRENT leg: the contract price, or the cash price for a position with no contract."""
    return p["fut_entry"] if p.get("contract") else p["entry_price"]


def notional(p: dict, lot_key: str = "lot") -> float:
    """The base for percentage returns: the notional at the trade's entry."""
    return p.get("entry_notional") or p["entry_price"] * p[lot_key]


def open_gross(p: dict, price: float, side: int = 1, lot_key: str = "lot") -> float:
    """Open P&L of one lot: closed legs net of their costs, plus the current leg (its exit cost is paid when it closes)."""
    return (p.get("carry_gross") or 0.0) - (p.get("carry_cost") or 0.0) + side * (price - leg_entry(p)) * p[lot_key]


def close_out(p: dict, price: float, side: int, leg_cost: float, lot_key: str = "lot") -> tuple:
    """(gross, cost, net) of the whole trade for one lot when the current leg closes at `price`."""
    gross = (p.get("carry_gross") or 0.0) + side * (price - leg_entry(p)) * p[lot_key]
    cost = (p.get("carry_cost") or 0.0) + leg_cost
    return gross, cost, gross - cost


def assign(p: dict, contract: dict, fut_px: float, cash_px: float, side: int = 1, lot_key: str = "lot") -> None:
    """Move a position that has no contract onto one, carrying its cash-price P&L so far."""
    p["entry_notional"] = p["entry_price"] * p[lot_key]
    p["carry_gross"] = side * (cash_px - p["entry_price"]) * p[lot_key]
    p["carry_cost"] = 0.0
    p.update(contract=dict(contract), fut_entry=fut_px, fut_last=fut_px)
    p[lot_key] = contract["lot"]


def roll(p: dict, old_px: float, new_contract: dict, new_px: float, side: int, leg_cost: float, lot_key: str = "lot") -> float:
    """Close the held leg at old_px, open new_contract at new_px. Returns the closed leg's net P&L."""
    leg_gross = side * (old_px - leg_entry(p)) * p[lot_key]
    p["carry_gross"] = (p.get("carry_gross") or 0.0) + leg_gross
    p["carry_cost"] = (p.get("carry_cost") or 0.0) + leg_cost
    p.update(contract=dict(new_contract), fut_entry=new_px, fut_last=new_px, rolls=(p.get("rolls") or 0) + 1)
    p[lot_key] = new_contract["lot"]
    return leg_gross - leg_cost


def price_of(p: dict, prices: dict, cash_px: Optional[float] = None) -> float:
    """What to mark a position at: its contract's price from `prices` ({key: px}), else its last seen contract price.
    A position with no contract is marked at the cash price."""
    c = p.get("contract")
    if not c:
        return cash_px if cash_px is not None else p["entry_price"]
    return (prices or {}).get(c["key"]) or p.get("fut_last") or p["fut_entry"]


# ── Data (Upstox) ─────────────────────────────────────────────────────────────

def load_master() -> list:
    return json.loads(gzip.decompress(requests.get(MASTER_URL, timeout=90).content))


def _headers() -> dict:
    from brokers.upstox_data import _headers as h
    return h()


def _fetch(keys: list) -> dict:
    r = requests.get(QUOTE_URL + ",".join(quote(k, safe="") for k in keys), headers=_headers(), timeout=30)
    r.raise_for_status()
    return r.json()["data"]


def quotes(keys, today: Optional[str] = None) -> dict:
    """{contract key: last price}. With `today`, only prices that traded today. A key that fails (e.g. expired) is skipped."""
    keys = sorted(set(keys)); out: dict = {}
    for i in range(0, len(keys), 100):
        chunk = keys[i:i + 100]
        try:
            rows = list(_fetch(chunk).values())
        except Exception as e:
            log.warning("contract quote batch failed (%s): retrying one by one", e)
            rows = []
            for k in chunk:
                try:
                    rows += list(_fetch([k]).values())
                except Exception as e1:
                    log.warning("no quote for %s: %s", k, e1)
        for v in rows:
            traded = datetime.fromtimestamp(int(v["last_trade_time"]) / 1000, IST).date().isoformat()
            if float(v["last_price"]) > 0 and (today is None or traded == today):
                out[v["instrument_token"]] = float(v["last_price"])
    return out


def market(symbols, held_keys, today: Optional[str]) -> tuple:
    """({symbol: contract a new position would take}, {contract key: price}) for the symbols and the held contracts."""
    try:
        ch = chains(load_master(), symbols)
    except Exception as e:
        log.error("instrument master unavailable (%s): no new contracts or rolls this run", e)
        ch = {}
    new = {s: tradable(ch.get(s), today or datetime.now(IST).date().isoformat()) for s in symbols}
    keys = {c["key"] for c in new.values() if c} | set(held_keys)
    try:
        prices = quotes(keys, today) if keys else {}
    except Exception as e:
        log.error("contract quotes unavailable (%s)", e)
        prices = {}
    return new, prices
