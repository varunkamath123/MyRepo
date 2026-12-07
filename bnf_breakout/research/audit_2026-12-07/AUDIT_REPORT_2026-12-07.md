# Audit report: BANKNIFTY / NIFTY-100 option-buying paper strategy

Auditor: Claude (third-party review), 2026-12-07. Scope: the audit pack as delivered (code at 5f9a6dc + logs to the 2026-12-07 close).
Nothing in the pack was modified. Scripts and the one pre-registration written for this audit sit next to this file:
`decomp.py`, `bnf_check.py`, `strong_hot_vol_tax.py`, `2026-12-07-strong-hot-vol-tax.md`.
This is a review of research and code, not investment advice.

## 1. Verdict

The plumbing is sound. The **strategy has no positive expectancy anywhere in the evidence**, and nothing within
"intraday ATM option buying" in this pack points to a change that would make it profitable. The most a config change can
do is **lose less**. Three problems explain most of the recent damage, and all three can be fixed without new evidence:

1. **The stock engine** (-Rs86k, 84% of the champion's loss since Dec 2). About 55% of that is friction, and the rest is
   directionally negative.
2. **The PCR veto's design.** Its z-score has been negative on every scanned bar for six sessions, so since Nov 27 it has
   worked as a "puts only" switch.
3. **Sizing on a score with no information** (conviction, Spearman -0.03), with many concurrent stock positions riding one
   market move.

The one idea I proposed before reading the code, buying straddles on hot-regime days, **fails its pre-registered test**
(section 3, F7). I withdraw it.

## 2. Defects found (plumbing layer)

| # | Defect | Evidence | Severity |
|---|---|---|---|
| D1 | Fyers chain: the cached expiry timestamp is never dropped after a failed call, so every later call repeats the bad request | `bnf_chain.py` lines 301-304: `ts = self._ts.get(key)`; on `data is None` it raises without `self._ts.pop(key)`. `state/status.json`: chain fail 76, last_ok 2026-12-04T15:30, last_error "Please provide valid expiry" | High. Silently disables the only live gate. Fix: pop the cached ts and retry once with discovery (`''`) |
| D2 | Missing chain data PASSES and logs no warning | `OI_ON_MISSING='pass'`; all 3 Dec 7 BANKNIFTY trades (-Rs6,881) show `oi_detail: "no chain data"` | Medium. Make it visible (WARNING + status flag); block after N consecutive misses |
| D3 | The PCR z-score (vs the same time of day, prior 20 sessions) is non-stationary: a drifting PCR keeps z one-signed for weeks | z < 0 on **every** scanned bar Nov 27 - Dec 4 (n = 225 bars, max -0.72). Result: 9 of 10 gated trades were PUTs; the 11 setups it refused were all CALLs (9 on Nov 30, a +0.81% day) | High (design). The gate measures where PCR sits relative to last month, not anything about this hour |
| D4 | The "trail" exit can close at a loss: 1.5 x ATR can be wider than the 0.30% arm distance on wide days | 5 of 12 BANKNIFTY trail exits are negative (-7.5% on Dec 4) | Low. Labelling/design; not a P&L bug |
| D5 | `max_pnl_pct` is floored at 0 on trades that were never above water | 2026-11-06 10:35 and 2026-11-12 11:55: path max -2.06% / -0.93%, logged 0.0 | Cosmetic |

**Verified clean.**
- All 36 BANKNIFTY trades re-priced exactly: gross, costs (the STT rate by date) and pnl_net within Rs1.
- No `exit_priced=false` trades.
- Poll gaps: median 22 s, maximum 50 s. No poll ever reached -25%, so no stop was skipped.
- BANKNIFTY option spread on 5,446 polls: median 0.31%.
- No look-ahead in `evaluate_entry`: PDH/PDL and the regime come from prior sessions only; ORH/ORL are used only once i >= 5.
- Tests: 749 passed.
- Replay reproduces the brief: n=498, mean -0.069%, beats 7 of 10 random seeds.

## 3. Findings (evidence layer)

| # | Finding | Effect and uncertainty | Notes |
|---|---|---|---|
| F1 | Entry ~= random | Replay -0.069% vs random -0.076% (seed range -0.087..-0.059), 452 sessions, in-sample | The in-sample replay should flatter the strategy, and it still does not beat random |
| F2 | Stock loss decomposition (139 trades) | Net -86,288 = mid-to-mid -38,988, minus est. spread 33,310, minus fees 13,990. Mid-to-mid -0.63%/trade, day-bootstrap [-0.99, -0.28] | Friction ~55%, direction/theta ~45%. Only 4 days, so the CI is optimistic |
| F3 | Tighter spreads do not rescue stocks | Lowest spread tercile (0.41-0.86%) had the WORST mid-to-mid, -1.96% (n=46) | A spread cap alone is not a fix. Exploratory |
| F4 | Thesis-broken exits are the whole loss | Stocks: broken -88,474 (36 trades; max favourable only +1.15%), stale -22,349, trail + force +24,535. BANKNIFTY: broken -24,398 | Broken trades are wrong from the first bar, not shaken out |
| F5 | DAYH/DAYL levels are the worst in three samples | Replay -0.092 / -0.099 vs -0.039..-0.064 for the others; live BANKNIFTY DAYL -4.3%/trade, PDH -4.4%; stocks DAYH/DAYL mid -2.4% vs OR/PDL ~0 (35 trades, -29.6k) | Looked at after seeing results, so exploratory. Even the best level is negative after costs in the replay |
| F6 | Conviction carries no information | Stocks Spearman -0.035 (p=0.69, n=139); the pre-registered rule (>= 30 trades, CI includes 0) is MET | The rule says: revert to flat sizing |
| F7 | A strong hot regime does not remove the vol tax (pre-registered today) | NIFTY realised/VIX-implied after prev rv > 1.25 x median: 0.871, month-block CI [0.815, 0.927], halves 0.807/0.923. **FAIL**. Context: all days 0.823, > 2x 0.913 [0.79, 1.04] | Long vol on the regime signal is dead; adds a line to FALSIFIED.md |
| F8 | Eras | Ungated (Oct 22 - Nov 26) 26 trades, +2,519 (driven by the Oct 28 - Nov 11 rally); PCR-gated 10 trades, 0 wins, -18,411 | Too small to separate the gate from the market, but consistent with D3 |
| F9 | Turnover | Rs32.1L of stock premium bought in 4 sessions on a Rs3.5L book; 62 of 139 stock entries share a bar with another entry | Effective sample is about 4 days, not 139 trades |
| F10 | Drawdown | Champion -29.3% of the book since Dec 2 | EVALUATION.md rule 4 paused the Rs50k book at -30%; the champion has no equivalent line, and is 0.7 points from it |

**Number of things looked at:** 1 pre-registered test (F7). Descriptive cuts: 4 exit kinds, 3 spread terciles, 6 levels, 4 days,
2 eras, plus the PCR z by day. Every cut except F7 is exploratory.

## 4. Ranked proposals

Ranking is expected rupee impact x how testable the proposal is. Items 1-4 are risk and bug fixes, which the rules allow now.
Items 5-6 are experiments.

1. **Pause the stock engine.** *Hypothesis:* it has no edge and costs ~2.2% of premium per trade.
   *Evidence:* F2, F3, F9, and the 60-trade review that is due. The review has no action rule, so write one now:
   "pause if the day-resampled CI of net pnl_pct lies wholly below 0". It does ([-2.52, -1.86]).
   *Restart test:* only after a pre-registered replay on stock 5-minute history (not in the pack), net of the measured spreads.
2. **Fix D1 and D2.** Pop the cached expiry on failure and retry with discovery; WARNING plus a status flag on every missing
   chain; mark Dec 7 trades as ungated. *Test:* a unit test that makes the second call succeed after a failure. No sessions needed.
3. **Flat 1-lot sizing.** Apply the pre-registered conviction rule (F6). This is not a strategy change: the BANKNIFTY verdict
   statistic is already size-neutral (pnl_pct).
4. **Switch the PCR veto off** (back to shadow). *Why:* D3 is a design defect, not a tuning result. The gate is
   one-signed for days at a time, so it is a disguised trend bet that the research already says has no information.
   *Alternative if the owner wants to keep a PCR input:* use the change in PCR over the last hour (stationary), in shadow.
   Judge it by the existing refused-vs-allowed rule after 20 setups.
   *Consequence:* the n=30 count restarts again (amendment).
5. **Paper challenger: LEVELS without DAYH/DAYL** (`LEVELS=('PDH','PDL','ORH','ORL')`).
   *Hypothesis:* mean net pnl_pct improves vs the champion on the same days.
   *Problem:* the 452-session replay already showed this split, so the replay is not a clean test. The fast clean test is
   **NIFTY (or SENSEX) 5-minute history from Jan 2025** (not in the pack), replayed with the same code and pre-registered:
   PASS if mean(no-DAY) minus mean(all levels) > 0 with a day-block CI above 0, in both halves.
   A forward-only test needs ~150 trades per arm (per-trade sd ~0.22% of spot, to detect +0.05%), about 200 sessions.
   *Expectation:* it lowers the loss but does not make the mean positive (PDH alone is -0.039%).
6. **Exits for convexity, as a shadow only.** The owner's "scale of wins" goal and the observed payoff point the same way:
   winners average +4 to +6%, losers -8 to -9%.
   *But:* 17 exit variants were already falsified on real premiums, and exits cannot create an edge from a zero-edge entry.
   Do it only as a pre-registered replay on held-out data (NIFTY 5-minute) with the candidate set fixed in advance
   (e.g. no 55% target + trail 2.5 x ATR + no stale rule) and a multiple-testing correction.

**Not proposed, and why:**
- Long straddles on hot days: F7 FAIL.
- A tighter stock spread cap: F3.
- Rotation: conviction has no ranking power (F6).
- `DIRECTION='away'`: still worth a paper challenger by the brief's own research (-0.062 vs -0.102), but it is negative
  too, so it is a "lose less" item. It ranks below 5 because it needs its own replay first.

## 5. What would actually change profitability (the owner's question)

Inside "intraday ATM option buying", the evidence leaves no path to a positive mean:
- Direction is unpredictable from everything tried, with a payability ceiling even for a perfect oracle.
- Realised vol is below implied in every year and in every regime cut tested, including today's.
- Friction is 0.3% (BANKNIFTY) to ~2% (stocks) of premium per round trip.

The only structure in the pack with a positive, both-halves estimate is on the **selling** side: a NIFTY condor with ~1.5% wings,
+0.036%/week, CI -0.003..+0.074, from a flat-vol proxy, not real quotes. The owner has parked selling, and that is the owner's
decision to revisit or not.

If buying stays the rule, the honest aim of the next 2-3 months is:
- stop the avoidable losses (items 1-4);
- let the BANKNIFTY verdict reach n=30 cleanly (~14 more sessions at the gated rate, longer if the veto is restarted);
- get held-out 5-minute data (NIFTY/SENSEX) so that proposals 5-6 can be judged without waiting a year.
