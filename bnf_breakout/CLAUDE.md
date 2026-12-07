# bnf_breakout — ACTIVE paper options strategy, governed by EVALUATION.md

- `EVALUATION.md` was fixed before any forward result. Never rewrite it; a change is a new dated
  amendment section, and an amendment that changes the strategy restarts the n count it names.
- Interim reads: n < 10 closed trades = plumbing only; 10-29 = sanity, no tuning; verdict at n = 30.
  Do not change gates, exits or sizing on a handful of trades.
- `LEARNINGS.md` holds the consolidated review; `research/` the scripts behind each decision.
- Config numbers live in `bnf_config.py` with their origin. Strategy logic in `bnf_strategy.py` is pure
  (no I/O); `bnf_chain.py` is logging only and must never be imported by the strategy (a test asserts it).
- Before pushing: `python tests/test_bnf.py` must show 0 failed, and `python bnf_runner.py --preflight` must pass.
- Fyers limits: 5,000 requests/day and 50/minute. Exits must never wait on optional calls.
- Stock engine PAUSED since 2026-12-07 (EVALUATION.md amendment): restart only on a pre-registered replay on stock 5-minute history.
  The Dec-29 pricing deadline for refused-for-cash setups is closed (rotation study dropped).
