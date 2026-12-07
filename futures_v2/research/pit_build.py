"""Audit C3 / H44, step 1: price data for every company that was ever in NIFTY 50 from 2015-01-01 to 2026-11-30, point-in-time.

Membership comes from marketcalls/india-index-pit-universe at the commit in pit_src/SOURCE_COMMIT (MIT; reconstructed from NSE Indices
press releases and checked against 35 archived official lists). Downloaded on 7 Dec 2026 with the user's approval.
Demerger dummy lines (DUMMY*) are dropped: they are placeholders at zero price, not tradable members.

Prices:
- yfinance daily bars (auto_adjust, the same source as idx_data_long.pkl), trying the current ticker, the ticker at entry and every
  ticker in the rename chain.
- A company that yfinance cannot supply falls back to Upstox daily candles by ISIN, flagged.
Every spell's coverage is reported as the share of NSE sessions inside the spell that have a bar. H44 calls the result INCONCLUSIVE
if total member-day coverage is below 95%.
Run on EC2:  cd /opt/kronos_bot/repo && python futures_v2/research/pit_build.py   -> /opt/kronos_bot/research/pit_data.pkl"""
import sys, time, pickle
from pathlib import Path
from urllib.parse import quote
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pandas as pd
import requests
import yfinance as yf

RES = Path("/opt/kronos_bot/research"); SRC = RES / "pit_src"
START, END, PRICE_FROM = "2015-01-01", "2026-11-30", "2014-06-01"      # 7 months of history before the window for the 20-day high and ATR


def yf_bars(t):
    for _ in range(3):
        try:
            d = yf.download(f"{t}.NS", start=PRICE_FROM, end="2026-12-01", interval="1d", progress=False, auto_adjust=True)
            if d is None or d.empty: return None
            d.columns = [c[0] if isinstance(c, tuple) else c for c in d.columns]
            d = d.dropna(); d.index = pd.to_datetime(d.index).tz_localize(None).normalize()
            return d[["Open", "High", "Low", "Close", "Volume"]] if len(d) else None
        except Exception:
            time.sleep(2)
    return None


def upstox_bars(isin):
    from brokers.upstox_data import _headers
    key = quote(f"NSE_EQ|{isin}", safe="")
    try:
        r = requests.get(f"https://api.upstox.com/v2/historical-candle/{key}/day/2026-12-01/{PRICE_FROM}", headers=_headers(), timeout=30)
        if r.status_code != 200: return None
        c = r.json()["data"]["candles"]
        if not c: return None
        d = pd.DataFrame(c, columns=["dt", "Open", "High", "Low", "Close", "Volume", "oi"]).drop(columns=["oi"])
        d.index = pd.to_datetime(d["dt"]).dt.tz_localize(None).dt.normalize(); d = d.drop(columns=["dt"]).sort_index()
        return d
    except Exception:
        return None


def main():
    iv = pd.read_csv(SRC / "broad/intervals/NIFTY50.csv")
    ch = pd.read_csv(SRC / "broad/changes/NIFTY50.csv")
    rn = pd.read_csv(SRC / "symbol_renames.csv")
    iv = iv[~iv.symbol_at_entry.str.startswith("DUMMY")].copy()
    iv["end"] = iv["end"].fillna("2026-12-01")
    isin = dict(zip(ch["current_symbol"], ch["isin"]))
    n = yf.download("^NSEI", start=PRICE_FROM, end="2026-12-01", progress=False, auto_adjust=True)
    n.columns = [c[0] if isinstance(c, tuple) else c for c in n.columns]; n.index = pd.to_datetime(n.index).tz_localize(None).normalize()
    nifty = n[["Open", "High", "Low", "Close", "Volume"]].dropna()
    sessions = nifty.index

    def chain(sym):
        out, todo = [], [sym]
        while todo:
            s = todo.pop()
            if s in out: continue
            out.append(s)
            todo += list(rn[rn.new_symbol == s].old_symbol) + list(rn[rn.old_symbol == s].new_symbol)
        return out

    stocks, source, cov_rows = {}, {}, []
    for comp, g in iv.groupby("current_symbol"):
        tried = []
        for t in dict.fromkeys([comp] + list(g.symbol_at_entry) + chain(comp)):
            tried.append(t); d = yf_bars(t)
            if d is not None and len(d) > 100:
                stocks[comp], source[comp] = d, f"yfinance {t}"; break
        if comp not in stocks and comp in isin and isinstance(isin[comp], str):
            d = upstox_bars(isin[comp])
            if d is not None and len(d) > 100:
                stocks[comp], source[comp] = d, f"UPSTOX {isin[comp]} (fallback; not dividend-adjusted)"
        for _, r in g.iterrows():
            sess = sessions[(sessions >= max(pd.Timestamp(r.start), pd.Timestamp(START))) & (sessions < min(pd.Timestamp(r.end), pd.Timestamp(END) + pd.Timedelta(days=1)))]
            have = stocks[comp].index.intersection(sess) if comp in stocks else []
            cov_rows.append(dict(company=comp, at_entry=r.symbol_at_entry, start=r.start, end=r.end, sessions=len(sess), with_bars=len(have),
                                 source=source.get(comp, "MISSING (tried " + ", ".join(tried) + ")")))
    C = pd.DataFrame(cov_rows)
    tot, got = C.sessions.sum(), C.with_bars.sum()
    print(f"companies {iv.current_symbol.nunique()}, spells {len(iv)}; priced {len(stocks)}; member-days {tot:,}, with bars {got:,} = {got / tot * 100:.2f}% "
          f"(H44 needs >= 95%)")
    low = C[C.with_bars < C.sessions * 0.98].sort_values("sessions", ascending=False)
    print("spells under 98% coverage:" if len(low) else "every spell >= 98% covered")
    for _, r in low.iterrows():
        print(f"  {r.company:<12}(as {r.at_entry:<11}) {r.start} -> {r.end}: {r.with_bars}/{r.sessions} sessions  [{r.source}]")
    fb = {k: v for k, v in source.items() if v.startswith("UPSTOX")}
    if fb: print("Upstox fallbacks:", fb)
    pickle.dump({"stocks": stocks, "source": source, "spells": iv[["current_symbol", "symbol_at_entry", "start", "end"]].reset_index(drop=True),
                 "nifty": nifty, "coverage": C, "src_commit": (SRC / "SOURCE_COMMIT").read_text().strip()}, open(RES / "pit_data.pkl", "wb"))
    print("saved", RES / "pit_data.pkl")


if __name__ == "__main__":
    main()
