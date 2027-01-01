"""One-off, Jan 1 2027 (user instruction): restate the OPEN futures positions as if they had held real monthly contracts since entry, i.e. close each
expired month at a backdated price and open the next one on the roll date the live rule would have used.

- Calendar: Nov contract expiry 23 Nov (24 Nov was a holiday), Dec 29 Dec, Jan 25 Jan. Rolls on 18 Nov and 24 Dec (5 calendar days left).
- Expired Nov / Dec contract prices are not available (the broker's paid plan), so they are ESTIMATED: share close x (1 + the January contract's premium that day,
  scaled by days to expiry). January prices are the contract's actual daily closes (moved to the book's fill time on an entry day).
- Costs: one round trip per closed leg (0.10% stock futures; Book A's fixed rupee figure).
- Closed trades are not restated. The shares (cash) ledger has no expiry and is not touched.

Dry run by default; --apply writes the state files and appends one CONTRACT_RESTATEMENT record per position (with the position as it was).
Run on EC2, outside the 14:55 and 15:25 runs:  cd /opt/kronos_bot/repo && python futures_v2/review/restate_contracts.py [--apply]"""
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import futures_contracts as fc
import paper_trader as pt
import stock_book as sb

NOV, DEC, JAN = "2026-11-23", "2026-12-29", "2027-01-25"
ROLL_ON = {NOV: "2026-11-18", DEC: "2026-12-24"}
MONTH = {NOV: "Nov", DEC: "Dec", JAN: "Jan"}
INDEX_KEY = {"BANKNIFTY": "NSE_INDEX|Nifty Bank", "NIFTY": "NSE_INDEX|Nifty 50"}
APPLY = "--apply" in sys.argv
STAMP = date.today().isoformat()


