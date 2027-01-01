"""Audit C7 (Dec 7 2026): realised and open P&L reported separately for every ledger, with per-trade % returns.

- Realised = closed trades, net of round-trip costs:
  - Book A: Rs968 BANKNIFTY / Rs767 NIFTY, with the RESTATEMENT applied to trades closed before Dec 7.
  - Book B futures ledgers: 0.10% of notional.
  - Cash ledger: 0.25%.
- Open = positions marked at the latest quote, gross (the exit cost is paid when they close). Futures ledgers are marked on the
  contract held.
- Booked = contract months already closed by a roll on trades that are still open (net of their costs): realised money, as on a broker
  statement. The trade itself is counted (n, win) only when it closes.
- Per-trade % = net P&L / entry notional of the position in that ledger. For the Rs3.5L capital account it is also shown as % of the
  account.

The Book B per-trade lists are rebuilt from stock_trades.jsonl and cross-checked against the running totals in stock_state.json.
Paper ledgers. This describes what the rules did and is not a recommendation.
Run on EC2:  cd /opt/kronos_bot/repo && python futures_v2/review/pnl_summary.py"""
import sys, json, statistics
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import stock_book as sb
import paper_trader as pt
import futures_contracts as fc

ROOT = Path(__file__).resolve().parents[2]


def _book_a():
    recs = [json.loads(l) for l in open(ROOT / "paper_trades.jsonl")]
    restated, redated = {}, {}
    for r in recs:
        if r.get("event") == "RESTATEMENT":
            for t in r["trades"]:
                restated[(t["instrument"], t["entry_date"], t["exit_date"])] = t["cost_inr"]
            for c in r.get("date_corrections", []):
                redated[(c["instrument"], c["entry_date"], c["field"], c["booked"])] = c["restated"]
    closed = []
    for r in recs:
        if r.get("event") != "EXIT":
            continue
        gross = r.get("pnl_gross_inr", r["pnl_inr"])
        cost = r.get("cost_inr", restated.get((r["instrument"], r["entry_date"], r["exit_date"])))
        if cost is None:
            raise SystemExit(f"Book A exit without costs and not restated: {r}")
        net = gross - cost; notional = r.get("entry_notional") or r["entry_price"] * r["lot_size"]
        ex = redated.get((r["instrument"], r["entry_date"], "exit_date", r["exit_date"]))
        closed.append(dict(name=f"{r['instrument']} {r['direction']}", entry=r["entry_date"], exit=(ex + "*") if ex else r["exit_date"], reason=r.get("exit_reason", "-"),
                           inr=net, pct=net / notional * 100))
    st = pt._load_state(); opens = []
    for inst, p in st.positions.items():
        try:
            px, _ = pt._upstox_ltp_dated(inst)
        except Exception:
            px = p.entry_price
        fq = fc.quotes([p.contract["key"]]) if p.contract else {}
        g = pt.open_pnl(p, px, fq); rolled = p.carry_gross - p.carry_cost
        opens.append(dict(name=f"{inst} {p.direction}", inr=g - rolled, rolled=rolled, pct=g / (p.entry_notional or p.entry_price * p.lot_size) * 100))
    return closed, opens, st.realised_pnl


def _book_b():
    recs = [json.loads(l) for l in open(sb.TRADES_LOG)]
    led = {k: [] for k in ("signal", "capital", "risk", "cash", "short_shadow", "short_account")}

    def add(k, r, inr, pct, exit_date, reason):
        led[k].append(dict(name=r["symbol"], entry=r["entry_date"], exit=exit_date, reason=reason, inr=inr, pct=pct))
    for r in recs:
        ev = r.get("event")
        if ev == "EXIT":
            if r.get("book") in ("short", "short_shadow"):       # the book's name in the records is "short_shadow"
                add("short_shadow", r, r["pnl_inr"], r["ret_pct"], r["exit_date"], r["exit_reason"]); continue
            if r.get("book") in ("capital", "short_account"):     # the capital account's own records, and the short account
                add(r["book"], r, r["pnl_inr"], r["ret_pct"], r["exit_date"], r["exit_reason"]); continue
            add("signal", r, r["pnl_inr"], r["ret_pct"], r["exit_date"], r["exit_reason"])
            if r.get("slot"):
                add("capital", r, r["pnl_inr"], r["ret_pct"], r["exit_date"], r["exit_reason"])
            if r.get("risk_lots", 0) > 0:
                add("risk", r, r["pnl_risk_inr"], r["ret_pct"], r["exit_date"], r["exit_reason"])
            if r.get("cash_shares", 0) > 0:
                add("cash", r, r["pnl_cash_inr"], r["pnl_cash_inr"] / (r["cash_shares"] * r["entry_price"]) * 100, r["exit_date"], r["exit_reason"])
        elif ev in ("ROTATE_OUT", "MARGIN_SQUAREOFF", "USER_CLOSE"):
            add(r["book"], r, r["pnl_ledger_inr"], r["ret_pct"], r["rotate_date"], ev)
    st = sb._load_state(); uni = {u["symbol"]: u for u in sb._load_universe()}
    syms = set(st["positions"]) | set(st["shorts"]) | set(st["capital_own"])
    q = sb.load_quotes([uni[s]["key"] for s in syms]) if syms else {}
    px = {s: q[uni[s]["key"]]["px"] for s in syms}
    opens = {k: [] for k in led}
    fq = fc.quotes([p["contract"]["key"] for p in list(st["positions"].values()) + list(st["shorts"].values()) + list(st["capital_own"].values()) if p.get("contract")])
    for s, p in st["positions"].items():
        one = fc.open_gross(p, fc.price_of(p, fq, px[s])); ret = one / fc.notional(p) * 100          # futures ledgers: the contract held
        rolled = (p.get("carry_gross") or 0.0) - (p.get("carry_cost") or 0.0); leg = one - rolled
        opens["signal"].append(dict(name=s, inr=leg, rolled=rolled, pct=ret))
        if p.get("slot"):
            opens["capital"].append(dict(name=s, inr=leg, rolled=rolled, pct=ret))
        if p.get("risk_lots", 0) > 0:
            opens["risk"].append(dict(name=s, inr=leg * p["risk_lots"], rolled=rolled * p["risk_lots"], pct=ret))
        if p.get("cash_shares", 0) > 0:                                                              # cash ledger: shares
            opens["cash"].append(dict(name=s, inr=(px[s] - p["entry_price"]) * p["cash_shares"], pct=(px[s] / p["entry_price"] - 1) * 100))
    for s, p in st["shorts"].items():
        one = fc.open_gross(p, fc.price_of(p, fq, px[s]), -1)
        rolled = (p.get("carry_gross") or 0.0) - (p.get("carry_cost") or 0.0)
        opens["short_account"].append(dict(name=s, inr=one - rolled, rolled=rolled, pct=one / fc.notional(p) * 100))
    for s, p in st["capital_own"].items():
        one = fc.open_gross(p, fc.price_of(p, fq, px[s]))
        rolled = (p.get("carry_gross") or 0.0) - (p.get("carry_cost") or 0.0)
        opens["capital"].append(dict(name=s, inr=one - rolled, rolled=rolled, pct=one / fc.notional(p) * 100))
    return led, opens, st["stats"]


