"""Paper tracker for discretionary picks (Claude's vs the user's), under the book's own rules so the comparison measures the PICK, not the exit.  Nothing here is investment advice; it is a paper experiment.
Each pick is declared and timestamped (state file, git journal); the ENTRY is the 15:14 price (the book's convention: last continuous price before the closing auction) of the first session on or after the declaration
(a pick declared before 15:00 IST on a weekday enters that day, otherwise the next weekday); EXITS are the live long rules judged on closes: initial stop at entry - 2 ATR, trail at highest close - 4 ATR (ATR14 incl. the day's range).
The report compares each pick with NIFTY over the same period and with the stock book's rule-based positions entered on/after the same date.  Costs: 0.10% round trip is shown separately.
Usage (EC2, cd /opt/kronos_bot/repo):
  python futures_v2/review/pick_tracker.py --add claude RELIANCE --note "..."     declare a pick (owner: claude | user)
  python futures_v2/review/pick_tracker.py --update --report                      mark everything (cron, 16:40 IST on weekdays)
  python futures_v2/review/pick_tracker.py --report                               just print"""
import argparse, json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2])); sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "intraday"))
import numpy as np
import pandas as pd
import stock_book as sb
import common as C
from brokers.upstox_data import load_daily_ohlcv, get_ltp

IST = timezone(timedelta(hours=5, minutes=30))
STATE = Path("/opt/kronos_bot/data/picks/picks_state.json")
COST = 0.0025          # the picks are CASH trades: delivery round trip (STT both ways, stamp duty, exchange / DP charges)


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else {"picks": []}


def universe():
    """NIFTY 100 symbol -> {symbol, key}; the NIFTY 50 book universe is a subset."""
    rows = json.loads((Path(__file__).with_name("nifty100_universe.json")).read_text())
    return {u["symbol"]: u for u in rows}


def save(s):
    STATE.parent.mkdir(parents=True, exist_ok=True); STATE.write_text(json.dumps(s, indent=2))


def next_weekday(d):
    d += timedelta(days=1)
    while d.weekday() >= 5: d += timedelta(days=1)
    return d


def entry_after(now):
    d = now.date()
    if d.weekday() < 5 and (now.hour, now.minute) < (15, 0):
        return d
    return next_weekday(d)


def day_candles(key, d):
    """1-minute candles of one session (history for past days, the intraday feed for today)."""
    today = datetime.now(IST).date()
    df = C.candles_intraday(key, "minutes", 1) if d == today else C.candles_range(key, "minutes", 1, d, d)
    return df[df["ts"].dt.date == d] if len(df) else df


def add(owner, symbol, note):
    s = load(); uni = universe()
    if symbol not in uni: sys.exit(f"{symbol} is not in the NIFTY 100 universe file")
    now = datetime.now(IST)
    pid = f"{owner}-{sum(1 for p in s['picks'] if p['owner'] == owner) + 1}"
    s["picks"].append({"id": pid, "owner": owner, "symbol": symbol, "declared": now.strftime("%Y-%m-%d %H:%M IST"), "entry_on_or_after": entry_after(now).isoformat(), "note": note,
                       "status": "pending", "entry_date": None, "entry_price": None, "atr": None, "hwm": None, "last_close": None, "last_date": None, "exit_date": None, "exit_price": None, "exit_reason": None})
    save(s); print(f"declared {pid}: {symbol} at {now:%Y-%m-%d %H:%M} IST; entry = the 15:14 price on/after {entry_after(now)}")


