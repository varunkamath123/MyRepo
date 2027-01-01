"""Scenario tests for the real-contract simulation (futures_contracts.py + stock_book.py + paper_trader.py). Offline: synthetic prices, temp ledgers.
Run from the repo root:  python research_nov2026/contracts_test.py"""
import json, logging, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pandas as pd
import futures_contracts as fc
import stock_book as sb

logging.disable(logging.CRITICAL)
sb.CASH_ON = sb.RISK_ON = sb.SHORTS_ON = True          # the retired books' code paths are still tested; C7 tests the switches off
T = Path(tempfile.mkdtemp())
sb.STATE_FILE, sb.TRADES_LOG, sb.SIGNALS_LOG, sb.ACCOUNT_LOG = T / "state.json", T / "trades.jsonl", T / "signals.jsonl", T / "account.jsonl"
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}")


def near(a, b):
    return abs(a - b) < 1e-6


def fresh():
    for f in T.iterdir():
        f.unlink()
    return sb._load_state()


def ms(d):
    return int(datetime.fromisoformat(d + "T10:00:00").replace(tzinfo=timezone.utc).timestamp() * 1000)


JAN = {"key": "JAN", "symbol": "AAA FUT 25 JAN 27", "expiry": "2027-01-25", "lot": 100}
FEB = {"key": "FEB", "symbol": "AAA FUT 23 FEB 27", "expiry": "2027-02-23", "lot": 100}
UNI = [{"symbol": "AAA", "key": "kAAA", "lot": 100}]
DF = pd.DataFrame({"datetime": pd.bdate_range(end="2027-01-04", periods=60), "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0})


def data(px, new, fut, vol=1000.0):
    return {"AAA": {"df": DF, "px": px, "vol": vol, "new": new, "fut": fut}}


def pos(**kw):
    base = dict(symbol="AAA", entry_date="2027-01-04", entry_price=102.0, atr=2.0, lot=100, slot=True, volx=1.7)
    base.update(kw)
    return sb.asdict(sb.StockPos(**base))


def held(**kw):
    return pos(contract=dict(JAN), fut_entry=102.5, fut_last=102.5, entry_notional=10250.0, **kw)


def trades():
    return [json.loads(l) for l in sb.TRADES_LOG.read_text().splitlines()] if sb.TRADES_LOG.exists() else []


print("C0: choosing a contract")
master = [{"segment": "NSE_FO", "instrument_type": "FUT", "underlying_symbol": "AAA", "expiry": ms(c["expiry"]), "instrument_key": c["key"], "trading_symbol": c["symbol"], "lot_size": 100}
          for c in (FEB, JAN)] + [{"segment": "NSE_FO", "instrument_type": "CE", "underlying_symbol": "AAA", "expiry": ms("2027-01-25")}]
ch = fc.chains(master, ["AAA"])["AAA"]
check("futures only, nearest first", [c["key"] for c in ch] == ["JAN", "FEB"])
check("19 Jan (6 days left): near month", fc.tradable(ch, "2027-01-19")["key"] == "JAN" and not fc.due_to_roll(JAN, "2027-01-19"))
check("20 Jan (5 days left): next month, and a Jan position is due to roll", fc.tradable(ch, "2027-01-20")["key"] == "FEB" and fc.due_to_roll(JAN, "2027-01-20"))

print("C1: a new entry takes a real contract")
st = fresh()
ev = sb.run_day(st, UNI, data(102.0, JAN, {"JAN": 102.5}, vol=2000.0), "2027-01-05", vol_adj=1.0)
p = st["positions"].get("AAA", {})
e = next((x for x in ev if x["event"] == "ENTRY"), {})
check("position holds the contract at the contract price; signal/stop stay on the share price",
      p.get("contract", {}).get("key") == "JAN" and p["fut_entry"] == 102.5 and p["entry_price"] == 102.0 and near(e["stop"], 98.0) and e["contract"] == JAN["symbol"])
check("no P&L at entry: equity unchanged, margin on the contract notional", near(st["account"]["capital"]["equity"], 350_000) and near(st["account"]["capital"]["margin_used"], sb.MARGIN_RATE * 102.5 * 100))

print("C2: marking, and stops judged on the share price")
st = fresh(); st["positions"]["AAA"] = held()
sb.run_day(st, UNI, data(103.0, JAN, {"JAN": 104.0}), "2027-01-06", vol_adj=1.0)
check("equity moves with the CONTRACT (104.0 - 102.5)", near(st["account"]["capital"]["equity"], 350_000 + 150))
st = fresh(); st["positions"]["AAA"] = held()
sb.run_day(st, UNI, data(98.5, JAN, {"JAN": 97.0}), "2027-01-06", vol_adj=1.0)
check("contract below the stop but share above it: no exit", "AAA" in st["positions"])
ev = sb.run_day(st, UNI, data(97.9, JAN, {"JAN": 98.4}), "2027-01-07", vol_adj=1.0)
x = next(x for x in ev if x["event"] == "EXIT")
net = (98.4 - 102.5) * 100 - sb.COST_PCT * 102.5 * 100
check("share below the stop: exit booked at the CONTRACT price, net of cost", near(x["pnl_inr"], net) and x["fut_exit"] == 98.4 and x["exit_price"] == 97.9 and near(st["stats"]["capital"]["pnl_inr"], net), f"({x['pnl_inr']:+.2f})")

print("C3: a position from before contracts is moved onto one, without a jump")
st = fresh(); st["positions"]["AAA"] = pos()
before = 350_000 + (105.0 - 102.0) * 100
ev = sb.run_day(st, UNI, data(105.0, JAN, {"JAN": 105.6}), "2027-01-06", vol_adj=1.0)
p = st["positions"]["AAA"]
check("CONTRACT_ASSIGNED, cash P&L carried, equity identical to the old cash mark",
      any(x["event"] == "CONTRACT_ASSIGNED" for x in ev) and near(p["carry_gross"], 300.0) and p["fut_entry"] == 105.6 and near(st["account"]["capital"]["equity"], before))
sb.run_day(st, UNI, data(106.0, JAN, {"JAN": 107.6}), "2027-01-07", vol_adj=1.0)
check("from then on it follows the contract (+2.0 on 100)", near(st["account"]["capital"]["equity"], before + 200))
st = fresh(); st["positions"]["AAA"] = pos()
sb.run_day(st, UNI, data(105.0, JAN, {}), "2027-01-06", vol_adj=1.0)
check("no contract price: stays on the share price and is retried", st["positions"]["AAA"]["contract"] is None and near(st["account"]["capital"]["equity"], before))

print("C4: roll before expiry")
st = fresh(); st["positions"]["AAA"] = held(risk_lots=3, cash_shares=10)
ev = sb.run_day(st, UNI, data(103.0, JAN, {"JAN": 104.0, "FEB": 104.9}), "2027-01-19", vol_adj=1.0)
check("6 days left: no roll", not any(x["event"] == "ROLL" for x in ev) and st["positions"]["AAA"]["contract"]["key"] == "JAN")
ev = sb.run_day(st, UNI, data(103.0, FEB, {"JAN": 104.0, "FEB": 104.9}), "2027-01-20", vol_adj=1.0)
p = st["positions"]["AAA"]; r = next((x for x in ev if x["event"] == "ROLL"), {})
leg_cost = sb.COST_PCT * 102.5 * 100
check("5 days left: old leg closed at 104.0, new opened at 104.9, cost charged", p["contract"]["key"] == "FEB" and p["fut_entry"] == 104.9 and near(p["carry_gross"], 150.0) and near(p["carry_cost"], leg_cost) and p["rolls"] == 1 and near(r["leg_net_inr"], 150.0 - leg_cost))
check("the basis between contracts creates no P&L: equity = 350000 + closed leg - its cost", near(st["account"]["capital"]["equity"], 350_000 + 150.0 - leg_cost))
check("nothing is booked as realised at a roll", st["stats"]["capital"]["pnl_inr"] == 0 and st["stats"]["signal"]["n"] == 0)
ev = sb.run_day(st, UNI, data(97.0, FEB, {"FEB": 99.0}), "2027-01-21", vol_adj=1.0)
x = next(x for x in ev if x["event"] == "EXIT")
gross = 150.0 + (99.0 - 104.9) * 100; cost = leg_cost + sb.COST_PCT * 104.9 * 100
check("exit after a roll books both legs and both costs", near(x["pnl_gross_inr"], gross) and near(x["cost_inr"], cost) and near(x["pnl_inr"], gross - cost) and x["rolls"] == 1 and near(x["ret_pct"], (gross - cost) / 10250.0 * 100))
check("risk ledger = 3 lots of it", near(st["stats"]["risk"]["pnl_inr"], 3 * (gross - cost)))
cash_net = (97.0 - 102.0) * 10 - sb.CASH_COST_PCT * 102.0 * 10
check("cash (shares) ledger ignores contracts entirely", near(st["stats"]["cash"]["pnl_inr"], cash_net), f"({st['stats']['cash']['pnl_inr']:+.2f})")

print("C5: rotation / square-off and the short shadow")
st = fresh(); st["positions"]["AAA"] = held(risk_lots=2)
out = []
sb._rotate_out(st, "AAA", "capital", 103.0, "2027-01-06", None, "BBB", True, out, prices={"JAN": 104.0})
net1 = (104.0 - 102.5) * 100 - sb.COST_PCT * 102.5 * 100
check("capital rotation books the contract P&L", near(st["stats"]["capital"]["pnl_inr"], net1) and out[0]["fut_price"] == 104.0)
sb._rotate_out(st, "AAA", "risk", 103.0, "2027-01-06", None, "BBB", True, out, prices={"JAN": 104.0})
check("risk rotation books it once per lot, not squared", near(st["stats"]["risk"]["pnl_inr"], 2 * net1))
st = fresh(); st["shorts"]["AAA"] = pos(side=-1, slot=False, contract=dict(JAN), fut_entry=102.5, fut_last=102.5, entry_notional=10250.0)
ev = sb.run_day(st, UNI, data(107.0, JAN, {"JAN": 107.5}), "2027-01-06", vol_adj=1.0)
x = next((x for x in ev if x["event"] == "EXIT" and x["book"] == "short_account"), None)
check("short stop-out: sign is right", x is not None and near(x["pnl_inr"], (102.5 - 107.5) * 100 - sb.COST_PCT * 102.5 * 100))
st = fresh(); st["positions"]["AAA"] = held()
ev = sb.run_day(st, UNI, data(97.0, JAN, {}), "2027-01-06", vol_adj=1.0)
x = next((x for x in ev if x["event"] == "EXIT"), None)
check("exit with no contract quote: booked at the last seen contract price", x is not None and x["fut_exit"] == 102.5)
st = fresh(); st["positions"]["AAA"] = held()
sb.run_day(st, UNI, {}, "2027-01-06", vol_adj=1.0)
check("no data for a name: marked at the last seen contract price", near(st["account"]["capital"]["equity"], 350_000))

print("C7: retired books take no new positions")
sb.CASH_ON = sb.RISK_ON = sb.SHORTS_ON = False
st = fresh()
sb.run_day(st, UNI, data(102.0, JAN, {"JAN": 102.5}, vol=2000.0), "2027-01-05", vol_adj=1.0)
p = st["positions"]["AAA"]
check("a long signal: capital and signal only, no shares and no risk lots", p["slot"] and p["cash_shares"] == 0 and p["risk_lots"] == 0)
st = fresh()
sb.run_day(st, UNI, data(97.0, JAN, {"JAN": 97.5}, vol=2000.0), "2027-01-05", vol_adj=1.0)
check("a short signal opens nothing", not st["shorts"] and not st["positions"])

print("C8: the capital account is separate from the signal ledger")
UP = lambda: data(102.0, JAN, {"JAN": 102.5}, vol=2000.0)          # above the 20-day high on 2x volume
st = fresh(); st["positions"]["AAA"] = held(slot=False)
ev = sb.run_day(st, UNI, UP(), "2027-01-05", vol_adj=1.0)
own = st["capital_own"].get("AAA", {})
check("signal ledger already holds the name: the capital account buys its own record", own.get("slot") is True and own.get("entry_date") == "2027-01-05"
      and st["positions"]["AAA"]["slot"] is False and st["positions"]["AAA"]["entry_date"] == "2027-01-04" and [e["book"] for e in ev if e["event"] == "ENTRY"] == ["capital"])
ev = sb.run_day(st, UNI, UP(), "2027-01-06", vol_adj=1.0)
check("it does not buy the same name twice", not [e for e in ev if e["event"] == "ENTRY"] and len(sb._capital_holdings(st)) == 1)
ev = sb.run_day(st, UNI, data(96.0, JAN, {"JAN": 96.5}), "2027-01-07", vol_adj=1.0)
books = sorted((e["book"], e["exit_reason"]) for e in ev if e["event"] == "EXIT")
check("stops: the signal record and the capital record each exit into their own ledger", [b for b, _ in books] == ["capital", "long"]
      and st["stats"]["capital"]["n"] == 1 and st["stats"]["signal"]["n"] == 1 and not st["capital_own"] and not st["positions"], f"({books})")
st = fresh()
sb.run_day(st, UNI, UP(), "2027-01-05", vol_adj=1.0)
check("a name nobody holds: one shared record, as before", st["positions"]["AAA"]["slot"] is True and not st["capital_own"])
st = fresh(); st["positions"]["AAA"] = held(slot=False); st["stats"]["capital"]["pnl_inr"] = -sb.CAPITAL_ACCOUNT + 1000
sb.run_day(st, UNI, UP(), "2027-01-05", vol_adj=1.0)
check("no margin room: nothing is bought", not st["capital_own"] and st["positions"]["AAA"]["slot"] is False)
st = fresh(); st["capital_own"]["AAA"] = held(); st["stats"]["capital"]["pnl_inr"] = -sb.CAPITAL_ACCOUNT + 1000
ev = sb.run_day(st, UNI, data(102.0, JAN, {"JAN": 102.5}), "2027-01-06", vol_adj=1.0)
check("a margin call squares off the capital account's own record", not st["capital_own"] and [e["event"] for e in ev] == ["MARGIN_SQUAREOFF"]
      and st["stats"]["capital"]["squared_off"] == 1 and st["stats"]["signal"]["n"] == 0)

print("C9: the short account")
sb.SHORTS_ON = True
DOWN = lambda: data(97.0, JAN, {"JAN": 97.5}, vol=2000.0)          # below the 20-day low on 2x volume
st = fresh()
ev = sb.run_day(st, UNI, DOWN(), "2027-01-05", vol_adj=1.0)
p = st["shorts"].get("AAA", {})
check("a short signal takes a slot, on the real contract", p.get("slot") is True and p.get("side") == -1 and p["contract"]["key"] == "JAN" and [e["book"] for e in ev] == ["short_account"])
check("the day's snapshot carries the account", st["account"]["short"]["positions"] == 1 and st["account"]["short"]["margin_used"] > 0)
ev = sb.run_day(st, UNI, data(110.0, JAN, {"JAN": 110.5}), "2027-01-06", vol_adj=1.0)
x = next((e for e in ev if e["event"] == "EXIT"), {})
want = (97.5 - 110.5) * 100 - sb.COST_PCT * 97.5 * 100
check("stop: booked in the short account at the futures prices", x.get("book") == "short_account" and near(x["pnl_inr"], want)
      and st["stats"]["short_account"]["n"] == 1 and st["stats"]["short_shadow"]["n"] == 0 and not st["shorts"])
st = fresh()
for s in ("X", "Y", "Z"):
    st["shorts"][s] = dict(held(side=-1), symbol=s)
sb.run_day(st, UNI, DOWN(), "2027-01-05", vol_adj=1.0)
check("three shorts open: the fourth is not taken", sorted(st["shorts"]) == ["X", "Y", "Z"])
st = fresh(); st["stats"]["short_account"]["pnl_inr"] = -sb.SHORT_CAPITAL + 1000
sb.run_day(st, UNI, DOWN(), "2027-01-05", vol_adj=1.0)
check("no margin room: not taken", not st["shorts"])
st = fresh(); st["shorts"]["AAA"] = held(side=-1); st["stats"]["short_account"]["pnl_inr"] = -sb.SHORT_CAPITAL + 1000
ev = sb.run_day(st, UNI, data(100.0, JAN, {"JAN": 100.5}), "2027-01-06", vol_adj=1.0)
check("equity below margin: the broker squares it off", not st["shorts"] and [e.get("exit_reason") for e in ev] == ["MARGIN_SQUAREOFF"])

try:
    import paper_trader as pt
except Exception as ex:
    pt = None
    print(f"  (paper_trader not importable here: {ex})")
if pt is not None:
    print("C6: Book A (index futures)")
    pt.TRADES_LOG = str(T / "paper.jsonl")
    BJ = {"key": "BJ", "symbol": "BANKNIFTY FUT 25 JAN 27", "expiry": "2027-01-25", "lot": 30}
    BF = {"key": "BF", "symbol": "BANKNIFTY FUT 23 FEB 27", "expiry": "2027-02-23", "lot": 30}
    q = pt.Position(instrument="BANKNIFTY", direction="LONG", entry_date="2026-12-22", entry_price=62000.0, lot_size=30, hwm=62000.0, trail_active=False, trail_stop=0.0)
    pt._assign_contract("BANKNIFTY", q, {"BANKNIFTY": BJ}, {"BJ": 63300.0}, 63000.0, "2027-01-04")
    check("assigned with the index move carried; open P&L unchanged", near(q.carry_gross, 30_000.0) and q.fut_entry == 63300.0 and near(pt.open_pnl(q, 63000.0, {"BJ": 63300.0}), 30_000.0))
    pt._roll_if_due("BANKNIFTY", q, {"BANKNIFTY": BF}, {"BJ": 63400.0, "BF": 63800.0}, "2027-01-20")
    cost = pt.ROUND_TRIP_COST_INR["BANKNIFTY"]
    check("rolled with one round-trip cost", q.contract["key"] == "BF" and near(q.carry_gross, 33_000.0) and near(q.carry_cost, cost))
    pnl, rec = pt._close_position_record("BANKNIFTY", q, "STOP_LOSS", 61000.0, "2027-01-21")
    net = pt._book_exit("BANKNIFTY", q, rec, pnl, {"BF": 61500.0})
    check("exit = carried legs + last leg - both costs; index gross kept for the counterfactual trackers", near(net, 33_000.0 + (61500.0 - 63800.0) * 30 - 2 * cost) and near(pnl, -30_000.0) and rec["spot_pnl_inr"] == pnl and rec["pnl_inr"] == net, f"({net:+.0f})")
    u = pt.Position(instrument="BANKNIFTY", direction="SHORT", entry_date="2027-01-04", entry_price=62000.0, lot_size=30, hwm=62000.0, trail_active=False, trail_stop=0.0)
    pnl, rec = pt._close_position_record("BANKNIFTY", u, "STOP_LOSS", 62500.0, "2027-01-05")
    check("a position with no contract books as before", near(pt._book_exit("BANKNIFTY", u, rec, pnl, {}), -15_000.0 - cost))
    old = {k: v for k, v in pt.asdict(u).items() if k not in ("contract", "fut_entry", "fut_last", "carry_gross", "carry_cost", "entry_notional", "rolls")}
    check("the saved state from before still loads", pt.Position(**old).contract is None)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
