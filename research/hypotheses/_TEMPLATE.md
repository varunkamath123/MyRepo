# YYYY-MM-DD — <short name>

Written before any result was seen. Do not edit sections 1-5 after the run; add a dated note instead.

## 1. Question
One sentence. Which market (options / index futures / stock futures / cash / MCX)?

## 2. Checked against FALSIFIED.md
Closest existing entry, and why this is different (new data, new structure, new market).

## 3. Data
Source, instruments, date range, bar size. Train/test or chronological halves. Known gaps.

## 4. Definitions
Signal, entry, exit, sizing, costs used (from root CLAUDE.md). Exact enough to re-implement.

## 5. Primary test and PASS / FAIL bar
- Statistic and threshold (e.g. net expectancy > 0 in BOTH halves, placebo p < 0.05/k, PF > 1.2).
- Number of variants k that will be looked at: ___
- Minimum n: ___
- Script: `path/to/script.py`

## 6. Result (filled after the run)
n, each half, net of costs, placebo / baseline, verdict PASS / FAIL.

## 7. Next step
FAIL -> line added to FALSIFIED.md. PASS -> skeptic agent, then shadow ledger.