def update():
    s = load(); uni = universe(); today = datetime.now(IST); tdate = today.date(); after_close = (today.hour, today.minute) >= (15, 35)
    for p in s["picks"]:
        key = uni[p["symbol"]]["key"]
        if p["status"] == "pending":
            d = datetime.fromisoformat(p["entry_on_or_after"]).date()
            while d <= tdate:
                if d == tdate and not after_close:
                    break                                                   # today's session is not finished
                m = day_candles(key, d)
                mm = (m["ts"].dt.hour * 60 + m["ts"].dt.minute) if len(m) else None
                if len(m) and ((mm <= 15 * 60 + 14) & (mm >= 15 * 60)).any():        # the last trade at or before 15:14 (thin names may not print in that exact minute)
                    ep = float(m[(mm <= 15 * 60 + 14)]["c"].iloc[-1]); hi, lo = float(m["h"].max()), float(m["l"].min())
                    df = sb.load_daily(key, bars=120); df = df[df["datetime"].dt.normalize() < pd.Timestamp(d)]
                    p.update(status="open", entry_date=d.isoformat(), entry_price=ep, atr=float(sb._atr_now(df, ep, hi, lo)), hwm=ep, last_close=ep, last_date=d.isoformat())
                    print(f"{p['id']} {p['symbol']}: entered {d} at {ep:,.2f} (ATR {p['atr']:.2f}, stop {ep - 2 * p['atr']:,.2f})")
                    break
                d = next_weekday(d)                                         # holiday or no data: try the next weekday
        if p["status"] == "open":
            df = sb.load_daily(key, bars=120)                               # completed sessions through yesterday
            if after_close and df["datetime"].iloc[-1].normalize() < pd.Timestamp(tdate) and tdate.isoformat() > p["entry_date"]:
                q = sb.load_quotes([key])[key]
                df = pd.concat([df, pd.DataFrame([{"datetime": pd.Timestamp(tdate), "open": q["px"], "high": q["high"] or q["px"], "low": q["low"] or q["px"], "close": q["px"], "volume": q["vol"]}])], ignore_index=True)
            ed = pd.Timestamp(p["entry_date"])
            for i in range(len(df)):
                dt = df["datetime"].iloc[i].normalize()
                if dt <= ed or dt.date().isoformat() <= p["last_date"]:
                    continue
                c = float(df["close"].iloc[i]); p["hwm"] = max(p["hwm"], c); p["last_close"] = c; p["last_date"] = dt.date().isoformat()
                atr = float(sb._atr(df.iloc[:i + 1]))
                reason = "STOP_LOSS" if c <= p["entry_price"] - 2 * p["atr"] else ("TRAIL_EXIT" if c < p["hwm"] - 4 * atr else None)
                if reason:
                    p.update(status="closed", exit_date=p["last_date"], exit_price=c, exit_reason=reason); print(f"{p['id']} {p['symbol']}: {reason} at {c:,.2f} on {p['last_date']}"); break
    save(s)


def report():
    s = load()
    if not s["picks"]: print("no picks declared"); return
    nd = load_daily_ohlcv("NIFTY", bars=80); nd = nd[nd["datetime"].dt.dayofweek < 5]; ncl = pd.Series(nd["close"].values, index=nd["datetime"].dt.normalize())
    try: npx = float(get_ltp("NIFTY"))
    except Exception: npx = float(ncl.iloc[-1])
    st_ = sb._load_state(); print(f"PICK TRACKER   {datetime.now(IST):%Y-%m-%d %H:%M IST}   NIFTY {npx:,.1f}\n")
    print(f"  {'id':<10}{'stock':<11}{'declared':<22}{'status':<9}{'entry':<12}{'entry px':>10}{'last':>10}{'ret%':>8}{'net%':>8}{'NIFTY%':>8}{'vs NIFTY':>9}{'peak%':>7}  exit / note")
    for p in s["picks"]:
        if p["status"] == "pending":
            print(f"  {p['id']:<10}{p['symbol']:<11}{p['declared']:<22}{'pending':<9}{'on/after ' + p['entry_on_or_after']:<12}  waiting for the 15:14 entry price"); continue
        if p["entry_price"] is None:
            print(f"  {p['id']:<10}{p['symbol']:<11}{p['declared']:<22}{p['status']:<9}  {(p['exit_reason'] or '')[:80]}"); continue
        last = p["exit_price"] if p["status"] == "closed" else p["last_close"]; r = (last / p["entry_price"] - 1) * 100
        base = ncl[ncl.index <= pd.Timestamp(p["entry_date"])]
        nr = (((float(ncl.iloc[-1]) if p["status"] == "closed" else npx) / float(base.iloc[-1])) - 1) * 100 if len(base) else float("nan")
        print(f"  {p['id']:<10}{p['symbol']:<11}{p['declared']:<22}{p['status']:<9}{p['entry_date']:<12}{p['entry_price']:>10,.2f}{last:>10,.2f}{r:>+8.2f}{r - COST * 100:>+8.2f}{nr:>+8.2f}{r - nr:>+9.2f}{(p['hwm'] / p['entry_price'] - 1) * 100:>+7.1f}  "
              f"{(p['exit_reason'] + ' ' + p['exit_date']) if p['status'] == 'closed' else p['note'][:60]}")
    eds = [p["entry_date"] for p in s["picks"] if p["entry_date"]]
    if eds:
        e0 = min(eds); rb = [(sym, pos) for sym, pos in st_["positions"].items() if pos["entry_date"] >= e0]
        if rb: print(f"\n  rule-based book entries on/after {e0}: {len(rb)} positions, " + ", ".join(f"{sym} ({pos['entry_date']})" for sym, pos in rb))
        else: print(f"\n  rule-based book: no entries on/after {e0} yet")


