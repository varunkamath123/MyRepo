"""Jan 1 2027 (user instruction): close the capital account's positions, then sit out until the strategy's entry conditions are met (the daily run fills free slots).
Prints a watchlist; --apply closes every position holding a capital slot (CAPITAL ledger only: signal, risk and cash ledgers keep running as the control).
Run on EC2, outside the 14:55 and 15:25 runs:  cd /opt/kronos_bot/repo && python futures_v2/review/capital_reset.py"""
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import futures_contracts as fc
import stock_book as sb

SECTOR = {
    "ADANIENT": "Conglomerate", "ADANIPORTS": "Infra", "APOLLOHOSP": "Healthcare", "ASIANPAINT": "Consumer", "AXISBANK": "Banks", "BAJAJ-AUTO": "Auto", "BAJFINANCE": "Financials",
    "BAJAJFINSV": "Financials", "BEL": "Defence", "BHARTIARTL": "Telecom", "CIPLA": "Pharma", "COALINDIA": "Energy", "DRREDDY": "Pharma", "EICHERMOT": "Auto", "ETERNAL": "Consumer tech",
    "GRASIM": "Cement", "HCLTECH": "IT", "HDFCBANK": "Banks", "HDFCLIFE": "Insurance", "HINDALCO": "Metals", "HINDUNILVR": "FMCG", "ICICIBANK": "Banks", "INDIGO": "Aviation",
    "INFY": "IT", "ITC": "FMCG", "JIOFIN": "Financials", "JSWSTEEL": "Metals", "KOTAKBANK": "Banks", "LT": "Infra", "M&M": "Auto", "MARUTI": "Auto", "MAXHEALTH": "Healthcare",
    "NESTLEIND": "FMCG", "NTPC": "Power", "ONGC": "Energy", "POWERGRID": "Power", "RELIANCE": "Energy", "SBILIFE": "Insurance", "SBIN": "Banks", "SHRIRAMFIN": "Financials",
    "SUNPHARMA": "Pharma", "TATACONSUM": "FMCG", "TATASTEEL": "Metals", "TCS": "IT", "TECHM": "IT", "TITAN": "Consumer", "TMPV": "Auto", "TRENT": "Retail", "ULTRACEMCO": "Cement", "WIPRO": "IT",
}
APPLY = "--apply" in sys.argv
TODAY = date.today().isoformat()
MAX_STOP_LOSS = 45_000


