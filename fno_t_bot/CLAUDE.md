# fno_t_bot — PARKED (Oct 21 2026), governed by REBUILD_PLAN.md

- This multi-strategy options bot is parked at tag `v2.0-parked-multistrategy-oct2026` and stopped on EC2.
  The active options work is `../bnf_breakout/`.
- **Read `REBUILD_PLAN.md` before proposing any engine or parameter change here.** Its section 5
  process rules bind: n >= 30 on the affected cohort, at most one parameter change per 20 trades,
  no capital below confidence 60/100, every claim priced on real traded premiums, n and the
  chronological split stated with every result.
- Section 2 of REBUILD_PLAN.md lists dead ends. Do not re-test them without new data.
- Reviving it: the drop-in `/etc/systemd/system/fno_t_bot_auth.service.d/override.conf` must be removed
  first (the auth job otherwise restarts the old bots), and it must not run alongside bnf_breakout:
  together they exhaust the Fyers 5,000/day request cap.
- `live_bot/` at the top level is the old pre-git working copy. Do not edit there and copy across; edit here.
