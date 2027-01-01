# 2027-01-01 — bnf_breakout buying: pay less volatility premium (strong-hot gate, ITM strike)

Written before any result was seen. Do not edit sections 1-5 after the run; add a dated note instead.
Owner's request (Jan 1 2027): "tweak the strategy in a way you see fit for option buying".

## 1. Question
Options (BANKNIFTY monthly, bought). Does either change reduce the buyer's cost enough to improve the strategy:
- A: trade only after a STRONG hot session (yesterday's realised vol >= 1.25 x its 60-session median) instead of > median;
- B: buy a strike about 1% in the money instead of ATM (less time value per unit of delta, so less volatility premium paid);
- A+B together.

## 2. Checked against FALSIFIED.md
- "Long vol on a STRONG hot regime" (Dec 7 2026): realised/implied 0.871, the tax narrows but never flips. That is a
  DAILY straddle test; A asks whether the narrower tax plus fewer trades improves THIS strategy's net P&L. Prior: weak.
- Dec 22 battery: exits, level removal, debit spreads all failed. A and B are neither (gate strength, strike choice).
- The Dec 7 regime-gate review found "yesterday > 1.25 x median" passes for bigger next-session moves (+0.30 pts of ~1.4).

## 3. Data
Same as the Dec 22 battery: BANKNIFTY 5-min bars 2025-01 .. 2026-12-31, India VIX daily; TRAIN 2025, TEST 2026.

## 4. Definitions
Identical to research/hypotheses/2026-12-22-bnf-exit-entry-structure-battery.md section 4 (option-level BS replay,
k = IV/VIX recalibrated the same way on the live trades to date, live half-spread and fees, live exits), except:
- A: the day's `hot` flag = hot_ratio >= 1.25 (hot_ratio = yesterday's session rv / median of the 60 before).
- B: strike = ATM moved 1% of spot into the money, rounded to 100 (call: below spot; put: above).

## 5. Primary test and PASS / FAIL bar (k = 3)
- A and A+B change the trade set: compare P&L per SESSION (variant - current), day-block bootstrap.
- B keeps the entries: paired per-trade difference.
- PASS per variant: improvement > 0 in BOTH halves AND the TEST 98.33% CI (1 - 0.05/3) above 0.
- PROFITABLE only if mean Rs/trade > 0 in both halves with the TEST 98.33% CI above 0.
- Minimum n 30 trades per half; fewer -> "too few".
- If nothing passes, the live strategy is left unchanged and that is the recommendation.
- Script: `bnf_breakout/research/battery_2027_01_01.py`

## 6. Result (filled after the run, 2027-01-01)
469 sessions (2025-01-31 .. 2026-12-31), 51 live trades for calibration, k = 1.032.
- Current: 217/295 trades, Rs/trade -50 / -87, win 41%.
- A strong-hot: 83/157 trades, Rs/trade -163 / -403; per session TRAIN -12, TEST -154, CI [-405,+93] -> FAIL (worse).
- B 1% ITM: Rs/trade -51 / -106; paired TRAIN -2, TEST -19, CI [-91,+63] -> FAIL (no change; premium Rs 32.9k vs 23.2k).
- A+B: Rs/trade -218 / -483; per session -33 / -205, CI [-457,+36] -> FAIL.
- No variant profitable. Fewer, "stronger" days picked WORSE trades, not better: the bigger next-day range the gate
  predicts is already priced (the Dec 7 finding, confirmed at the strategy level). ITM changes nothing.
Verdict: FAIL on all three. Live strategy left unchanged.

## 7. Next step
PASS -> deploy as a paper change with an EVALUATION.md amendment (owner asked for a tweak); FAIL -> FALSIFIED.md line.