def main():
    st = sb._load_state(); uni = {u["symbol"]: u for u in sb._load_universe()}
    chain = fc.chains(fc.load_master(), list(uni))
    jan = {s: fc.tradable(chain.get(s), TODAY) for s in uni}
    q = sb.load_quotes([u["key"] for u in uni.values()])
    raw = {}
    keys = [c["key"] for c in jan.values() if c]
    for i in range(0, len(keys), 100):
        for v in fc._fetch(keys[i:i + 100]).values():
            raw[v["instrument_token"]] = v
    fut = {k: float(v["last_price"]) for k, v in raw.items()}
    regime = sb.load_regime(); nifty = regime["nifty"]
    nf = sb.load_daily("NSE_INDEX|Nifty 50", bars=100); nifty_3m = nifty / float(nf["close"].iloc[-63]) - 1

    cand = []
    for s, u in uni.items():
        if s in st["positions"] or not jan.get(s) or u["key"] not in q:
            continue
        px = q[u["key"]]["px"]; df = sb.load_daily(u["key"], bars=260)
        if len(df) < 200:
            continue
        ev = sb.evaluate_entry(df, px, q[u["key"]]["vol"], 1.0, q[u["key"]].get("high"), q[u["key"]].get("low"), side=1)
        sma50 = (df["close"].iloc[-49:].sum() + px) / 50; sma200 = (df["close"].iloc[-199:].sum() + px) / 200
        c = jan[s]; v = raw.get(c["key"], {}); d = v.get("depth") or {}
        bid = (d.get("buy") or [{}])[0].get("price") or 0; ask = (d.get("sell") or [{}])[0].get("price") or 0
        spread = (ask - bid) / ((ask + bid) / 2) * 100 if bid and ask else 9.9
        gap = (px / ev["hi_in"] - 1) * 100                      # above (+) or below (-) the prior 20-day high
        rs = ((px / float(df["close"].iloc[-63]) - 1) - nifty_3m) * 100
        atr = ev["atr"] or sb._atr_now(df, px, q[u["key"]].get("high"), q[u["key"]].get("low"))   # evaluate_entry only returns it for a signal
        stop_loss = sb.STOP_ATR * atr * c["lot"]
        if not (px > sma50 and px > sma200 and spread <= 0.15 and stop_loss <= MAX_STOP_LOSS):
            continue
        tier = 1 if (gap > 0 and ev["volx"] >= sb.VOL_MULT) else 2 if gap > 0 else 3 if gap >= -2.0 else None
        if tier is None:
            continue
        cand.append(dict(sym=s, tier=tier, px=px, gap=gap, volx=ev["volx"], rs=rs, atr=atr, lot=c["lot"], fut=fut[c["key"]], contract=c, spread=spread,
                         stop=px - sb.STOP_ATR * atr, stop_loss=stop_loss, sector=SECTOR.get(s, s)))
    cand.sort(key=lambda r: (r["tier"], -(r["volx"] if r["tier"] < 3 else r["rs"])))
    data = {r["sym"]: {"px": r["px"], "new": r["contract"], "fut": fut} for r in cand[:15]}
    rates = sb.load_margin_rates(data)
    for r in cand[:15]:
        r["margin"] = rates.get(r["sym"], sb.MARGIN_RATE) * r["fut"] * r["lot"]

    closing = [s for s, p in st["positions"].items() if p.get("slot")]
    eq = sb.CAPITAL_ACCOUNT + st["stats"]["capital"]["pnl_inr"] + sum(fc.close_out(st["positions"][s], fut[st["positions"][s]["contract"]["key"]], 1,
                                                                                  sb.COST_PCT * fc.leg_entry(st["positions"][s]) * st["positions"][s]["lot"])[2] for s in closing)
    print(f"NIFTY {nifty:,.1f} vs 200-DMA {regime['sma200']:,.1f}; capital open: {', '.join(closing) or 'nothing'}; equity if closed now Rs{eq:,.0f}, margin limit Rs{sb.MARGIN_MAX_FRAC * eq:,.0f}")
    print(f"watchlist: {len(cand)} names pass the filters (not held, above 50 and 200 DMA, spread <= 0.15%, stop loss <= Rs{MAX_STOP_LOSS:,}); tier 1 = entry conditions met now")
    print(f"  {'tier':<5}{'symbol':<12}{'sector':<14}{'price':>9}{'20d high':>10}{'vs it':>8}{'vol x':>6}{'3m vs NIFTY':>12}{'lot':>6}{'margin':>9}{'loss at stop':>13}")
    for r in cand[:12]:
        print(f"  {r['tier']:<5}{r['sym']:<12}{r['sector']:<14}{r['px']:>9,.1f}{r['px'] / (1 + r['gap'] / 100):>10,.1f}{r['gap']:>+7.1f}%{r['volx']:>6.2f}{r['rs']:>+11.1f}%{r['lot']:>6}{r['margin']:>9,.0f}{r['stop_loss']:>13,.0f}")
    if not APPLY:
        print("screen only: nothing written"); return

    events = []
    for s in closing:
        sb._rotate_out(st, s, "capital", q[uni[s]["key"]]["px"], TODAY, nifty, "closed on the user's instruction", True, events, event="USER_CLOSE", prices=fut)
    ceq, cmg = sb._capital_account(st, {})
    st["account"] = dict(st.get("account") or {}, date=TODAY, capital={"equity": ceq, "margin_used": cmg, "margin_pct_of_equity": 0.0, "shortfall": False, "positions": 0})
    sb._save_state(st)
    for e in events:
        print(f"closed {e['symbol']} {e['contract']} @ {e['fut_price']:,.1f} (share {e['rotate_price']:,.1f}): net Rs{e['pnl_inr']:+,.0f} ({e['ret_pct']:+.2f}%)")
    print(f"capital account after: equity Rs{ceq:,.0f}, margin Rs{cmg:,.0f}, closed trades Rs{st['stats']['capital']['pnl_inr']:+,.0f} ({st['stats']['capital']['n']})")

if __name__ == "__main__":
    main()
