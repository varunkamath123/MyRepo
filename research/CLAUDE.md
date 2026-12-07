# research — the cross-market ledger (options, futures, stocks, MCX)

## Before running any test
1. Read `FALSIFIED.md`. If the idea (or a close variant) is there, stop and tell the owner what was
   found and when. Re-test only with genuinely new data, and say what is new.
2. Copy `hypotheses/_TEMPLATE.md` to `hypotheses/YYYY-MM-DD-<short-name>.md` and fill it in:
   question, data and dates, exact definitions, primary test, PASS/FAIL bar, number of variants.
   Commit or at least save it BEFORE running the script. The bar may not move after results are seen.
3. Put the script next to the area it belongs to (e.g. `bnf_breakout/research/`, `futures_v2/research/`)
   and name it in the hypothesis file.

## After the test
- Fill in the result section of the hypothesis file: n, both chronological halves, net of costs, verdict.
- FAIL -> add one line to the right section of `FALSIFIED.md` with the date, the key number and the file.
- PASS -> it goes to the `skeptic` agent before anything else, then to a shadow ledger, not to capital.
- Exploratory looks after the primary test are labelled exploratory and need their own pre-registration
  to become a finding.