def days(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def closes(key):
    df = sb.load_daily(key, bars=60)
    return {str(d.date()): float(c) for d, c in zip(df["datetime"], df["close"])}


def price(exp, d, S, J, fill=None):
    """Price on date d of the contract expiring `exp`. `fill` is the book's own 15:25 price on an entry day (instead of the day's close)."""
    s = fill if fill is not None else S[d]
    if exp == JAN:
        return J[d] * s / S[d]
    return s * (1 + (J[d] / S[d] - 1) * days(d, exp) / days(d, JAN))


def legs_for(entry_date, fill, S, J):
    """(closed legs [(month, opened, open_px, closed, close_px)], (opened, px) of the January leg)."""
    exp = next(e for e in (NOV, DEC, JAN) if days(entry_date, e) > fc.ROLL_DAYS)
    d, px, done = entry_date, price(exp, entry_date, S, J, fill), []
    while exp != JAN:
        r = ROLL_ON[exp]
        done.append((MONTH[exp], d, px, r, price(exp, r, S, J)))
        exp = DEC if exp == NOV else JAN
        d, px = r, price(exp, r, S, J)
    return done, (d, px)


def restate(p, side, S, J, jan, lot_key, leg_cost):
    """Changes the position dict in place; returns the closed legs."""
    lot = p[lot_key]
    done, (_, px) = legs_for(p["entry_date"], p["entry_price"], S, J)
    p.update(entry_notional=(done[0][2] if done else px) * lot, carry_gross=sum(side * (c - o) * lot for _, _, o, _, c in done),
             carry_cost=sum(leg_cost(o, lot) for _, _, o, _, _ in done), rolls=len(done), contract=dict(jan), fut_entry=px, fut_last=px)
    p[lot_key] = jan["lot"]
    return done


def leg_text(done):
    return "  ".join(f"{m} {o:,.1f}->{c:,.1f} ({opened[5:]}..{shut[5:]})" for m, opened, o, shut, c in done) or "-"


def main():
    st = sb._load_state(); uni = {u["symbol"]: u for u in sb._load_universe()}; book_a = pt._load_state()
    names = sorted(set(st["positions"]) | set(st["shorts"]))
    chain = fc.chains(fc.load_master(), names + list(book_a.positions))
    jan = {s: next(c for c in chain[s] if c["expiry"] == JAN) for s in chain}
    quotes = sb.load_quotes([uni[s]["key"] for s in names])
    now_fut = fc.quotes([c["key"] for c in jan.values()])
    records, cap = [], [0.0, 0.0, 0.0]          # capital account: share-priced open P&L, restated booked, restated open leg

    print(f"{'APPLY' if APPLY else 'DRY RUN'}: restating open futures positions (expired-month prices are estimates)")
    for bname, book, side in (("long", st["positions"], 1), ("short_shadow", st["shorts"], -1)):
        for s, p in book.items():
            if p.get("contract"):
                print(f"  {s} already holds a contract: left alone"); continue
            before = dict(p); cash = quotes[uni[s]["key"]]["px"]
            done = restate(p, side, closes(uni[s]["key"]), closes(jan[s]["key"]), jan[s], "lot", lambda o, lot: sb.COST_PCT * o * lot)
            booked = p["carry_gross"] - p["carry_cost"]
            leg = side * (now_fut.get(jan[s]["key"], p["fut_entry"]) - p["fut_entry"]) * p["lot"]
            was = side * (cash - before["entry_price"]) * before["lot"]
            capital = bool(p.get("slot")) and side == 1
            if capital:
                cap[0] += was; cap[1] += booked; cap[2] += leg
            print(f"  {bname[:5]:<6}{s:<11}{'CAPITAL' if capital else '':<8}in {before['entry_date'][5:]}  {leg_text(done):<78} booked {booked:>+9,.0f} | Jan from {p['fut_entry']:>9,.1f} open {leg:>+9,.0f} "
                  f"| total {booked + leg:>+9,.0f} vs share-priced {was:>+9,.0f}" + (f" | lot {before['lot']}->{p['lot']}" if p["lot"] != before["lot"] else ""))
            records.append((sb.TRADES_LOG, {"event": "CONTRACT_RESTATEMENT", "book": bname, "symbol": s, "date": STAMP, "estimated_expired_prices": True,
                                            "legs": done, "booked_net_inr": booked, "before": before}))
    for inst, pos in book_a.positions.items():
        if pos.contract:
            print(f"  Book A {inst} already holds a contract: left alone"); continue
        p = asdict(pos); before = dict(p); side = 1 if pos.direction == "LONG" else -1
        done = restate(p, side, closes(INDEX_KEY[inst]), closes(jan[inst]["key"]), jan[inst], "lot_size", lambda o, lot: pt.ROUND_TRIP_COST_INR[inst])
        pt._adopt(pos, p)
        booked = p["carry_gross"] - p["carry_cost"]; leg = side * (now_fut[jan[inst]["key"]] - p["fut_entry"]) * p["lot_size"]
        print(f"  Book A {inst} {pos.direction}  in {pos.entry_date[5:]}  {leg_text(done)}  booked {booked:+,.0f} | Jan from {p['fut_entry']:,.1f} open {leg:+,.0f}")
        records.append((pt.TRADES_LOG, {"event": "CONTRACT_RESTATEMENT", "instrument": inst, "date": STAMP, "estimated_expired_prices": True,
                                        "legs": done, "booked_net_inr": booked, "before": before}))

    realised = st["stats"]["capital"]["pnl_inr"]
    print(f"\nCAPITAL account: closed trades {realised:+,.0f} | booked at rolls {cap[1]:+,.0f} | open (Jan legs) {cap[2]:+,.0f} | equity {sb.CAPITAL_ACCOUNT + realised + cap[1] + cap[2]:,.0f}"
          f"   (share-priced it was {sb.CAPITAL_ACCOUNT + realised + cap[0]:,.0f})")
    if not APPLY:
        print("dry run: nothing written"); return
    sb._save_state(st); pt._save_state(book_a)
    for path, rec in records:
        if path == sb.TRADES_LOG:
            sb._append(path, rec)
        else:
            pt._log_trade(rec)
    print(f"written: {len(records)} positions restated")


if __name__ == "__main__":
    main()