def _row(name, closed, opens, base=None):
    n = len(closed); rinr = sum(t["inr"] for t in closed); oinr = sum(t["inr"] for t in opens)
    pcts = [t["pct"] for t in closed]
    binr = sum(t.get("rolled", 0.0) for t in opens)
    cell = lambda v: f"{v:>+12,.0f}"
    s = (f"  {name:<34}{n:>4}{(sum(1 for t in closed if t['inr'] > 0) / n * 100 if n else 0):>6.0f}%{cell(rinr)}"
         f"{(statistics.mean(pcts) if n else 0):>+8.2f}{(statistics.median(pcts) if n else 0):>+8.2f}"
         f"{cell(binr)}{len(opens):>5}{cell(oinr)}{(statistics.mean(t['pct'] for t in opens) if opens else 0):>+8.2f}{cell(rinr + binr + oinr)}")
    if base:
        s += f"   (account Rs{base / 1e5:.1f}L: closed + booked {(rinr + binr) / base * 100:+.1f}%, open {oinr / base * 100:+.1f}%, equity Rs{base + rinr + binr + oinr:,.0f})"
    return s, rinr


def main():
    a_closed, a_open, a_state = _book_a()
    led, opens, stats = _book_b()
    print("REALISED (closed, net of costs) vs OPEN (marked at the latest quote, gross); per-trade % = net P&L / entry notional")
    print(f"  {'ledger':<34}{'n':>4}{'win':>7}{'realised Rs':>12}{'mean%':>8}{'med%':>8}{'booked Rs':>12}{'open':>5}{'open Rs':>12}{'mean%':>8}{'total Rs':>12}")
    chk = [("Book A", sum(t["inr"] for t in a_closed), a_state)]
    for k, title, base in (("capital", "CAPITAL account (futures)", sb.CAPITAL_ACCOUNT), ("short_account", "SHORT account (futures)", sb.SHORT_CAPITAL),
                           ("signal", "Signal ledger (1 lot each, uncapped)", None)):
        line, r = _row(title, led[k], opens[k], base=base)
        print(line); chk.append((k, r, stats[k]["pnl_inr"]))
    retired = {"BANKNIFTY forecast book": a_closed, "cash": led["cash"], "risk": led["risk"], "paper shorts": led["short_shadow"]}
    print("  retired 1 Jan 2027, final realised net of costs: " + "   ".join(f"{k} Rs{sum(t['inr'] for t in v):+,.0f} ({len(v)} trades)" for k, v in retired.items()))
    chk += [(k, sum(t["inr"] for t in led[k]), stats[k]["pnl_inr"]) for k in ("cash", "risk", "short_shadow")]
    still = [t["name"] for v in (a_open, opens["cash"], opens["risk"], opens["short_shadow"]) for t in v]
    if still:
        print(f"  WARNING: a retired book still has open positions: {', '.join(still)}")
    print("\n  cross-check, realised from the trade records vs the running totals in the state files: "
          + "; ".join(f"{k} {'ok' if abs(r - s) < 1 else f'MISMATCH {r:+,.0f} vs {s:+,.0f}'}" for k, r, s in chk))
    print("\nCLOSED TRADES (net of costs)")
    for title, closed in [("capital account", led["capital"]), ("short account", led["short_account"]), ("signal ledger", led["signal"])]:
        if not closed:
            print(f"  {title}: none"); continue
        print(f"  {title}:")
        for t in sorted(closed, key=lambda t: t["exit"]):
            print(f"    {t['name']:<16}{t['entry']} -> {t['exit']:<11} {t['reason']:<18}{t['pct']:>+7.2f}%  Rs{t['inr']:>+10,.0f}")
        if any(t["exit"].endswith("*") for t in closed):
            print("    * booked on a non-trading day (Sat 15 Aug) at the 14 Aug price; date restated, price and P&L unchanged")


if __name__ == "__main__":
    main()
