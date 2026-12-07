"""Stock-engine P&L decomposition. Descriptive, not a hypothesis test.
Pre-stated expectation (written before running): if the entry has no directional edge, the
mid-to-mid premium return (gross + estimated spread) has a day-bootstrap CI that includes 0, and
spread + fees explain most of the net loss. Spread is estimated as entry_spread_pct x notional
(half at entry, half at exit, assuming the exit spread equals the entry spread)."""
import json,glob,sys,random,collections,statistics as st
root=sys.argv[1]
rows=[json.loads(l) for f in sorted(glob.glob(root+'/logs/champion/bnf_stock_trades_*.jsonl')) for l in open(f)]
for r in rows:
    r['day']=r['entry_time'][:10]
    r['notional']=r['entry_premium']*r['lots']*r['lot_size']
    r['spread_rs']=r['notional']*r['entry_spread_pct']/100
    r['mid_rs']=r['gross']+r['spread_rs']
    r['mid_pct']=r['pnl_pct']+r['entry_spread_pct']
    r['net_pct']=100*r['pnl_net']/r['notional']
def tot(k,rs=rows): return sum(r[k] for r in rs)
print(f"n={len(rows)} days={sorted(set(r['day'] for r in rows))}")
print(f"lots: {collections.Counter(r['lots'] for r in rows)}")
print(f"net Rs {tot('pnl_net'):,.0f} = gross {tot('gross'):,.0f} - fees {tot('costs'):,.0f}")
print(f"  gross = mid-to-mid {tot('mid_rs'):,.0f} - est. spread {tot('spread_rs'):,.0f}")
print(f"notional traded Rs {tot('notional'):,.0f}")
def daybs(key,rs=rows,B=10000,seed=1):
    days=collections.defaultdict(list)
    for r in rs: days[r['day']].append(r[key])
    D=list(days.values()); rnd=random.Random(seed); ms=[]
    for _ in range(B):
        s=[x for _ in D for x in rnd.choice(D)]
        ms.append(sum(s)/len(s))
    ms.sort(); return st.mean(r[key] for r in rs), ms[int(.025*B)], ms[int(.975*B)]
for k in ('pnl_pct','mid_pct','net_pct'):
    m,lo,hi=daybs(k); print(f"{k:8s} mean {m:+.2f}%  day-bootstrap 95% [{lo:+.2f},{hi:+.2f}] (only {len(set(r['day'] for r in rows))} days: interval is optimistic)")
print("\nper day:")
for d in sorted(set(r['day'] for r in rows)):
    rs=[r for r in rows if r['day']==d]
    print(f"  {d} n={len(rs):3d} net {tot('pnl_net',rs):+9,.0f}  mean mid_pct {st.mean(r['mid_pct'] for r in rs):+.2f}  net_pct {st.mean(r['net_pct'] for r in rs):+.2f}  CE {sum(r['opt']=='CE' for r in rs)} PE {sum(r['opt']=='PE' for r in rs)}")
print("\nby exit kind: n, mean pnl_pct, mean max_pnl_pct, mean min_pnl_pct, mean best_fav, mean worst_adv, mean held")
for k in sorted(set(r['kind'] for r in rows)):
    rs=[r for r in rows if r['kind']==k]
    print(f"  {k:14s} {len(rs):3d} {st.mean(r['pnl_pct'] for r in rs):+6.2f} {st.mean(r['max_pnl_pct'] for r in rs):+6.2f} {st.mean(r['min_pnl_pct'] for r in rs):+6.2f}  {st.mean(r['index_best_fav'] for r in rs):.3f} {st.mean(r['index_worst_adv'] for r in rs):.3f}  {st.mean(r['held_min'] for r in rs):5.1f}m  net {tot('pnl_net',rs):+,.0f}")
print("\nby entry spread tercile:")
srt=sorted(rows,key=lambda r:r['entry_spread_pct']); t=len(srt)//3
for name,rs in (('low',srt[:t]),('mid',srt[t:2*t]),('high',srt[2*t:])):
    print(f"  {name:4s} spread {min(r['entry_spread_pct'] for r in rs):.2f}-{max(r['entry_spread_pct'] for r in rs):.2f}  n={len(rs)} pnl_pct {st.mean(r['pnl_pct'] for r in rs):+.2f} mid {st.mean(r['mid_pct'] for r in rs):+.2f} net {st.mean(r['net_pct'] for r in rs):+.2f}")
print("\nby level type:")
for lv in sorted(set(r['thesis']['level'] for r in rows)):
    rs=[r for r in rows if r['thesis']['level']==lv]
    print(f"  {lv:5s} n={len(rs):3d} mid {st.mean(r['mid_pct'] for r in rs):+.2f} net {st.mean(r['net_pct'] for r in rs):+.2f}")
# same-bar clustering
bars=collections.Counter(r['entry_time'][:16] for r in rows)
print(f"\nentries sharing a bar: {sum(c for c in bars.values() if c>1)} of {len(rows)} in {sum(1 for c in bars.values() if c>1)} bars; largest cluster {bars.most_common(3)}")
# max favourable excursion: how much did winners give back?
mx=[r['max_pnl_pct'] for r in rows]
print(f"max_pnl_pct: median {st.median(mx):.2f}, share reaching +10% {sum(x>=10 for x in mx)/len(mx):.0%}, +20% {sum(x>=20 for x in mx)/len(mx):.0%}, +55% {sum(x>=55 for x in mx)/len(mx):.0%}")
mn=[r['min_pnl_pct'] for r in rows]
print(f"min_pnl_pct: median {st.median(mn):.2f}, share reaching -25% {sum(x<=-25 for x in mn)/len(mn):.0%}")
