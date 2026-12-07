"""Plumbing check on BANKNIFTY champion trades: costs formula, pnl_net arithmetic, polling gaps,
stop breaches between polls, exit_priced flags, and a mid-vs-fill split."""
import json,glob,sys,datetime as dt,statistics as st
root=sys.argv[1]
L=lambda p:[json.loads(l) for f in sorted(glob.glob(p)) for l in open(f)]
T=L(root+'/logs/champion/bnf_trades_*.jsonl'); P=L(root+'/logs/champion/bnf_path_*.jsonl')
ts=lambda s:dt.datetime.fromisoformat(s)
def cost(b,s,lots,stt):
    q=lots*30; bv,sv=b*q,s*q; ex=0.0003503*(bv+sv)
    return 40+stt*sv+ex+0.18*(40+ex)+0.00003*bv
bad=[];gaps=[];spreads=[];breach=[]
print(f"n={len(T)}  net {sum(t['pnl_net'] for t in T):,.0f}  gross {sum(t['gross'] for t in T):,.0f}  costs {sum(t['costs'] for t in T):,.0f}")
for t in T:
    stt=0.0015 if t['exit_time'][:10]>='2026-12-01' else 0.0010
    c=cost(t['entry_premium'],t['exit_premium'],t['lots'],stt)
    g=(t['exit_premium']-t['entry_premium'])*t['lots']*30
    if abs(c-t['costs'])>1 or abs(g-t['gross'])>1 or abs(t['gross']-t['costs']-t['pnl_net'])>1:
        bad.append((t['entry_time'],round(c,1),t['costs'],round(g,1),t['gross']))
    e,x=ts(t['entry_time']),ts(t['exit_time'])
    pp=[p for p in P if p['symbol']==t['symbol'] and e<=ts(p['ts'])<=x]
    if not pp: gaps.append((t['entry_time'],'NO PATH')); continue
    tt=[e]+[ts(p['ts']) for p in pp]+[x]
    g=max((b-a).total_seconds() for a,b in zip(tt,tt[1:]))
    gaps.append((t['entry_time'],round(g)))
    for p in pp:
        if p.get('bid') and p.get('ask'): spreads.append((p['ask']-p['bid'])/((p['ask']+p['bid'])/2)*100)
        if p['pct']<=-25: breach.append((t['entry_time'],p['ts'],p['pct']))
    # path extreme vs logged
    mx=max(p['pct'] for p in pp); mn=min(p['pct'] for p in pp)
    if abs(mx-t['max_pnl_pct'])>0.5 or abs(mn-t['min_pnl_pct'])>0.5: bad.append(('excursion',t['entry_time'],mx,t['max_pnl_pct'],mn,t['min_pnl_pct']))
print("arithmetic/cost mismatches:",bad or 'none')
print("exit_priced false:",[t['entry_time'] for t in T if t.get('exit_priced') is False] or 'none', "| missing flag:",sum('exit_priced' not in t for t in T))
gg=[g for _,g in gaps if g!='NO PATH']
print(f"max poll gap per trade: median {st.median(gg)}s, max {max(gg)}s; trades with gap>60s: {[x for x in gaps if x[1]=='NO PATH' or x[1]>60]}")
print(f"BANKNIFTY option spread on polls: median {st.median(spreads):.2f}%  mean {st.mean(spreads):.2f}%  n={len(spreads)}")
print("polls at or below -25% (stop should have fired):",breach or 'none')
print("\nby exit kind (BANKNIFTY):")
for k in sorted(set(t['kind'] for t in T)):
    rs=[t for t in T if t['kind']==k]
    print(f"  {k:14s} n={len(rs):2d} mean pnl_pct {st.mean(t['pnl_pct'] for t in rs):+6.2f}  max_pnl {st.mean(t['max_pnl_pct'] for t in rs):+6.2f}  net {sum(t['pnl_net'] for t in rs):+9,.0f}")
print("\nby level (BANKNIFTY):")
for k in sorted(set(t['thesis']['level'] for t in T)):
    rs=[t for t in T if t['thesis']['level']==k]
    print(f"  {k:5s} n={len(rs):2d} mean pnl_pct {st.mean(t['pnl_pct'] for t in rs):+6.2f} net {sum(t['pnl_net'] for t in rs):+9,.0f}")
print("\nlots:",[t['lots'] for t in T])
print("PCR-gated era (entries >= 2026-11-27):")
for t in T:
    if t['entry_time'][:10]>='2026-11-27':
        print(f"  {t['entry_time'][:16]} {t['opt']} {t['kind']:13s} {t['pnl_pct']:+6.2f}% net {t['pnl_net']:+8,.0f}  oi: {t['thesis'].get('oi_detail','')[:60]}")
