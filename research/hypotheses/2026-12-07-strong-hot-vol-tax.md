# Pre-registration: does a STRONG hot regime remove the buyer's vol tax? (written 2026-12-07, before running)

Question: long_history_review.py found realised |move| / VIX-implied move = 0.86 after a hot session (all 2012-26).
The brief's proposed extra gate "yesterday vol > 1.25 x median" passed on next-session RANGE. Does it also lift the
1-session ratio to >= 1 (the level at which a long-vol buyer stops overpaying)?
Why this is not a re-test: the strong-hot condition was not evaluated against implied vol; only on range.
Data: data/nifty_daily.csv + data/vix_daily.csv (Yahoo), 2012-01-01 .. 2026-12-01 (VIX file ends there).
Definitions (copied from long_history_review.q2, unchanged): rv = 100 ln(H/L); prior_med = 60-session median of rv
ending the session before; ret = 100 ln(C/C_prev); implied = 0.798 x VIX_prev / sqrt(252); ratio = |ret| / implied.
Condition: the PREVIOUS session's rv > 1.25 x its prior_med.
Primary test (one): mean ratio on condition days. Month-block bootstrap (10,000 draws) 95% CI.
PASS: CI lower bound > 1.00 AND mean > 1.00 in both halves (2012-2018, 2019-2026). Otherwise FAIL.
Variants looked at: 1 primary. Printed for context only (not judged): all days, hot (>1x) days, and a 2x threshold.
Caveat stated up front: NIFTY/VIX stands in for BANKNIFTY (no BANKNIFTY IV history), close-to-close includes the
overnight gap an intraday holder does not get, and the 0.798 x VIX/sqrt(252) conversion ignores skew and term structure.

## Result (2026-12-07)
Script: strong_hot_vol_tax.py. n = 1098 condition days, 2012-01-03 .. 2026-12-01.
Mean ratio 0.871, month-block 95% CI [0.815, 0.927]; halves 0.807 (2012-18) / 0.923 (2019-26). **FAIL.**
Context (not judged): all days 0.823; prev > 1.0x 0.860; prev > 2.0x 0.913 [0.788, 1.035].
