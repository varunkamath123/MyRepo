"""Jan 1 2027 (user instruction): close out the retired books: the shares (cash) ledger, the Rs30L risk ledger, the paper shorts and Book A (BANKNIFTY forecast).
Dry run by default; --apply writes. Prints, for each short, its exit levels and the margin it would have needed.
Run on EC2, outside the 14:55 and 15:25 runs:  cd /opt/kronos_bot/repo && python futures_v2/review/retire_books.py [--apply]"""
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import futures_contracts as fc
import paper_trader as pt
import stock_book as sb

APPLY = "--apply" in sys.argv
TODAY = date.today().isoformat()
WHY = "book retired on the user's instruction"


def main():
    st = sb._load_state(); uni = {u["symbol"]: u for u in sb._load_universe()}; book_a = pt._load_state()
    if APPLY and st["stats"]["short_shadow"].get("user_closed"):
        sys.exit("already applied on 1 Jan 2027; st['shorts'] now belongs to the short account")
    names = sorted(set(st["shorts"]) | {s for s, p in st["positions"].items() if p.get("cash_shares") or p.get("risk_lots")})
    q = sb.load_quotes([uni[s]["key"] for s in names]) if names else {}
    held = [p["contract"]["key"] for p in list(st["positions"].values()) + list(st["shorts"].values()) if p.get("contract")]
    held += [p.contract["key"] for p in book_a.positions.values() if p.contract]
    fq = fc.quotes(held) if held else {}
    nifty = sb.load_regime()["nifty"]
    rates = sb.load_margin_rates({s: {"px": q[uni[s]["key"]]["px"], "new": p["contract"], "fut": fq} for s, p in st["shorts"].items()})
    print("APPLY" if APPLY else "DRY RUN: nothing written")

    print("\nPAPER SHORTS (exit on the first of: share 2 ATR above entry, share above its 10-day high, 30th session)")
    print(f"  {'symbol':<12}{'entered':<9}{'session':>8}{'share entry':>12}{'share now':>11}{'stop':>10}{'10d high':>10}{'net Rs':>10}{'net %':>8}{'margin in':>11}")
    tot_net = tot_in = tot_now = tot_notional = 0.0
    for s, p in list(st["shorts"].items()):
        pos = sb.StockPos(**p); px = q[uni[s]["key"]]["px"]; df = sb.load_daily(uni[s]["key"], bars=60)
        stop = pos.entry_price + sb.STOP_ATR * pos.atr; hi10 = float(df["high"].tail(sb.CHANNEL_OUT).max())
        sess = int((df["datetime"].dt.normalize() > pd.Timestamp(pos.entry_date)).sum()) + 1
        fpx = fc.price_of(p, fq, px); rate = rates.get(s, sb.MARGIN_RATE)
        gross, cost, net = fc.close_out(p, fpx, -1, sb.COST_PCT * fc.leg_entry(p) * p["lot"])
        ret = net / fc.notional(p) * 100
        m_in = rate * fc.notional(p); tot_in += m_in; tot_now += rate * fpx * p["lot"]; tot_notional += fc.notional(p); tot_net += net
        print(f"  {s:<12}{pos.entry_date[5:]:<9}{sess:>5}/30{pos.entry_price:>12,.1f}{px:>11,.1f}{stop:>10,.1f}{hi10:>10,.1f}{net:>+10,.0f}{ret:>+8.2f}{m_in:>11,.0f}")
        if not APPLY:
            continue
        nret = (nifty / pos.nifty_entry - 1) * 100 if pos.nifty_entry else None
        hedged = ret + nret - sb.HEDGE_COST_PCT * 100 if nret is not None else None
        a = st["stats"]["short_shadow"]
        a["n"] += 1; a["wins"] += 1 if net > 0 else 0; a["pnl_inr"] += net; a["cost_inr"] += cost; a["sum_ret_pct"] += ret
        a["sum_hedged_pct"] += hedged or 0.0; a["user_closed"] = a.get("user_closed", 0) + 1
        sb._append(sb.TRADES_LOG, {"event": "EXIT", "book": "short_shadow", "symbol": s, "direction": "SHORT", "entry_date": pos.entry_date, "entry_price": pos.entry_price,
                                   "exit_date": TODAY, "exit_price": px, "exit_reason": "USER_CLOSE", "lot": p["lot"], "slot": False, "pnl_gross_inr": gross, "cost_inr": cost, "pnl_inr": net,
                                   "ret_pct": ret, "nifty_entry": pos.nifty_entry, "nifty_exit": nifty, "nifty_ret_pct": nret, "hedged_ret_pct": hedged,
                                   "contract": p["contract"]["symbol"], "fut_entry": p["fut_entry"], "fut_exit": fpx, "rolls": p["rolls"], "note": WHY})
        del st["shorts"][s]
    print(f"  total: {tot_net:+,.0f} net | notional at entry Rs{tot_notional:,.0f} | margin a broker would have asked at entry Rs{tot_in:,.0f} (now Rs{tot_now:,.0f}) | net on that margin {tot_net / tot_in * 100 if tot_in else 0:+.1f}%")

    events = []
    for ledger, field in (("cash", "cash_shares"), ("risk", "risk_lots")):
        for s, p in list(st["positions"].items()):
            if p.get(field) and APPLY:
                sb._rotate_out(st, s, ledger, q[uni[s]["key"]]["px"], TODAY, nifty, WHY, True, events, event="USER_CLOSE", prices=fq)
            elif p.get(field):
                print(f"  would close {ledger}: {s}")
    for e in events:
        print(f"closed {e['book']:<5}{e['symbol']:<12}net Rs{e['pnl_ledger_inr']:+,.0f} ({e['ret_pct']:+.2f}%)")

    for inst, pos in list(book_a.positions.items()):
        spot, _ = pt.get_entry_price(inst, pt.get_context(inst, bars=60))
        pnl, record = pt._close_position_record(inst, pos, "USER_CLOSE", spot, TODAY)
        if not APPLY:
            print(f"  would close Book A {inst} {pos.direction} at index {spot:,.1f}"); continue
        net = pt._book_exit(inst, pos, record, pnl, fq)
        book_a.realised_pnl += net; book_a.trade_count += 1
        pt._log_trade(record); del book_a.positions[inst]
        print(f"closed Book A {inst} {record['direction']} at {record.get('fut_exit', spot):,.1f}: net Rs{net:+,.0f}; Book A realised Rs{book_a.realised_pnl:+,.0f} over {book_a.trade_count} trades")

    if APPLY:
        sb._save_state(st); pt._save_state(book_a)
        print("written")


if __name__ == "__main__":
    main()