def exit_pick(pid, reason):
    """A DECLARED discretionary exit at the live price (or the last price when the market is closed), timestamped.  Automatic stop / trail exits still run daily."""
    s = load(); uni = universe(); p = next((x for x in s["picks"] if x["id"] == pid), None)
    if p is None: sys.exit(f"no pick {pid}")
    now = datetime.now(IST)
    if p["status"] == "pending":
        p.update(status="cancelled", exit_date=now.date().isoformat(), exit_reason=f"CANCELLED before entry {now:%H:%M} IST: {reason}"); print(f"{pid} {p['symbol']}: cancelled before entry ({reason})")
    elif p["status"] == "open":
        key = uni[p["symbol"]]["key"]; px = float(sb.load_quotes([key])[key]["px"])
        p.update(status="closed", exit_date=now.date().isoformat(), exit_price=px, exit_reason=f"DISCRETIONARY {now:%H:%M} IST: {reason}")
        print(f"{pid} {p['symbol']}: EXITED at {px:,.2f} on {now:%Y-%m-%d %H:%M} IST ({(px / p['entry_price'] - 1) * 100:+.2f}% from the {p['entry_price']:,.2f} entry): {reason}")
    else:
        print(f"{pid} is already {p['status']}")
    save(s)


def self_report(owner, symbol, entry_px, last_px, entry_date, last_date, note):
    s = load(); pid = f"{owner}-{sum(1 for p in s['picks'] if p['owner'] == owner) + 1}"
    s["picks"].append({"id": pid, "owner": owner, "symbol": symbol, "declared": "self-reported", "entry_on_or_after": entry_date, "note": note, "status": "self", "entry_date": entry_date, "entry_price": float(entry_px),
                       "atr": None, "hwm": max(float(entry_px), float(last_px)), "last_close": float(last_px), "last_date": last_date, "exit_date": None, "exit_price": None, "exit_reason": None})
    save(s); print(f"recorded self-reported {pid}: {symbol} {entry_date} @ {entry_px} -> {last_date} @ {last_px}")


