# 2026-12-22 — bnf_breakout: exit, entry and structure test battery

Written before any result was seen. Do not edit sections 1-5 after the run; add a dated note instead.
Owner's request (Dec 22): "test all we have discussed today".

## 1. Question
Options (BANKNIFTY monthly, bought). Can any of the following turn the bnf_breakout strategy's
expectancy positive, or improve it measurably, net of costs?
- F1 persistence: once a trade is up +X% on premium, does the REST of its path gain or lose on average?
- F2 a resting profit-target sell at +X% premium
- F3 the thesis-broken exit acting intrabar (on the 20-s poll) instead of at the 5-minute bar close
- F4 a wider trail (let winners run)
- F5 dropping the DAYH / DAYL levels (the "buy the extreme" entries)
- F6 a debit spread instead of a naked long option
- F7 a cheap-volatility gate: realised / implied >= 0.70 (descriptive only)
- F8 entering with a limit order at mid instead of paying the ask (descriptive only)
- F9 time-of-day decay vs variance, F10 event moves: NOT testable with current data (see 3)

## 2. Checked against FALSIFIED.md
- "Lowering the 55% target" (Oct 2026, old FnO_T_Bot, real Breeze premiums): every lower target was worse.
  F2 re-tests a target on a DIFFERENT strategy (bnf_breakout: 30-min median hold, index-based exits) with
  new data (452 sessions replay + 45 live trades since Oct 22). Prior is weak because of that entry.
- "17 exit-rule variants ... cutting reds earlier is worse" (old bot). F3 is a variant of cutting reds earlier
  on a different strategy; same caveat.
- "rv_iv via the VIX fallback" is falsified, so F7 uses ONLY implied vol backed out of real live premiums,
  never VIX.
- "Long ATM straddle", "intraday short iron fly at 1 lot": not the same as a directional debit spread (F6).
- Entry direction methods: F5 does not add a direction signal; it removes one level type.

## 3. Data
- BANKNIFTY 5-minute bars, /opt/trading_bot/data/banknifty_5min, 2025-01 .. 2026-12-22 (463 files).
  TRAIN = sessions in 2025, TEST = sessions in 2026 (chronological halves).
- India VIX daily close (Yahoo ^INDIAVIX), used ONLY to scale the replay's implied vol day to day.
- Live champion trades Oct 22 .. Dec 22 2026 (bnf_trades_*.jsonl, 45 trades) and their 20-second premium
  paths (bnf_path_*.jsonl, bid/ask per poll).
- Not available, so not tested: historical option prices (Fyers deletes expired history); the Fyers chain
  snapshots carry OI only (no prices, no IV). F9 needs ATM straddle quotes logged through the day; F10 needs
  event-day implied moves. Both become forward logging proposals, not tests.

## 4. Definitions
Option-level replay (replaces the linear PREMIUM_PCT_PER_INDEX_PCT model, which mis-states premium size):
- Entries: the live decision code (bnf_strategy.evaluate_entry) with the OI gate off (no history), exactly as
  bnf_replay.py. One position at a time, 1 lot of LOT_SIZE=30.
- Strike: ATM rounded to 100. Expiry: last Thursday of the month before 2025-09-01, last Tuesday from then,
  rolled when fewer than MIN_DAYS_TO_EXPIRY=2 calendar days remain (holiday shifts ignored).
- Pricing: Black-Scholes, r = 6%, no dividend, time in calendar years to 15:30 on expiry day.
  Implied vol for a session = k x India VIX (previous close), constant through the session (vega ignored).
  k is calibrated ONCE, before any variant is run, as the median of (IV backed out of each live trade's
  entry premium) / (VIX previous close) over the 45 live trades. It is not tuned afterwards.
- Fills: buy at BS x (1 + 0.00155), sell at BS x (1 - 0.00155) (live half-spread, 0.31% round trip), plus
  fees from bnf_config (brokerage Rs20/order, STT 0.15% on sell, exchange 0.035%, GST 18%, stamp 0.003% buy).
- Baseline exits = live rules: premium stop -25% and target +55% checked on the bar's high/low (stop first),
  then at bar close: force close 15:00, thesis_broken, thesis_stale, ATR trail (1.5 ATR, armed at +0.30%).
- Premium path for F1/F2 = the option's bid at each bar's extreme in the trade's favour (best case inside the
  bar) and at the close; a limit sell at +X% fills when that bid reaches +X%.
- F1 statistic: for every baseline trade whose bid touches +X%, rest = (final net P&L %) - X.
- F2: exit at +X% when touched (before the bar-close exits of that bar).
- F3: exit inside the bar if the bar's low (call) / high (put) crosses the invalidation level; fill at the
  invalidation price plus 0.02% adverse slippage on the index.
- F4: trail ATR multiple 2.5; 3.5; "no trail once armed, hold to 15:00 or stop/target".
- F5: LEVELS = (PDH, PDL, ORH, ORL), everything else unchanged; a different trade set, so compared per session.
- F6: buy ATM, sell an OTM strike in the trade's direction W away, W = 0.5% and 1.0% of spot rounded to 100.
  Same expiry, flat IV across strikes (no skew). Costs per leg; the OTM leg's spread assumed 2x ATM's
  (0.62% round trip). Exits: the same index rules; stop/target on the spread's net value (-25% / +55%).
