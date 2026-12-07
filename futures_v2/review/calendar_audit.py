"""Audit C2 (Dec 7 2026): every date stamped in the futures ledgers must be an NSE trading session.

The calendar comes from the exchange's own record, not from weekday logic. A day counts as a trading session if Upstox has a NIFTY 50
daily candle for it. Weekend special sessions (e.g. Muhurat) are kept, so they are not mis-flagged.
Every string field whose name contains "date" in every record of the four ledgers is checked: Book A trades, Book B trades, the Book B
signal log and the account snapshots.
A Book A record that a RESTATEMENT record corrects is reported as restated, not as open.

Run on EC2:  cd /opt/kronos_bot/repo && python futures_v2/review/calendar_audit.py"""
import sys, json, re
from pathlib import Path
from datetime import datetime, timedelta
from urllib.parse import quote
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import requests
import pandas as pd
import stock_book as sb

ROOT = Path(__file__).resolve().parents[2]
LEDGERS = ["paper_trades.jsonl", "stock_trades.jsonl", "stock_signals.jsonl", "stock_account.jsonl"]
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def nse_sessions(frm: str, to: str) -> set:
    """Dates with a NIFTY 50 daily candle (Upstox), weekend special sessions included."""
    r = requests.get(f"{sb._BASE}/historical-candle/{quote('NSE_INDEX|Nifty 50', safe='')}/day/{to}/{frm}", headers=sb._headers(), timeout=20)
    r.raise_for_status()
    return {pd.Timestamp(c[0]).strftime("%Y-%m-%d") for c in r.json()["data"]["candles"]}


def main():
    rows, restated = [], set()
    for f in LEDGERS:
        p = ROOT / f
        if not p.exists():
            print(f"  (missing: {f})"); continue
        for i, line in enumerate(open(p), 1):
            rec = json.loads(line)
            if rec.get("event") == "RESTATEMENT":
                for c in rec.get("date_corrections", []):
                    restated.add((f, c["instrument"], c["entry_date"], c["field"], c["booked"]))
            for k, v in rec.items():
                if "date" in k.lower() and isinstance(v, str) and ISO.match(v):
                    rows.append((f, i, rec.get("event") or "-", rec.get("instrument") or rec.get("symbol") or "-", rec.get("entry_date", ""), k, v))
    if not rows:
        print("no dated records"); return
    first = min(r[6] for r in rows)
    frm = (datetime.strptime(first, "%Y-%m-%d") - timedelta(days=5)).strftime("%Y-%m-%d")
    to = datetime.now(sb.IST).strftime("%Y-%m-%d")
    sessions = nse_sessions(frm, to)
    today = to
    print(f"NSE sessions {frm} .. {to} from the NIFTY 50 daily candles: {len(sessions)}  "
          f"(weekend special sessions: {sorted(d for d in sessions if pd.Timestamp(d).dayofweek >= 5) or 'none'})")
    bad, open_bad = [], []
    for f, i, ev, name, ed, k, v in rows:
        if v in sessions or (v == today and pd.Timestamp(v).dayofweek < 5):     # today's candle can lag the close
            continue
        key = (f, name, ed, k, v)
        status = "RESTATED (RESTATEMENT record)" if key in restated else "OPEN"
        bad.append((f, i, ev, name, k, v, pd.Timestamp(v).day_name(), status))
        if status == "OPEN":
            open_bad.append(bad[-1])
    per_file = {f: sum(1 for r in rows if r[0] == f) for f in LEDGERS}
    print("dated fields checked: " + ", ".join(f"{f} {n}" for f, n in per_file.items()) + f"  (total {len(rows)})")
    if not bad:
        print("RESULT: every date is an NSE session.")
        return
    print(f"\nrecords stamped on a non-session day: {len(bad)}")
    for f, i, ev, name, k, v, dn, status in bad:
        print(f"  {f}:{i}  {ev:<10} {name:<10} {k}={v} ({dn})  -> {status}")
    print(f"\nRESULT: {len(bad)} non-session date(s), {len(open_bad)} still open." + ("  PASS (all restated)" if not open_bad else "  FAIL"))


if __name__ == "__main__":
    main()
