"""What margin would the live paper positions actually need?  Asks the Upstox margin calculator (SPAN + exposure) for the near-month future of each open long, as a basket, and compares with the Rs3.5L capital ledger
and the Rs30L risk ledger.  Run on EC2:  cd /opt/kronos_bot/repo && python futures_v2/review/margin_check.py"""
import gzip, json, sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import requests
import stock_book as sb
from brokers.upstox_data import _headers

IST = timezone(timedelta(hours=5, minutes=30)); today = datetime.now(IST).date()
st = sb._load_state(); uni = {u["symbol"]: u for u in sb._load_universe()}
M = json.loads(gzip.decompress(requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=90).content))
fut = {}
for x in M:
    if x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT" and x.get("underlying_symbol") in uni:
        exp = datetime.fromtimestamp(x["expiry"] / 1000, IST).date()
        if exp >= today and (x["underlying_symbol"] not in fut or exp < fut[x["underlying_symbol"]][0]): fut[x["underlying_symbol"]] = (exp, x["instrument_key"], int(x["lot_size"]))
q = sb.load_quotes([uni[s]["key"] for s in st["positions"]])


def margin(items):
    body = {"instruments": [{"instrument_key": k, "quantity": n, "transaction_type": "BUY", "product": "D"} for k, n in items]}
    r = requests.post("https://api.upstox.com/v2/charges/margin", headers={**_headers(), "Content-Type": "application/json"}, json=body, timeout=30)
    return r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text


print(f"margin calculator, near-month futures (expiry {sorted(set(v[0] for v in fut.values()))[0]}), product D (carry-forward), 1 lot each\n")
rows = []
for sym in sorted(st["positions"]):
    e, key, lot = fut[sym]; code, js = margin([(key, lot)])
    if code != 200 or js.get("status") != "success":
        print(f"  {sym:<11} margin API {code}: {str(js)[:300]}"); continue
    d = js["data"]; req = d.get("required_margin") or d.get("final_margin")
    notional = q[uni[sym]["key"]]["px"] * lot
    rows.append((sym, st["positions"][sym], lot, notional, float(req), d))
    print(f"  {sym:<11} lot {lot:>5}  notional Rs{notional:>10,.0f}  required margin Rs{float(req):>9,.0f} = {float(req) / notional * 100:.1f}% of notional   ({', '.join(f'{k} {v:,.0f}' for k, v in d.items() if isinstance(v, (int, float)) and k != 'required_margin')})")
if rows:
    cap = [r for r in rows if r[1]["slot"]]; rk = [r for r in rows if r[1].get("risk_lots", 0) > 0]
    mc = sum(r[4] for r in cap); nc = sum(r[3] for r in cap)
    print(f"\n  CAPITAL ledger (3 positions): notional Rs{nc:,.0f}, summed single-position margin Rs{mc:,.0f} = {mc / 350000 * 100:.0f}% of Rs3.5L" + ("  -> MORE margin than the capital" if mc > 350000 else ""))
    code, js = margin([(fut[r[0]][1], r[2]) for r in cap])
    if code == 200 and js.get("status") == "success": print(f"  CAPITAL ledger basket margin (the broker nets SPAN offsets): Rs{float(js['data'].get('required_margin') or js['data'].get('final_margin')):,.0f}")
    mr = sum(r[4] * r[1]["risk_lots"] for r in rk); nr = sum(r[3] * r[1]["risk_lots"] for r in rk)
    print(f"  RISK ledger ({len(rk)} positions x their lots): notional Rs{nr:,.0f}, margin about Rs{mr:,.0f} = {mr / 3_000_000 * 100:.0f}% of Rs30L")
    ma = sum(r[4] for r in rows)
    print(f"  all {len(rows)} signal-ledger positions at 1 lot each: margin Rs{ma:,.0f} (the signal ledger is a statistics ledger, not an account)")
