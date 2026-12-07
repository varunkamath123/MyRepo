import sys,math,numpy as np,pandas as pd
D=sys.argv[1]
def load(n):
    d=pd.read_csv(f'{D}/{n}_daily.csv',parse_dates=['Date']).set_index('Date'); return d[~d.index.duplicated()].sort_index()
n,v=load('nifty'),load('vix')
d=n.join(v[['Close']].rename(columns={'Close':'vix'}),how='inner')
d['ret']=np.log(d.Close/d.Close.shift(1))*100
d['rv']=np.log(d.High/d.Low)*100
d['pm']=d.rv.rolling(60).median().shift(1)
d['hr_prev']=(d.rv/d.pm).shift(1)
d['ratio']=d.ret.abs()/(0.798*d.vix.shift(1)/math.sqrt(252))
d=d.loc['2012-01-01':].dropna(subset=['ratio','hr_prev'])
rng=np.random.default_rng(7)
def mbs(s,B=10000):
    g=[x.values for _,x in s.groupby([s.index.year,s.index.month])]
    ms=[np.concatenate([g[i] for i in rng.integers(0,len(g),len(g))]).mean() for _ in range(B)]
    return np.percentile(ms,[2.5,97.5])
def row(lab,s):
    lo,hi=mbs(s); h1=s.loc[:'2018-12-31'].mean(); h2=s.loc['2019-01-01':].mean()
    print(f"{lab:28s} n={len(s):5d} mean {s.mean():.3f}  CI [{lo:.3f},{hi:.3f}]  halves {h1:.3f}/{h2:.3f}")
    return lo,h1,h2
print(f"data {d.index[0].date()} .. {d.index[-1].date()}")
row('all days (context)',d.ratio)
row('prev hot >1.0x (context)',d.ratio[d.hr_prev>1])
lo,h1,h2=row('PRIMARY prev >1.25x',d.ratio[d.hr_prev>1.25])
row('prev >2.0x (context)',d.ratio[d.hr_prev>2])
print('VERDICT:', 'PASS' if (lo>1 and h1>1 and h2>1) else 'FAIL')