- F7: rv = annualised std of the last 12 five-minute log returns before entry x sqrt(75 x 252);
  iv = backed out of the live entry premium. Gate passes if rv / iv >= 0.70 (the old bot's threshold, fixed).
- F8: resting buy at (entry ask - half the first poll's spread); filled if any poll's ask <= that within
  60 s or 180 s; unfilled trades are counted as missed (not chased).
- Rupees: P&L in Rs at 1 lot of 30. Uncertainty: day-block bootstrap, 5,000 resamples, seed 7.

## 5. Primary tests and PASS / FAIL bars
Families and variants (k):
- F1 (k=3, X = 5/10/15): DIAGNOSTIC. "Persistence" if mean rest > 0 and "reversal" if < 0, each requiring the
  98.33% CI to exclude 0 on TEST and the same sign on TRAIN. Otherwise "no evidence either way".
- F2 (k=4 on TRAIN, X = 5/10/15/20): pick the X with the best TRAIN mean improvement vs baseline (paired, same
  trades); PASS if that X's TEST paired improvement has a 95% CI above 0.
- F3 (k=1): PASS if the paired improvement is > 0 in both TRAIN and TEST and the TEST 95% CI is above 0.
- F4 (k=3): PASS per variant if paired improvement > 0 in both halves and the TEST 98.33% CI is above 0.
- F5 (k=1): PASS if P&L per session (variant - baseline) > 0 in both halves and the TEST 95% CI is above 0.
- F6 (k=2): PASS per width if paired improvement vs naked > 0 in both halves and TEST 97.5% CI above 0.
- PROFITABILITY BAR (any variant, k = all 13 variants above): mean net Rs/trade > 0 in BOTH halves with the
  TEST CI at 1 - 0.05/13 above 0. Only this bar says "profitable"; the others only say "better".
- F7, F8: descriptive only (live n = 45). No verdict possible; they decide whether a forward shadow is worth it.
- Calibration check (not a test): on the live period, the replay's trades matched to live trades should show
  per-trade correlation >= 0.8 with real pnl_pct; if not, every result is reported as unreliable.
- Minimum n: 30 trades per cohort in each half; a cohort below that is reported as "too few".
- Script: `bnf_breakout/research/battery_2026_12_22.py`

## 6. Result (filled after the run, 2026-12-22 evening)
Pre-registration saved before the run; sha256 of sections 1-5 as written:
de8e8d8a99d94d5897db81734133a3ad658c3d5ebaa416ca86f7a6fd2278a2d9. Full output: run the script (2 min).

- IV calibration: k = 1.011 (BNF IV ~ India VIX; live range 0.77..1.29).
- Calibration check: 41 replay trades matched to live, same exit kind 41/41, corr 0.95 -> OK. But the replay
  is OPTIMISTIC: mean -0.47% of premium vs real -1.16% (about Rs 160/trade at the replay's Rs 22.8k premium).
  Every rupee figure below is likely ~Rs 150-200/trade too kind; comparisons between variants are unaffected.
- Baseline: 506 trades (217 TRAIN / 289 TEST), Rs/trade -48 / -104, win 42%. Random entry, same exits
  (5 seeds): -107 / -101. The entry beat random a little in 2025 and not at all in 2026.
- F1 persistence (rest after first +X%): +5% TRAIN +2.68 / TEST -0.37; +10% +3.78 / -0.98; +15% +6.34 / -2.65
  (premium %). Every TEST CI includes 0, and the sign FLIPS between halves -> no evidence either way.
  Moves persisted in 2025 and reversed in 2026: regime-dependent, not a stable property.
- F2 target: all four targets WORSE on TRAIN (-33..-49 Rs/trade). Chosen +10%: TEST +69, CI [-79,+210] -> FAIL.
- F3 intrabar thesis-broken: -50 / -46 Rs/trade, CI [-117,+22] -> FAIL (worse in both halves).
- F4 trail 2.5 ATR -90/+6, 3.5 ATR -53/+50, hold once armed -55/-30 -> all FAIL.
- F5 drop DAYH/DAYL: per session TRAIN +99 / TEST -34, CI [-217,+153] -> FAIL. Exploratory: DAYH and DAYL are
  negative in both halves (-357/-175, -486/-129) but in 2026 every other level is negative too, and the trades
  that replace them are worse.
- F6 debit spreads: 0.5% wide -268/-280 (CI [-528,-40]), 1.0% wide -217/-243 (CI [-465,-25]) -> FAIL, and
  significantly WORSE than naked. Intraday, a spread's delta is small (~0.07-0.15) so a 0.3% index move barely
  covers four legs' spread and fees. Flat-IV model, no skew.
- PROFITABILITY BAR: no variant profitable; none even has a positive mean in both halves.
- F7 (live, descriptive): rv/iv >= 0.70 kept 16 trades, -Rs 1,106/trade; blocked 29, -Rs 90/trade. The gate
  as defined would have kept the WORST trades: opposite of the old bot. Not worth a shadow.
- F8 (live, descriptive): limit at mid filled 22/45 within 60 s, saving Rs 914 in all (~Rs 40/trade); filled
  and missed trades lost alike. Within 180 s it fills 30/45 and the fills are the losers (-Rs 20,898 filled vs
  +Rs 603 missed): adverse selection. Saving is too small to matter.
- F9, F10: not testable (no intraday option prices, no event implied moves in our data).

Verdict: FAIL on every pre-registered test. Nothing in exits, the level set or the structure turns this entry
into a profitable strategy; the exit stack as shipped is as good as any tested variant.

## 7. Next step
FAIL lines added to FALSIFIED.md. F9/F10 need forward logging (ATM straddle quotes every 5 min; implied vs
realised move around scheduled events) before they can be tested.
