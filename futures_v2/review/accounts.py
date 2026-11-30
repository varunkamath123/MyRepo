"""The three account views of the stock book at today's prices: the capital account (Rs3.5L futures, with margin), the unleveraged CASH account (Rs3.5L, shares) and the risk account (Rs30L).
Run on EC2:  cd /opt/kronos_bot/repo && python futures_v2/review/accounts.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pandas as pd
import stock_book as sb

st = sb._load_state(); uni = {u["symbol"]: u for u in sb._load_universe()}
q = sb.load_quotes([uni[s]["key"] for s in st["positions"]])
data = {s: {"px": q[uni[s]["key"]]["px"]} for s in st["positions"]}
ceq, cmg = sb._capital_account(st, data); ca = sb._cash_account(st, data); req, rmg = sb._risk_account(st, data)
print(f"CAPITAL ACCOUNT (futures, Rs{sb.CAPITAL_ACCOUNT/1e5:.1f}L): equity Rs{ceq:,.0f} ({(ceq / sb.CAPITAL_ACCOUNT - 1) * 100:+.1f}%), margin used Rs{cmg:,.0f} = {cmg / ceq * 100:.0f}% of equity "
      f"(new-entry limit {sb.MARGIN_MAX_FRAC:.0%})  -> {'MARGIN SHORTFALL' if ceq < cmg else 'no shortfall'}; shortfall days so far {st['stats']['capital'].get('shortfall_days', 0)}")
print(f"RISK ACCOUNT    (futures, Rs{sb.RISK_CAPITAL/1e5:.0f}L):  equity Rs{req:,.0f} ({(req / sb.RISK_CAPITAL - 1) * 100:+.2f}%), margin used Rs{rmg:,.0f} = {rmg / req * 100:.0f}% of equity")
print(f"CASH ACCOUNT    (shares, Rs{sb.CASH_CAPITAL/1e5:.1f}L, unleveraged): equity Rs{ca['equity']:,.0f} ({(ca['equity'] / sb.CASH_CAPITAL - 1) * 100:+.2f}%), invested Rs{ca['invested']:,.0f} ({ca['invested'] / ca['equity'] * 100:.0f}%), "
      f"free cash Rs{ca['free']:,.0f}, {ca['n']} of {sb.CASH_SLOTS} positions\n")
rows = []
for s, p in st["positions"].items():
    if p.get("cash_shares", 0) > 0:
        px = data[s]["px"]; sh = p["cash_shares"]
        rows.append((s, p["entry_date"], p["entry_price"], px, sh, sh * p["entry_price"], sh * (px - p["entry_price"]), (px / p["entry_price"] - 1) * 100, p["volx"]))
print(f"  CASH ACCOUNT positions (paper; descriptive of what the rule-based book holds, not a recommendation):")
print(f"  {'symbol':<11}{'entered':<11}{'entry':>9}{'now':>9}{'shares':>7}{'cost':>10}{'P&L Rs':>9}{'ret%':>7}{'volx':>6}")
for r in sorted(rows, key=lambda r: -r[7]): print(f"  {r[0]:<11}{r[1]:<11}{r[2]:>9,.1f}{r[3]:>9,.1f}{r[4]:>7}{r[5]:>10,.0f}{r[6]:>+9,.0f}{r[7]:>+7.2f}{r[8]:>6.2f}")
print(f"\n  capital-account positions: " + ", ".join(f"{s} (margin Rs{sb.MARGIN_RATE * data[s]['px'] * p['lot']:,.0f})" for s, p in st['positions'].items() if p.get('slot')))
