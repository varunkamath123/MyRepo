"""Futures Game, book-signal mode (declared Dec 1 2026 BEFORE the run; paper experiment, not advice).
Claude's pick = the stock book's own signal of the day.  After the 15:25 IST run, take the book's long ENTRY events of that date (the signal ledger: close above the prior 20-session high on >= 1.5x volume, the only entry rule with a
measured edge, entered on the breakout day as in the tests), and choose the one whose NEXT-MONTH FUTURE has the lowest premium over the cash price (least carry drag; the book's volume rank was tested and does not identify winners:
the strongest-volume signal each day averaged +0.8% against +3.4% for the others).  The pick is a stock-future position entered at the contract's last price at or before 15:14 IST that day (the book's own convention: the 15:25 run
trades on the 15:14 price, and stocks do not move in the 15:15-15:28 closing window, so no information after 15:14 is used).  If the book has no signal that day, the existing pending pick stands.
  python futures_v2/review/pick_from_book.py [--date YYYY-MM-DD]            dry run: show what the rule would pick
  python futures_v2/review/pick_from_book.py --apply                          cancel the pending Claude pick and declare the book-signal pick (cron, 15:36 IST on Dec 1)"""
import argparse, gzip, json, os, subprocess, sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import requests
import stock_book as sb

IST = timezone(timedelta(hours=5, minutes=30))
ap = argparse.ArgumentParser(); ap.add_argument("--date", default=datetime.now(IST).date().isoformat()); ap.add_argument("--apply", action="store_true")
a = ap.parse_args()
ent = [json.loads(l) for l in sb.TRADES_LOG.read_text().splitlines() if l.strip()] if sb.TRADES_LOG.exists() else []
sig = [e for e in ent if e.get("event") == "ENTRY" and e.get("book") == "long" and e.get("entry_date") == a.date]
if not sig:
    print(f"{a.date}: the book took no long signal; the existing pending pick stands"); sys.exit(0)
uni = {u["symbol"]: u for u in sb._load_universe()}
M = json.loads(gzip.decompress(requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=90).content))
today = datetime.now(IST).date(); fut = {}
for x in M:
    if x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT" and x.get("underlying_symbol") in {e["symbol"] for e in sig}:
        exp = datetime.fromtimestamp(x["expiry"] / 1000, IST).date()
        if exp >= today: fut.setdefault(x["underlying_symbol"], []).append((exp, x["instrument_key"], x["trading_symbol"]))
for k in fut: fut[k].sort()
q = sb.load_quotes([uni[e["symbol"]]["key"] for e in sig if e["symbol"] in uni] + [fut[s][1][1] for s in fut if len(fut[s]) > 1])
rows = []
for e in sig:
    s = e["symbol"]
    if s not in fut or len(fut[s]) < 2 or uni.get(s) is None: continue
    sp, fq = q.get(uni[s]["key"]), q.get(fut[s][1][1])
    if sp and fq and fq["px"] > 0: rows.append((((fq["px"] / sp["px"]) - 1) * 100, s, e["volx"], fut[s][1][2], e["slot"], e.get("risk_lots", 0)))
rows.sort()
print(f"{a.date}: {len(sig)} long signals taken by the book; {len(rows)} with a quoted next-month future, ranked by the Jan-future premium (lowest first):")
for p, s, v, c, slot, rl in rows: print(f"   {s:<12} premium {p:+.2f}%   volx {v:.2f}   {c}   capital slot {slot}   risk lots {rl}")
if not rows:
    print("none usable; the existing pending pick stands"); sys.exit(0)
pick = rows[0][1]; print(f"\nBOOK-SIGNAL PICK: {pick}")
if a.apply:
    py = sys.executable; tr = str(Path(__file__).with_name("pick_tracker.py")); s = json.loads(Path(os.environ.get("PICK_STATE", "/opt/kronos_bot/data/picks/picks_state.json")).read_text())
    pend = [p for p in s["picks"] if p["owner"] == "claude" and p["status"] == "pending"]
    for p in pend:
        subprocess.run([py, tr, "--exit", p["id"], "--reason", f"replaced by the book-signal pick {pick} (rule declared Dec 1 before the run)"], check=True)
    subprocess.run([py, tr, "--add", "claude", pick, "--futures", "--month", "next", "--entry-date", a.date,
                    "--note", f"book-signal mode: the book's own {a.date} long signal with the lowest Jan-future premium; entry at the contract's 15:14 price; low conviction; not advice"], check=True)