def final(as_of):
    """The December scoreboard: every pick marked at the close of `as_of` (or its exit), net of 0.10%, against NIFTY over the same dates."""
    s = load(); uni = universe(); now = datetime.now(IST); asof = pd.Timestamp(as_of); after_close = (now.hour, now.minute) >= (15, 35)
    nd = load_daily_ohlcv("NIFTY", bars=120); nd = nd[nd["datetime"].dt.dayofweek < 5]; ncl = pd.Series(nd["close"].values, index=nd["datetime"].dt.normalize())
    if after_close and pd.Timestamp(now.date()) not in ncl.index:
        try: ncl.loc[pd.Timestamp(now.date())] = float(get_ltp("NIFTY"))
        except Exception: pass
    rows = []
    for p in s["picks"]:
        if p["entry_price"] is None:
            rows.append((p, None)); continue
        if p["status"] in ("self",):
            last, ld = p["last_close"], p["last_date"]
        elif p["status"] == "closed":
            last, ld = p["exit_price"], p["exit_date"]
        else:
            key = uni[p["symbol"]]["key"]; df = sb.load_daily(key, bars=120)
            if after_close and df["datetime"].iloc[-1].normalize() < pd.Timestamp(now.date()):
                q = sb.load_quotes([key])[key]; df = pd.concat([df, pd.DataFrame([{"datetime": pd.Timestamp(now.date()), "close": q["px"]}])], ignore_index=True)
            df = df[df["datetime"].dt.normalize() <= asof]
            if df.empty or df["datetime"].iloc[-1].normalize() < pd.Timestamp(p["entry_date"]): rows.append((p, None)); continue
            last, ld = float(df["close"].iloc[-1]), df["datetime"].iloc[-1].date().isoformat()
        b = ncl[ncl.index <= pd.Timestamp(p["entry_date"])]; e = ncl[ncl.index <= pd.Timestamp(ld)]
        nr = (float(e.iloc[-1]) / float(b.iloc[-1]) - 1) * 100 if len(b) and len(e) else float("nan")
        r = (last / p["entry_price"] - 1) * 100
        rows.append((p, dict(last=last, ld=ld, ret=r, net=r - COST * 100, nr=nr, vs=r - COST * 100 - nr)))
    print(f"FUTURES GAME SCOREBOARD   as of {as_of} (marked at the last close on or before it, or at the exit)   {now:%Y-%m-%d %H:%M IST}\n")
    print(f"  {'id':<10}{'stock':<12}{'status':<10}{'entry':<12}{'entry px':>10} {'to':<11}{'last/exit':>11}{'gross%':>8}{'net%':>8}{'NIFTY%':>8}{'net vs NIFTY':>13}  how it ended")
    ranked = sorted([x for x in rows if x[1]], key=lambda x: -x[1]["net"])
    for p, m in ranked:
        print(f"  {p['id']:<10}{p['symbol']:<12}{p['status']:<10}{p['entry_date']:<12}{p['entry_price']:>10,.2f} {m['ld']:<11}{m['last']:>11,.2f}{m['ret']:>+8.2f}{m['net']:>+8.2f}{m['nr']:>+8.2f}{m['vs']:>+13.2f}  {(p['exit_reason'] or 'open, marked to market')[:60]}")
    for p, m in rows:
        if not m: print(f"  {p['id']:<10}{p['symbol']:<12}{p['status']:<10}no entry yet / cancelled")
    by = {}
    for p, m in ranked: by.setdefault(p["owner"], []).append(m["net"])
    tot = {o: (float(np.prod([1 + x / 100 for x in v])) - 1) * 100 for o, v in by.items()}
    if tot:
        print("\n  OWNER TOTALS (that owner's picks compounded in order, flat in between; net of costs): " + "   ".join(f"{o}: {v:+.2f}% ({len(by[o])} pick{'s' if len(by[o]) > 1 else ''})" for o, v in sorted(tot.items(), key=lambda kv: -kv[1])))
    if len(tot) >= 2:
        o = sorted(tot.items(), key=lambda kv: -kv[1]); print(f"  LEADER on net return: {o[0][0]} by {o[0][1] - o[1][1]:+.2f} points over {o[1][0]}")
    print("  Reminder: one pair of picks is a coin flip; read nothing into it beyond the numbers until there are ~30 each.")


ap = argparse.ArgumentParser()
ap.add_argument("--add", nargs=2, metavar=("OWNER", "SYMBOL")); ap.add_argument("--note", default="")
ap.add_argument("--update", action="store_true"); ap.add_argument("--report", action="store_true")
ap.add_argument("--exit", metavar="ID"); ap.add_argument("--reason", default="")
ap.add_argument("--final", action="store_true"); ap.add_argument("--as-of", default="2026-12-31")
ap.add_argument("--self-report", nargs=4, metavar=("OWNER", "SYMBOL", "ENTRY_PRICE", "LAST_PRICE")); ap.add_argument("--entry-date"); ap.add_argument("--last-date")
a = ap.parse_args()
if a.add: add(a.add[0].lower(), a.add[1].upper(), a.note)
if a.self_report: self_report(a.self_report[0].lower(), a.self_report[1].upper(), a.self_report[2], a.self_report[3], a.entry_date, a.last_date, a.note)
if a.update: update()
if a.exit: exit_pick(a.exit, a.reason)
if a.final: final(a.as_of)
if a.report or not (a.add or a.update or a.exit or a.final or a.self_report): report()
