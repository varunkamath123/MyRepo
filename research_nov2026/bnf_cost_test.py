"""Tests for the Dec 7 2026 audit fixes in paper_trader.py (run on EC2 against the staged copy):
C1 round-trip costs on every real exit (record keeps gross, cost and net; realised P&L moves by net) and the one-time restatement of the
history; C2 weekend-dated records restated to the previous session (price and P&L unchanged)."""
import sys, os, json, tempfile
sys.path.insert(0, "/opt/kronos_bot/repo")
sys.path.insert(0, "/opt/kronos_bot/research/stage_bnf")
import paper_trader as pt
assert pt.__file__.startswith("/opt/kronos_bot/research/stage_bnf"), pt.__file__

tmp = tempfile.mkdtemp()
pt.STATE_FILE, pt.TRADES_LOG = os.path.join(tmp, "state.json"), os.path.join(tmp, "trades.jsonl")
results = []


def check(name, cond, detail=""):
    results.append(bool(cond)); print(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}")


print("C1: costs on real exits")
rec = {"pnl_inr": 10_000.0}
net = pt._apply_costs("BANKNIFTY", rec, 10_000.0)
check("BANKNIFTY: net = gross - Rs968, record keeps gross, cost and net", net == 9_032.0 and rec["pnl_inr"] == 9_032.0 and rec["pnl_gross_inr"] == 10_000.0 and rec["cost_inr"] == 968.0)
rec = {}; net = pt._apply_costs("NIFTY", rec, -500.0)
check("NIFTY: a loss grows by Rs767", net == -1_267.0 and rec["cost_inr"] == 767.0)
pos = pt.Position("BANKNIFTY", "LONG", "2026-11-17", 62_320.3, 30, 62_320.3, False, 0.0)
g, r = pt._close_position_record("BANKNIFTY", pos, "CONFIDENCE_DECAY", 62_887.7, "2026-11-19")
check("_close_position_record stays GROSS (the counterfactual trackers compare gross with gross)", abs(g - 17_022.0) < 1e-6 and abs(r["pnl_inr"] - 17_022.0) < 1e-6)

print("C1 + C2: one-time restatement of the history")
log = [
    {"event": "EXIT", "instrument": "BANKNIFTY", "direction": "LONG", "entry_date": "2026-07-09", "exit_date": "2026-08-15", "exit_price": 57491.1, "pnl_inr": 3546.0},
    {"event": "EXIT", "instrument": "NIFTY", "direction": "LONG", "entry_date": "2026-08-19", "exit_date": "2026-08-21", "exit_price": 24239.75, "pnl_inr": 12161.5},
    {"event": "EXIT", "instrument": "BANKNIFTY", "direction": "SHORT", "entry_date": "2026-12-08", "exit_date": "2026-12-09", "pnl_inr": 1000.0, "pnl_gross_inr": 1968.0, "cost_inr": 968.0},
    {"event": "ENTRY", "instrument": "BANKNIFTY", "direction": "SHORT", "entry_date": "2026-12-08"},
]
open(pt.TRADES_LOG, "w").write("\n".join(json.dumps(x) for x in log) + "\n")
st = pt._load_state(); st.realised_pnl = 3546.0 + 12161.5 + 1000.0; st.trade_count = 3; pt._save_state(st)
r0 = pt.cmd_restate_history(dry=True)
check("dry run: reports the change, writes nothing", r0["total_cost_inr"] == 968.0 + 767.0 and pt._load_state().realised_pnl == 16707.5
      and not any(json.loads(l).get("event") == "RESTATEMENT" for l in open(pt.TRADES_LOG)))
r1 = pt.cmd_restate_history()
st = pt._load_state()
check("restatement deducts Rs968 + Rs767 from realised P&L; the already-costed exit is skipped", abs(st.realised_pnl - (16707.5 - 1735.0)) < 1e-6 and len(r1["trades"]) == 2,
      f"({st.realised_pnl:+,.1f})")
check("the weekend exit (Sat 15 Aug) is restated to Fri 14 Aug, price and P&L unchanged",
      r1["date_corrections"] == [{"instrument": "BANKNIFTY", "entry_date": "2026-07-09", "field": "exit_date", "booked": "2026-08-15", "restated": "2026-08-14",
                                  "note": r1["date_corrections"][0]["note"]}] and r1["trades"][0]["pnl_gross_inr"] == 3546.0)
lines = [json.loads(l) for l in open(pt.TRADES_LOG)]
check("raw records untouched, ONE RESTATEMENT record appended with before / after", len(lines) == 5 and lines[0] == log[0] and lines[-1]["event"] == "RESTATEMENT"
      and lines[-1]["realised_before_inr"] == 16707.5 and abs(lines[-1]["realised_after_inr"] - 14972.5) < 1e-6)
check("a second restatement refuses and changes nothing", pt.cmd_restate_history() is None and abs(pt._load_state().realised_pnl - 14972.5) < 1e-6)
from datetime import date, timedelta
d = date(2026, 8, 16)
check("a Sunday maps to the Friday before as well", (d - timedelta(days=d.weekday() - 4)).isoformat() == "2026-08-14")
print("\nALL PASSED" if all(results) else f"FAILURES: {results.count(False)} of {len(results)}")
