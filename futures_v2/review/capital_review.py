"""Review of the CAPITAL ledger (3 slots, Rs3.5L paper capital): positions, P&L as a % of capital, notional and leverage, what the 2-ATR stops would cost, how the slot allocation compares with the signals that did not get a slot,
and where the stale-rotation rule stands.  Run on EC2:  cd /opt/kronos_bot/repo && python futures_v2/review/capital_review.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pandas as pd
import stock_book as sb
import futures_contracts as fc

CAPITAL = 350_000
st = sb._load_state(); uni = {u["symbol"]: u for u in sb._load_universe()}
book = dict(st["positions"]); book.update(st["capital_own"])      # the capital account's own record wins for a name both hold
q = sb.load_quotes([uni[s]["key"] for s in book])
reg = sb.load_regime()
fq = fc.quotes([p["contract"]["key"] for p in book.values() if p.get("contract")])
rows = []
for sym, p in book.items():
    pos = sb.StockPos(**p); px = q[uni[sym]["key"]]["px"]; df = sb.load_daily(uni[sym]["key"], bars=60)
    held = int((df["datetime"].dt.normalize() > pd.Timestamp(pos.entry_date)).sum()) + 1
    hw = sb._hwm(pos, df, px); atr = sb._atr_now(df, px); trail = hw - sb.TRAIL_ATR * atr
    rows.append(dict(sym=sym, entry=pos.entry_date, ep=pos.entry_price, px=px, lot=pos.lot, slot=pos.slot, volx=pos.volx, ret=(px / pos.entry_price - 1) * 100, inr=fc.open_gross(p, fc.price_of(p, fq, px)),
                     notional=pos.entry_price * pos.lot, now_notional=fc.price_of(p, fq, px) * pos.lot, stop_inr=(pos.entry_price - (pos.entry_price - sb.STOP_ATR * pos.atr)) * pos.lot, stop=pos.entry_price - sb.STOP_ATR * pos.atr,
                     trail=trail, peak=(hw / pos.entry_price - 1) * 100, held=held, stale=held >= sb.STALE_MIN_HELD and (hw - pos.entry_price) < sb.STALE_PEAK_ATR * pos.atr,
                     to_stale=max(0, sb.STALE_MIN_HELD - held), rot=pos.capital_rotated_date))
R = pd.DataFrame(rows); C = R[R.slot].sort_values("inr", ascending=False); O = R[~R.slot]
s = st["stats"]["capital"]
print(f"CAPITAL LEDGER   capital Rs{CAPITAL:,}   regime: NIFTY {reg['nifty']:,.1f} vs 200-DMA {reg['sma200']:,.1f} -> {'ABOVE (slots open)' if reg['above200'] else 'BELOW (slots closed)'}   closed trades: {s['n']} ({s.get('rotated', 0)} by rotation)\n")
print(f"  {'symbol':<10}{'entered':<11}{'held':>5}{'volx':>6}{'entry':>9}{'now':>9}{'ret%':>7}{'Rs/lot':>10}{'% of cap':>9}{'notional now':>13}{'loss at 2ATR stop':>18}{'stop':>9}{'trail':>9}{'peak%':>7}  stale-eligible")
for _, r in C.iterrows():
    print(f"  {r.sym:<10}{r.entry:<11}{r.held:>5}{r.volx:>6.2f}{r.ep:>9,.1f}{r.px:>9,.1f}{r.ret:>+7.2f}{r.inr:>+10,.0f}{r.inr / CAPITAL * 100:>+9.1f}{r.now_notional:>13,.0f}{-r.stop_inr:>+18,.0f}{r.stop:>9,.1f}{r.trail:>9,.1f}{r.peak:>+7.1f}  "
          f"{'STALE now' if r.stale else (str(r.to_stale) + ' sessions to day 15' if r.to_stale else 'past day 15, not stale (peak >= 1.5 ATR)')}")
tot = C.inr.sum(); notional = C.now_notional.sum(); stops = C.stop_inr.sum()
print(f"\n  total open P&L Rs{tot:+,.0f} = {tot / CAPITAL * 100:+.1f}% of Rs{CAPITAL:,}   |   notional Rs{notional:,.0f} = {notional / CAPITAL:.1f}x capital   |   if all three hit the 2-ATR stop: Rs{-stops:,.0f} = {-stops / CAPITAL * 100:.0f}% of capital (about {stops / len(C) / CAPITAL * 100:.0f}% per position)")
print(f"  mean return of the 3 capital positions {C.ret.mean():+.2f}%   vs the {len(O)} signal-only positions {O.ret.mean():+.2f}%   vs all {len(R)} {R.ret.mean():+.2f}%")
cut = C.entry.min()
same = O[O.entry == cut]; later = O[O.entry > cut]
print(f"\n  SLOT ALLOCATION: the 3 slots filled on {cut} (strongest volume first).  That day's other signals that did NOT get a slot:")
for _, r in same.sort_values("volx", ascending=False).iterrows(): print(f"      {r.sym:<10} volx {r.volx:.2f}  {r.ret:+6.2f}%  Rs{r.inr:+,.0f}/lot")
allc = pd.concat([C[C.entry == cut], same])
print(f"      cohort of {len(allc)}: mean {allc.ret.mean():+.2f}%; the volume-ranked slots took {C[C.entry == cut].ret.mean():+.2f}%, the rest {same.ret.mean():+.2f}%  (rank by volume: {', '.join(allc.sort_values('volx', ascending=False).sym.tolist())})")
print(f"  signals since the slots filled ({len(later)}), all signal-only:  mean {later.ret.mean():+.2f}%  " + "  ".join(f"{r.sym} {r.ret:+.1f}%" for _, r in later.sort_values('entry').iterrows()))
print(f"\n  ROTATION: a slot frees only for a fresh signal when a holder is >= {sb.STALE_MIN_HELD} sessions old with a peak below {sb.STALE_PEAK_ATR} ATR (and NIFTY above its 200-DMA); none has happened.")
