# How this strategy will be judged

Fixed on 2026-10-21, **before any forward result exists**. If the verdict rule is
decided after seeing results it is worthless, so this file is not edited to fit
what happens. A change to it is a new, dated section below, never a rewrite.

## What is being tested

*H0:* this strategy's net P&L per trade is no better than a random entry under the
same exits. *H1:* it is better, and positive.

The honest prior, from `LEARNINGS.md` and `research/`, is **H0**. In-sample replay
over 420 sessions gave the strategy −0.083% of spot per trade (n = 197, win 26%)
against −0.076% for random entry (10 seeds, range −0.088% to −0.057%); it beat 3 of
10 random seeds. The value of running it is a *clean forward verdict*, at ₹50,000
of paper risk and well under 1,000 API requests a day, not an expectation of profit.

## The sample

Replay frequency is ~0.47 trades per session (the entry gates are strict by
design). **n = 30 closed trades therefore takes roughly 64 sessions, about three
months.** That is the price of a verdict that means something. Interim reads:

| closed trades | what it may be used for |
|---|---|
| 1 – 9 | nothing about performance. Confirm the plumbing: fills at ask/bid, costs, logs reconcile, no API-budget alarm. |
| 10 – 29 | sanity only: are setups firing at roughly the replay rate; are exits the expected mix? No tuning. |
| 30 | **the verdict below** |
| 60 | second look if the verdict was inconclusive |

## The verdict at n = 30 closed trades

Computed on net rupee P&L per trade (after costs and the ask/bid fills), with a
bootstrap 95% confidence interval of the mean.

- **PASS** — the CI lower bound is above zero, **and** both chronological halves
  have a positive mean. Only then is the thesis worth taking seriously, and even
  then the next step is a larger paper run, not live money.
- **FAIL** — the mean is at or below zero, **or** the CI upper bound sits below the
  replay's random baseline. Retire the thesis. Do not respond by loosening gates.
- **INCONCLUSIVE** — anything else. Continue to n = 60 with no changes, then decide
  by the same rule.

A mean that is positive but whose CI includes zero is **not** a pass. The old
system's `rv_iv` finding looked like a p-value of 4.9e-77 and was really n = 234.

## Rules while it runs

1. **No config change before n = 30** except fixing a demonstrable bug. Each change
   resets the clock for what it touches.
2. After n = 30, at most **one change per 20 trades**, and only the change the
   diagnosis below points at.
3. A change that was suggested *by* the paper results must be checked on the
   replay's held-out period before it is adopted.
4. **Pause** if the book falls below ₹35,000 (−30%), and say so.

## Config problem or strategy problem?

That is why the two live in separate files. The decision log
(`bnf_decisions_<date>.jsonl`) records every bar's gate states, and the replay
(`python bnf_replay.py`) prints which gate is the *only* one failing most often.

| observation | it is a… | look at |
|---|---|---|
| far fewer setups per session than the replay's ~0.47 | **config** | the gate that is the only failure most often (replay: `coil`, `regime`, `volume`) |
| setups fire, but exits are mostly `thesis_stale` / `thesis_broken` | **strategy** | the thesis: price is not following through |
| setups fire, direction right, still losing | **config** | `HARD_STOP`, `TRAIL_ATR_MULT`, `THESIS_CONFIRM_*`, sizing |
| profitable only with `DIRECTION='away'` | **strategy** | research found pressing toward a level (−0.102%) worse than away (−0.062%); flip it only with the replay as evidence |
| good paper result, bad cost line | **config** | `SLIPPAGE_PCT`, entry timing, lots |

## What would change my mind

A PASS at n = 30 would overturn the conclusion of `LEARNINGS.md` #1–#3, and would
be surprising. A FAIL is the expected outcome and is a *useful* one: it closes this
family of ideas on a forward sample instead of an in-sample one.

## Amendment 2026-10-22: OI / PCR entry gate (added at the owner's direction)

**What changed.** An entry now also needs the option chain to agree with the trade:
(a) PCR, z-scored against the same time of day on the previous 20 sessions, must lean the
trade's way (CALL: PCR above its own norm; PUT: below), and (b) the biggest OI wall in the
trade's path (call OI for a CALL, put OI for a PUT, within 1.5%) must be at least 0.5% away.
No snapshot, or one older than 20 minutes, **blocks** the entry (`OI_ON_MISSING='block'`).

**Evidence against it, stated up front.** `research/oi_pcr_adx_study.py` found no directional
information in PCR, max-pain or skew, so the PCR half is an untested prior, not a finding.
The wall half cannot be backtested at all (no historical per-strike OI). The replay therefore
runs with the gate OFF and its numbers do not describe the live strategy any more.

**Consequences for the verdict.**
- Rule 1 applies: this is a config change, so the clock restarts. Only 1 trade existed.
  Trades from 2026-10-22 count toward the n = 30.
- The gate can only remove trades, so n = 30 will take longer than ~64 sessions.
- Every setup it blocks is logged in `bnf_decisions_<date>.jsonl` with a `shadow` record
  (would-be direction, thesis, entry price), so the gate itself can be scored: did the trades
  it refused do worse than the ones it allowed? Judge it that way, not by total P&L alone.
- If the gated book is no better than the ungated shadow over 30 setups, switch it off.

## Amendment 2026-10-24: OI gate switched to SHADOW (owner's call)

`OI_GATE_BLOCKS = False`. The gate is still evaluated on every bar and its verdict is recorded
(`oi_would_block` on each decision and on each trade's thesis), but it no longer refuses entries.
Why: on Oct 23 (-1.2% day) the 'wall' rule blocked all 7 PUT setups, and the wall was a modest
54,000 strike (26k put OI = 4.9% of total, 1.6x the next strike) with no size floor. Blocking left
almost no trades to measure. The PCR half is also coincident rather than leading (PCR changes
correlate 0.50 with the same snapshot's index move, 0.25 with the next).
Consequence: the live trades are the ungated strategy again, so trades from this date count toward
n = 30 as the base strategy. At the verdict, split the trades by `thesis.oi_would_block` and compare
their P&L; only then decide whether the gate should block.

## Amendment 2026-10-27: volume gate OFF (owner's call)

`VOLUME_MODE = 'off'`. Evidence (`research/volume_study.py`; replay on the 322 sessions that have volume):
gate on n=200, -0.089%/trade; gate off n=268, -0.086%; random entry -0.080%. The mean does not move; trades
rise 34%. Volume forecasts the next hour's RANGE weakly (rank rho ~0.17, both halves positive, but 0.34% -> 0.39%
low -> high) and DIRECTION not at all (a big-volume bar's direction continues -2.4 bps, 46% hit).
This is a config change, so the n = 30 clock restarts (1 trade existed). The live strategy is now:
coil + key level + hot regime, OI gate in shadow.

## Note 2026-10-28: OI gate skips on the nearest series' expiry day (logging/shadow only, no trade effect)

Oct 27 was the monthly expiry. NSE's feed (jugaad/nse_oi) returns only the NEAREST expiry's rows, so on
expiry day the chain is the series that is expiring, while the bot trades the next monthly. That chain's
PCR and IV collapse through the day (PCR 0.80 -> 0.60, ATM IV 20.7 -> 5.3), which produced a PCR z of -3.4
and a 'wall' that were artefacts. `OI_SKIP_ON_EXPIRY_DAY=True`: the gate passes and says why. The gate is
in shadow, so no trade is affected; the shadow verdict for the Oct 27 13:45 trade (`oi_would_block=true`)
is an artefact and must be excluded when the shadow record is scored.

## Note 2026-10-28: the OI gate now reads the BROKER's chain (owner's suggestion)

`OI_SOURCE='fyers'`: the gate's PCR and OI walls come from Fyers' option chain for the series the bot trades
(the next monthly on the nearest series' expiry day), ~77 calls/day from the API budget (label `chain`).
NSE is still recorded in parallel (`bnf_chain_<date>.jsonl`) because only NSE has IV and skew. Fyers' PCR is a
different quantity from the NSE PCR in `oi_intraday.jsonl` (traded series, all strikes), so it has its own
history, starting empty: the PCR condition shows 'warming up' (passes) until 10 sessions exist; walls apply
immediately. The gate is still in shadow, so no trade is affected. Shadow verdicts logged before 2026-10-29
used the NSE nearest-series chain; do not pool them with later ones without noting the source.

## Note 2026-11-05: stale-rule shadow arm (owner's request) - no effect on the live trades

`bnf_shadow.py`, `SHADOW_STALE_ENABLED=True`. Every trade the STALE rule closes is also followed as if it
had stayed open, managed by every other rule (premium stop/target, thesis-broken, ATR trail, 15:00
force close). It places nothing, never touches the real position or trade log (a test asserts the real
trades are identical with it on or off), and uses non-essential API calls only.

Why: Nov 5 the stale rule closed two CALLs for +1,252 and +9 on a day the index rose 1.2%; the model puts the
first at about +12,400 had it run. Earlier it saved Oct 29 (about -1,600 avoided) and Nov 3 (about -2,400).
One day settles nothing; the forward record can.

HOW TO READ IT. `bnf_shadow_<date>.jsonl`: per stale-closed trade, `real` (the stale result) beside `shadow`
(what the other rules did), `delta_vs_real`, and - because only one position is held at a time - the real
trades that opened while the shadow ran (`real_trades_during_shadow`, `real_pnl_during_shadow`) and
`delta_vs_real_incl_overlap = shadow - (stale trade + those later trades)`. Judge the rule on the INCLUDING-
overlap column. Pre-registered: review at 20 stale-closed trades; the stale rule is judged worth keeping only
if the sum of `delta_vs_real_incl_overlap` is <= 0 with a bootstrap CI that does not lie wholly above 0 and
both chronological halves agree; if it lies wholly above 0 in both halves, the rule is costing money and
the removal proposal goes to the owner (a rule change restarts the n = 30 count).

## Note 2026-11-09: profit-wait shadow arm (owner's idea) - no effect on the live trades

`ProfitWaitShadow`, `SHADOW_PROFIT_WAIT_ENABLED=True`. It follows EVERY real entry from the moment it opens. While the
position has not been net profitable (after round-trip costs, judged at a premium poll) the stale, thesis-broken
and trail rules do not close it; once it has been, the existing rules apply exactly as normal. Always on: the 25%
premium hard stop, the target, and the 15:00 force close. Virtual: no orders, real trades untouched (a test asserts
the real trades are identical with every shadow arm on or off).

Replay evidence (`research/profit_wait_study.py`, 430 sessions, realistic 30%/1% leverage, 'profitable' = a bar
closes beyond the 0.08% cost): as built -0.073%/trade; profit-wait -0.047%/trade (CI [-0.084,-0.011]), win rate
30% -> 58%, but average loss -0.18% -> -0.30% (payoff ratio 1.00 -> 0.46) and worst trade -0.74% -> -0.91%.
Paired session-level gain +0.0237% (CI [+0.0048,+0.0438]), positive in both halves. It turns small losers into small
winners; it does NOT raise the size of the winners, and expectancy stays negative. A replay cannot see premium
paths, so this is a reason to run the shadow, not to adopt the rule.

HOW TO READ IT. `bnf_shadow_<date>.jsonl`, records with `arm: profit_wait`: per real trade, `real` beside `shadow`,
`delta_vs_real`, and the real trades that opened while the shadow ran (`delta_vs_real_incl_overlap`).
Pre-registered: review at 20 profit-wait shadows. Adopt (a rule change; restarts the n=30 count) only if the sum of
`delta_vs_real_incl_overlap` is > 0 with a bootstrap CI lower bound > 0 AND both halves are positive AND the single
worst shadow loss is tolerable at the live lot size. Otherwise keep the exits as built.

## Note 2026-11-11: early-entry shadow arm (owner's request) - no effect on the live trades

`EarlyEntryShadow`, `SHADOW_EARLY_ENTRY_ENABLED=True`, `COIL_GATE_ENABLED` (live stays True). A virtual copy of the
strategy with ONE change: the coil gate is off, so it can enter from the first allowed bar (09:55; the live strategy
cannot before ~10:30 because the coil needs 15 bars) and does not need price to compress. Everything else is the live
strategy's: window, regime and level gates, 'toward' direction, exits, one position at a time, 2 trades a day, 30-min
cooldown after a loss; 1 lot at the ask, exit at the bid. OI gate not applied. It enters whether or not a real
position is open and records whether one was. No orders; real trades untouched (a test asserts they are identical
with every shadow arm on or off).

Why: Nov 11 the real entry came at 11:15 (+Rs1,304) while a CALL at ~10:20 would have made about +Rs6,800 by the same
exits. `research/earlier_entry_review.py` checked all 16 live trades with the same model: earlier same-side entries
existed for every trade; for the 10 profitable trades the earliest candidate beat the real trade in 2 of 10 (mean real
Rs+2,047 vs earliest Rs+1,045); for the 6 losers in 3 of 6 (mean real Rs-1,236 vs earliest Rs+277). Across 269 earlier
candidates: mean Rs+752, win rate 41%; same side as the real trade Rs+1,425, opposite side Rs-732. The live window was a
+7.5% trend, so this is not evidence; the 422-session replay of the idea (open-break entries) averaged -0.059% a trade vs
-0.101% for random.

HOW TO READ IT. `bnf_shadow_<date>.jsonl`, records `early_entry_shadow` (and `_abandoned`). Tags: `coil_value` (None = the coil
could not yet be computed), `coil_would_pass`, `real_position_open_at_entry`. `research/payoff_review.py` reports the arm's
expectancy, the three coil groups, and the per-session difference (early minus real). Pre-registered: review after 20
sessions. Consider dropping the coil gate (a rule change; restarts the n=30 count) only if the per-session difference
(early minus real) has a bootstrap CI lower bound > 0 AND both halves are positive AND the arm's own expectancy per trade
is not wholly below zero. The 'before the coil can be computed' and 'gate would have refused' groups are the ones
that decide it: they are the trades the live strategy does not take.


## Amendment 2026-11-26: the PCR half of the OI gate REFUSES entries again (owner's call)

**What changed.** `OI_GATE_BLOCKS = True`: an entry is refused when the PCR z-score (same time of day, prior 20
sessions) disagrees with the trade's direction. The wall rule is still evaluated and written to the trade/decision log
but no longer vetoes (`OI_WALLS_BLOCKS = False`). Missing chain data now PASSES (`OI_ON_MISSING = 'pass'`) so a feed
outage cannot stop trading; those trades are marked `no chain data` / `pcr n/a` and are excluded from the gate's score.
The shadow arms are unchanged (early-entry keeps the OI gate off by design).

**Why.** Live, since the PCR history warmed up (first PCR z available Oct 27; every disagreement seen is Nov 19 or later), trades the PCR
read "DISAGREES" on went 1 winner of 5, -Rs8,608; trades it agreed with or passed went 8 of 15, +Rs9,056. The wall rule's
"would block" trades netted +Rs1,507 (4 of 7), including the largest winner, so it does not get a veto.

**Evidence against it, stated up front.**
- Five trades, all but one a loss, all in one 6-session stretch, and the slice was chosen AFTER seeing the results.
- research/oi_pcr_adx_study.py (121 sessions) found no directional information in PCR, and the history test of the whole gate
  moved the mean not at all (gate on n=200 -0.089%/trade; off n=268 -0.086%; random -0.080%).
- Rule 3 above (check a change suggested by paper results on a held-out period) cannot be met: there is no PCR history older
  than the recorder.
- Rule 1 (no config change before n = 30) is overridden by the owner, as on 2026-10-22 and 10-24.

**Consequences for the verdict.**
- This is a strategy change. The count for the GATED configuration starts at 0 on 2026-11-27. The 25 trades since Oct 27 and the
  26 since Oct 22 are the record of the ungated strategy and are not pooled with it.
- The gate only removes trades, so reaching 30 takes longer.
- Applied retroactively to the live record the PCR rule would have removed 5 trades (-Rs8,608), but removing a trade changes later
  entries the same day (cooldown, second trade), so that is a bound, not a forecast.
- Review: at 20 gated trades, compare the setups the gate refused (logged with direction and thesis in bnf_decisions, scored by
  research/oi_gate_shadow.py) against those it allowed. If the refused setups did no worse than the allowed, switch it off.
  The wall rule is judged on the recorded verdicts the same way before it is ever allowed to veto.

## Amendment 2026-11-27: overnight carry shadow arm (owner's request; research only, no effect on any trade)

**What it is.** `bnf_overnight.py`, a virtual arm that places no order. Every session at 15:20 it records the ATM
straddle (and a +-500-point wing strangle) of the contract the strategy trades; the next session it re-quotes the same
contracts at 09:16, 09:20, 09:30, 10:00, 11:00, 15:00 and 15:25. One record per carried night (`bnf_overnight_<date>.jsonl`,
kind `overnight_carry`) holds the P&L of ce / pe / straddle / strangle, LONG and SHORT, at the real bid/ask with exact
round-trip costs, the same at mid (the difference is the spread), the official close -> official open change per contract,
VIX and index at both ends, the weekday / nights held / days to expiry, and the 5-level depth of the ATM legs at the primary
entry and exit (top size, how a 1-lot and a MAX_LOTS order would walk the book, open interest, circuit limits, tick size).
About 15 API requests a day, all non-essential. Review: `research/overnight_review.py <logs>`.

**Why.** Overnight option holding cannot be backtested (Fyers delists expired contracts; the owner chose not to use Breeze;
the dominant overnight factor, IV moving between close and open, is not in Black-Scholes). A rough calculation on 338
sessions (weekday overnight gap std 0.47% vs 0.66% intraday; ~16% IV, ~30 DTE) says a long ATM option should lose about 1% of
premium a night net of gamma, i.e. slightly negative before spread, and is far too noisy to resolve with a few dozen nights.
That is a prior, not a result.

**Pre-registered rule (so the 7 exit times and 8 structures cannot be mined).**
- Only the PRIMARY pair, entry 15:20 -> exit 09:20, and only straddle long, straddle short, ce long, pe long are judged.
- Below 60 carried nights, or fewer than 10 that crossed a weekend/holiday: DESCRIPTIVE ONLY, no decision.
- At >= 60 nights and >= 10 weekend nights a side is "worth a live test" only if the bootstrap 95% CI of its mean net P&L
  per night is above 0 AND both halves of the record are above 0.
- Everything else printed (other exit times, strangle, entry ladder) is EXPLORATORY. A different pair can be judged only on
  sessions recorded after it was chosen.
- Short results exclude margin and cannot show tail risk; a pass on the short side is a prompt to study margin and the tail
  (the largest overnight gaps in the history are +4.8% and -4.2%), never a reason to sell premium.

**Facts found while building it (live Fyers, after hours).** The ATM BANKNIFTY option book is thin: 30 units (one lot) at the
best bid and ask, then 30 at each next level; the spread on a ~Rs1,500 option is 0.5-0.8%. A one-lot ATM straddle costs about
Rs80,000 of premium, above the whole paper book, so a live version at this capital means a single leg or a wider strangle.
Overnight holding needs the NRML product (INTRADAY/MIS is squared off by the broker). The pre-open session (09:00-09:08) is not
sampled: the runner is idle then, and whether Fyers serves option quotes in pre-open is unverified.

**Consequences.** None for the verdict on the real strategy: the arm never touches the position, state or trade log (a test
asserts the real trades are identical with it on or off).

## Amendment 2026-12-01: NIFTY weekly premium shadow (selling side), and an STT correction

**What.** A fourth virtual arm, `bnf_premium.py`, owner's request for "a strategy that scales with capital". Every session at
15:20 it reads the NIFTY weekly chain (nearest expiry at least 1 calendar day away; on expiry day, next week's) and opens,
virtually, four structures sized from the ATM straddle's mid price S: straddle, strangle at ATM +- S, iron fly (straddle + wings
at +- S) and iron condor (strangle + wings 200 points beyond). Every leg is marked every 5 minutes to expiry (one request for all
open legs; the full quote set is logged to `bnf_premium_path_<date>.jsonl` so any exit rule can be replayed). One
`premium_result` record per position: both sides of every structure at the expiry-day 15:20 mark, at the next session's 09:20
(the overnight piece alone), and under a take-profit +50% / stop -100%-of-credit rule, all at real bid/ask with exact costs; the
maximum loss of the defined-risk structures; path extremes; implied vs realised move. About 80 requests a day, non-essential.
Review: `research/premium_review.py <logs>`.

**Why.** The long-premium record in this project has one structural explanation: 90.7% of the old bot's entries bought
volatility the index did not deliver (median 34% overpayment), and even a perfect direction call leaves 70-75% of BANKNIFTY
entries unable to reach break-even. The seller is paid that gap. NIFTY weekly is the deepest index-option market here, so it is
the side and the market that could take more capital. A 6-session phantom short iron fly (Oct 2026, old bot, LTP-marked,
intraday) exists but is far too small to say anything. Expired contracts cannot be fetched from Fyers and the owner chose not to
use Breeze, so the measurement is forward only.

**Pre-registered rule.**
- Judged: iron condor SHORT, 15:20 entry -> 15:20 close on expiry day. Nothing else.
- Evaluable at >= 60 entries over >= 12 distinct expiries (about 12 weeks). Before that: DESCRIPTIVE ONLY.
- "Worth a small live test" only if the 95% CI of mean net P&L per entry is above 0 (bootstrap resampling WHOLE expiry weeks,
  since entries into one expiry share its outcome) AND both chronological halves (by expiry) are above 0.
- Every other structure, side, exit and DTE cut is exploratory; a different choice is judged only on entries after it is made.
- A pass means a small live test with the maximum loss fixed in advance, never sizing up: the sample will rarely contain a crash
  week, and the naked straddle/strangle have no loss cap.

**STT correction (bug fix, applies to every arm and the real strategy from 2026-12-01).** `STT_SELL_PCT` was 0.10%; the rate on
option sell premium has been 0.15% since 2026-04-01 (Budget 2026). Costs were understated by ~Rs18 per BANKNIFTY round trip
(~Rs500 over the 28 trades since Oct 22). Past records are not rewritten; the 30-trade verdict should subtract ~Rs18 x n.

**Consequences.** None for the verdict on the real strategy beyond the STT note: the arm never touches the position, state or
trade log (a test asserts the real trades are identical with it on or off).

### Result 2026-12-01: GARCH "buy volatility when it is cheap" - FAILED (research/garch_vrp_study.py)

Pre-registration committed (9f77d09) before the first run. NIFTY daily 2011-2026, India VIX, 184 non-overlapping 21-day
windows. (Run 1 printed "n<30" in the verdict line because the summary was read off a copied table; the numbers above it were
right, the reporting was fixed and re-run, the rule was not touched.)
- The base rate: VIX averaged 17.4 against 14.7 realised; the option SELLER was ahead in 79% of windows (buyer -2.6 vol points,
  CI -3.4..-1.8, both halves negative). Same at 5 days (776 windows): -3.5 points, sellers ahead 79%.
- On the windows where GARCH said options were cheap (forecast > VIX, 41%), the buyer still lost: -2.0 points, CI -3.4..-0.3,
  halves -2.8/-1.3. FAIL. The unhedged straddle proxy was -10% of premium. The naive trailing-vol signal was worse (-3.7).
- VIX itself is the best forecaster of realised vol (RMSE 6.05 vs GARCH 6.38, naive 6.78). It is biased high by ~2.6 points,
  and that bias is the premium a seller collects. Buying it back systematically has no support here.
- Exploratory (not judged): when GARCH was 2+ points BELOW VIX (21% of windows) the seller's margin was +4.3 points (CI +2.8..+5.8,
  both halves), against +2.6 overall.

**Pre-registered SECONDARY question for the premium arm (fixed now, before its first entry).** Does the iron condor short do
better on entries where the GARCH(1,1) 21-day forecast (computed afterwards from daily closes up to the entry day, exactly as in
garch_vrp_study.py) is at least 2 points below India VIX at entry? Judged only when the primary is evaluable, only if each group
has >= 20 entries over >= 6 expiries, by the same block-bootstrap CI on the DIFFERENCE of means plus both halves. It can only
ever modulate size inside a passing primary; it cannot rescue a failing one.

### Result 2026-12-01: 14-year review of the strategy's premises (research/long_history_review.py; Yahoo daily OHLC 2012-2026, India VIX)
Data note: Fyers serves 5-minute history only back to ~Jan 2025 (older ranges: 'Invalid input'), so the live RULES (coil at a level,
5-minute exits) can only be replayed on ~22 months. 14 years of DAILY bars can test the premises they stand on. Yahoo daily bars
match our own 5-minute O/H/L exactly on 339 overlapping sessions (close differs by a median 0.04%: NSE's closing average).
- **Hot-regime gate is real.** Next-session range after a hot session is +21% (1.75% vs 1.45%, CI of the difference +0.23..+0.37), +13% in
  2012-19 and +30% in 2019-26, hot > cold in 15 of 15 years. The gate has a basis beyond the last two years.
- **The buyer's vol tax is permanent.** Realised |move| / VIX-implied move = 0.82 (CI 0.80-0.84); every year 2012-2026 is below 1
  (range 0.70-0.94; 2026 is the best at 0.94); after a hot session 0.86 (0.90 in 2019-26), after a cold one 0.79. 5-session realised vol
  is below VIX by 1.4-5.2 points in every year and every VIX quartile; the buyer was ahead on only 19-23% of days. The gate narrows
  the tax; it does not remove it.
- **The seller's edge is in the UNCAPPED structures, and the cap removes most of it.** NIFTY 5-session structures at the straddle's
  implied move, Black-Scholes at flat VIX (proxy credit 0.26% of spot vs 0.23% on the live arm's first real probe), 727 weekly entries,
  net of 0.01% of spot per leg: naked straddle +0.128%/wk (CI +0.024..+0.229, both halves positive) but worst week -9.1%, worst 10
  weeks -53% of spot vs +93% earned in total, drawdown -22% of spot; naked strangle +0.094%/wk, worst -8.3%; iron fly -0.006%; iron
  condor with 200-point wings (the live arm's primary geometry) +0.004%/wk, CI -0.020..+0.026, 21% of weeks at max loss, i.e. about
  zero; condor with 1.5% wings +0.036%/wk, CI -0.003..+0.074 (the best capped structure, both halves positive).
- Consequence for the premium arm: the primary pre-registered pair is expected to be near zero on real quotes. This is a PRIOR from a
  flat-vol proxy, not a result; the arm stays as pre-registered and the live data judges it. Open decision for the owner: add a wide-wing
  condor (~400 points) to the arm BEFORE its first entry and make it the primary.

## Amendment 2026-12-02: Rs3.5L paper book, no trade/lot/cooldown caps, conviction sizing (owner's call)

**What changed (paper only; this package still has no order path).** STARTING_CAPITAL Rs50,000 -> Rs350,000. MAX_TRADES_PER_DAY 2 -> uncapped,
COOLDOWN_BARS_AFTER_LOSS 6 -> 0, the drawdown throttle OFF, the 4-lot ceiling and the 8%-of-book risk budget replaced by
SIZING_MODE='conviction': lots = floor(free book x conviction / cost of one lot), at least one lot. The only bound left is cash.
Conviction (0..1) is the mean of five components that every decision already carries: distance to the level, coil tightness, regime
strength (previous-session vol / its median), PCR agreement, room to the nearest OI wall. Entry and exit rules are UNCHANGED; the
same setups are traded, they are just sized differently and may now repeat within a day.

**What it does to the evidence.**
- The entry/exit logic is unchanged, so the closed-trade count toward the 30-trade verdict CONTINUES (it does not restart).
- From 2026-12-02 trades carry different lots. The verdict statistic is therefore the premium return per trade (pnl_pct, size-neutral)
  and the total in rupees is reported beside it, not the other way round. Trades before 2026-12-02 are 1 lot.
- Conviction is a hypothesis, not an edge. Nothing it is built from has predicted P&L here (tight coil 0 for 4; rv_iv as a
  continuous input flips sign; conviction sizing is one of the four levers falsified in REBUILD_PLAN). Sizing up on a signal with
  no information multiplies variance, not return.

**Pre-registered check of the conviction idea.** Every trade logs its score and parts. At >= 30 trades taken under conviction sizing,
compute the Spearman correlation of conviction with pnl_pct (bootstrap 95% CI) and the mean pnl_pct of the top vs bottom half.
If the CI includes 0 or is negative, conviction carries no information and the sizing returns to flat (SIZING_MODE='risk').
Each component is judged the same way before any is reweighted; no reweighting before then.

**Risk, stated once.** At conviction 0.5 on a Rs3.5L book a BANKNIFTY trade is ~14 lots (~Rs1.7L of premium); the 25% hard stop then
risks ~Rs42k (12% of the book) on one trade, and three losers in a row cost about a third of it. This is the owner's explicit choice.

## Amendment 2026-12-02 (b): NIFTY 100 stock-option engine (owner's call: "open trades into NIFTY 100 option trading too")

**What.** `bnf_stocks.py` runs the SAME strategy code (bnf_strategy: gates, thesis exits, trail, conviction sizing) on the monthly
options of the 96 NIFTY 100 stocks that have them, as PAPER trades in their own log (`bnf_stock_trades_<date>.jsonl`; decisions and
skips in `bnf_stock_decisions_<date>.jsonl`). Fills: buy at the real ask, sell at the real bid, exact costs per stock lot size.
One position per name, any number of names at once, no trade/lot caps; bounded by cash only, in ONE book shared with BANKNIFTY
(start Rs3.5L + every closed P&L of both, minus premium open in either).

**What is different from BANKNIFTY, each an untested assumption.** No OI/PCR gate and no volume gate (no per-stock chain history), so
conviction's pcr/room parts sit at a neutral 0.5 and stock conviction tops out near 0.6-0.7. The BANKNIFTY-calibrated spot-% thresholds
(level proximity 0.15%, thesis buffer 0.05%, confirm 0.15%, trail arm 0.30%) are multiplied by k = the stock's own median daily range /
1.1% (BANKNIFTY's), clamped 0.7-3.0; measured k on 24 names is about 1.5-2.8 (median ~1.9), so most thresholds roughly double. Entries
whose ATM option spread exceeds 2.0% of mid are skipped and logged: at the 2026-12-01 close the median ATM spread over the 96 names was
2.0% (calls) / 2.8% (puts); only 28 names had both sides within 2%. That spread is a round-trip cost the index options do not have.

**Evidence status.** None. The rules were derived on BANKNIFTY; nothing here shows they work on single stocks, whose option premiums
are priced off idiosyncratic and event risk the index does not carry. The 14-year review (long_history_review.py) found the buyer's
vol tax on NIFTY is permanent (realised/implied 0.82); no equivalent measurement exists for stock options.

**Pre-registered review.** Stock trades are a SEPARATE sample from the BANKNIFTY verdict (their own log, never mixed into it). Judged
at >= 60 closed stock trades: mean pnl_pct per trade with a bootstrap 95% CI, both halves, and the same for the 20 most-traded names
vs the rest. Below 60 it is descriptive. Because trades are many and correlated within a day (same market move), the CI resamples
whole DAYS. Conviction is checked the same way as for BANKNIFTY (Spearman with pnl_pct).

**Found while building it: the Fyers Standard plan also limits 50 requests per MINUTE.** The reply carries code -360, the same code as
the daily cap, and this bot answered every -360 with a 30-minute freeze of ALL calls, exits included. Fixed: a rolling 60-second window
in the budget (everything <= 44, optional calls <= 34, the stock engine <= 18, so BANKNIFTY and the other arms always have room), and a
back-off chosen from the message (minute: 62 s, second: 3 s, day: 30 min). Until now no workload came near 50 a minute; 96 stocks would
have.

**Request budget.** ~96 daily-candle requests (PDH/PDL, regime, range) + ~96 opening-range requests + per closed bar one batched quote
(2 requests for 96 names) and an intraday history request for at most 15 names nearest a level + one batched mark per 30 s and one bar
request per open position per bar. About 500-900 a day, against STOCKS_API_DAILY_MAX 1,800.

## Amendment 2026-12-02 (c): champion / challenger, and the shadow arms pruned (owner's call)

**Setup.** CHAMPION = the live config (Rs3.5L, conviction sizing, no trade/lot/cooldown caps, drawdown throttle off, NIFTY 100 stock
engine). CHALLENGER = the immediate old strategy as of commit 7231b37 (2026-12-01): the same entry/exit logic with the Rs50,000 book,
the 8%-of-book risk budget and 4-lot ceiling, the drawdown throttle, 2 trades a day, a 6-bar (30 min) cooldown after a loss, BANKNIFTY
only, no shadow arms. It runs in the SAME process in parallel as a second Runner (`bnf_runner.build_challenger`) with its own state and
logs in `<STATE_DIR>/challenger/`, sharing the broker, the API budget and rate window, the option chain and the PCR history, and never
driving the recorders. Both see identical data, so a difference is the sizing/caps (and the stock engine), not the draw.
`CHALLENGER_PIN` freezes every entry/exit/sizing parameter at its 2026-12-01 value; changing the pin is a decision to be logged here.
A failure in the challenger is logged and swallowed; it cannot stop the champion. Forward only: the challenger starts 2026-12-02 with
an empty log (its Rs50k book restarts at 50,000; the champion's earlier 28 trades are not part of the comparison).

**Comparison and rule** (`research/champion_challenger.py <champion_logs> <challenger_logs>`). Daily return on each side's own
start-of-day book. Descriptive until 40 sessions. At >= 40: the champion keeps its sizing only if the 95% CI (bootstrap over DAYS) of the
mean daily difference (champion - challenger) is above 0 AND its max drawdown is within 40% of its book; if the CI is entirely below 0 or
the drawdown limit is broken the champion adopts the challenger's sizing and caps; otherwise "no difference shown" and the simpler
(challenger) sizing is kept. The stock engine is a separate sample judged at 60 closed trades (CI resampled by day), not part of this rule.

**Shadow arms pruned** (evidence from the logs on 2026-12-02; arms have no say over the champion's trades):
- early-entry (coil gate off): 14 closed records, total -Rs8,694, mean -Rs621, 5 wins. Against the gated strategy's +Rs535 over 28
  trades this says the coil gate earns its place. DISCARDED.
- stale-off (let stale trades run): 6 records, -Rs4,909 against the real stale exits' -Rs4,053 on the same trades (-Rs857). The stale
  rule was not harmful. DISCARDED, rule unchanged.
- NIFTY weekly selling (bnf_premium): the owner chose to stay with option buying; it never recorded a trade. OFF (code kept).
- KEPT: profit-wait (13 records, -Rs9,058 vs the real -Rs11,219 on the same trades, +Rs2,161, driven by one trade; review at 20) and
  the overnight carry arm (2 nights; a measurement of a different product, ~15 requests a day). Neither is folded into the challenger:
  a challenger that is not exactly the old strategy would stop answering the question it exists for.

### 2026-12-02: first champion/challenger session, INVALID for the comparison (polling-cadence bug); fixed the same evening
**Bug.** The runner re-ran its BANKNIFTY scan / premium poll and the shadow arms on EVERY wake-up, and the new stock engine wakes the
loop every 5-30 s. 'bars' requests: 1,308 against a normal ~200; the 3,000-a-day budget was spent at 12:55. After that no non-essential
request went out: no BANKNIFTY or stock entries after ~12:55 (stock scans stopped at the 12:55 bar), the challenger stopped scanning at
13:00, and the overnight arm missed its 15:20 entry. The minute window was also saturated from 09:55 (859 refused scans). Exits and
force-closes kept working (essential calls). Fixed: the core and the arms run on their own cadence however often the loop wakes; stock
positions are priced every STOCKS_POLL_SECONDS; daily budget 3,000 -> 4,300. Tests reproduce the bug (123 bar requests in 10 minutes
without the fix, 5 with it).
**Treatment.** 2026-12-02 is EXCLUDED from the champion/challenger comparison (both sides lost the afternoon). The trades that did
happen are real paper trades and stay in their logs: champion BANKNIFTY 1 (-Rs2,769), challenger 1 (-Rs1,998), champion stocks 23
(-Rs31,969); they count in the 30-trade and 60-stock-trade samples.
**Also seen (NOT changed; the owner's decision).** Conviction sizing takes a fraction of the FREE cash in the order candidates arrive. The
first stock entry (ADANIENSOL, 10:35) took Rs2.04L, 58% of the book, and lost Rs24,580 (77% of the day's stock loss); later entries got
what was left (down to Rs17k), 17 stock setups and 3 BANKNIFTY setups (11:35, 11:45, 12:20) were refused for lack of cash. The stock
engine starves BANKNIFTY, and "conviction sizing" is in practice arrival-order sizing. This also means the champion's BANKNIFTY trades
are not the challenger's.

## Amendment 2026-12-02 (d): conviction sizing by slice, ranked within a bar, BANKNIFTY reserve (owner agreed)

**Changed** (champion only; the challenger is unaffected). Per-trade budget = TOTAL book x 20% (CONV_SLICE_PCT) x conviction, never more
than the free cash, at least one lot if it fits (was: a share of the FREE cash, in arrival order). The stock engine evaluates all of a
bar's setups, then funds them HIGHEST CONVICTION FIRST (by 100 s after the bar close at the latest). It leaves 20% of the book
(CONV_BNF_RESERVE_PCT) for BANKNIFTY. A setup refused for cash now records its contract, ask, and every open position's conviction and
current P&L. Champion sizing before and after this change is not comparable: the champion/challenger comparison counts sessions from
2026-12-03.

**Rotation (closing a weaker open trade for a stronger new one) is NOT implemented.** First day, 23 stock trades: Spearman(conviction,
premium return) = -0.12, p = 0.60, i.e. no sign the score ranks outcomes; rotating on it would pay the spread and fees to swap one
unranked bet for another. To be judged on the refused-for-cash records: at >= 30 of them, compare what the refused setup would have made
under the same exit rules (priced from Fyers history before the 29 Dec expiry) with what the weakest held trade made from that moment,
net of one extra round trip. Rotation is worth a live paper test only if that difference is above 0 with a day-resampled 95% CI.

## Amendment 2026-12-07: chain-feed fix, stock engine paused, flat sizing, PCR veto back to shadow (owner approved all of it)

Source: the third-party audit of 2026-12-07 (`research/audit_2026-12-07/AUDIT_REPORT_2026-12-07.md`). The owner approved every item the
same evening: "all of it. Lets stop the stock book - profitability is what needs to be aimed for before scale." Five changes. Two are demonstrable bugs, which rule 1
allows at any time. Two apply rules already written in this file. Nothing here loosens an entry gate on the strength of a
P&L result.

**1. Bug fix: the Fyers chain expiry cache (`bnf_chain.FyersChainSource`).**
- *The bug:* a cached expiry epoch that the broker stops accepting was never dropped, so every later snapshot repeated the
  same bad request. On 2026-12-07 all 76 calls failed with "Please provide valid expiry" (last_ok 2026-12-04 15:30).
- *The fix:* drop the cached epoch and rediscover once within the same snapshot.
- *Tests:* a new test reproduces the Dec 7 reply. It fails on the old code with the same error and passes on the new.
- *Consequence for the data:* the three 2026-12-07 BANKNIFTY trades (10:50 PE, 11:35 CE, 12:05 PE; -Rs6,881) and all of
  Dec 7's decisions ran with no chain data. They are excluded from any score of the PCR or wall rules.

**2. Bug fix (visibility): missing chain data is now logged.**
- A bar judged with no usable snapshot is logged at WARNING on the first such bar of the day and every
  `OI_MISSING_WARN_EVERY_BARS` (6) bars after that.
- It is also counted in `status.json` (`oi_missing`: day, bars, first, last).
- `OI_ON_MISSING` stays `'pass'`.

**3. The stock engine is PAUSED (`STOCKS_ENABLED = False`).**
- *The 60-trade review, due under amendment 2026-12-02 (b), which set no action rule:*
  - 139 closed trades over 4 days. Net pnl_pct (after costs, on premium) was -2.18%/trade, day-resampled 95% CI [-2.52, -1.86].
  - All four days were negative and both halves were negative.
  - About 55% of the loss is friction (estimated spread Rs33,310 + fees Rs13,990 of -Rs86,288). The rest is mid-to-mid,
    -0.63%/trade, CI [-0.99, -0.28].
  - The lowest-spread tercile did worst, so a tighter spread cap is not the remedy.
- *Action rule, written now, AFTER seeing the result (so it is the owner's decision, not a pre-registered inference; 4 days make the
  interval optimistic):* a sample whose day-resampled CI of net pnl_pct lies wholly below 0 is paused. The owner's reason: profitability
  has to be shown before scale is added.
- *Restart:* only on a pre-registered replay on stock 5-minute history, net of the measured spreads, with its own PASS bar.
- The refused-for-cash rotation study loses its purpose (conviction does not rank) and is closed. Pricing those setups
  before 29 Dec is no longer required.

**4. Flat sizing (`SIZING_MODE = 'flat'`: MIN_LOTS = 1 per trade).**
- *The rule being applied:* the pre-registered conviction check of 2026-12-02 says "at >= 30 trades taken under conviction
  sizing ... if the CI includes 0 or is negative ... the sizing returns to flat".
- *The result:* on the stock sample, Spearman(conviction, pnl_pct) = -0.035, p = 0.69, n = 139. The rule is met.
- On BANKNIFTY every trade in every era was already 1 lot, so this changes nothing there. The verdict statistic stays
  pnl_pct. The 30-trade count is NOT restarted by this item.

**5. The PCR veto goes back to SHADOW (`OI_GATE_BLOCKS = False`).**
- *The defect (design, not tuning):*
  - The z-score compares PCR with the same time of day over the prior 20 sessions. A slowly drifting PCR therefore keeps
    z on one side for days.
  - From Nov 27 to Dec 4, z was below 0 on every scanned bar (225 bars; the maximum was -0.72).
  - In effect the veto was "puts only": 9 of the 10 gated trades were PUTs, and all 11 setups it refused were CALLs
    (9 of them on Nov 30, a +0.81% day).
  - That is a standing directional bet. The project's research (PCR "coincident, not leading", `oi_pcr_adx_study.py`) gives
    it no support.
- *Evidence against this change, stated up front:*
  - 10 gated trades cannot show the veto lost money.
  - The 26 ungated trades before it (+Rs2,519) came mostly from one rally.
- *Consequences:*
  - This is a strategy change, so the BANKNIFTY n = 30 count restarts at 0 from 2026-12-08.
  - The PCR-gated record (Nov 27 - Dec 4, 7 trades with a valid chain) is closed and not pooled with the new count.
  - The challenger keeps the veto blocking (`CHALLENGER_PIN`), so its log goes on recording what the veto would have done.
- *If a PCR input is wanted again:* propose a stationary form (e.g. the change in PCR over the last hour) in shadow first.
  Judge it by the refused-vs-allowed rule of 2026-11-26 after 20 refused setups.

**Champion / challenger.** The question the 40-session rule exists to answer (does conviction sizing beat the challenger's
risk sizing?) is settled by item 4. Its decision rule is retired. The challenger keeps running unchanged, as a descriptive
record only.
- *Note for the owner:* the challenger's book is Rs37,346, and one BANKNIFTY lot has cost Rs28,452-38,043 since Dec 2.
  It will start refusing some entries for cash.

**Pause line for the Rs3.5L champion book (decided 2026-12-07: option (b), the audit's and my recommendation, covered by "all of it").**
Rule 4 paused the Rs50k book at -30%. The champion's equity is Rs3.5L plus all closed champion paper P&L (BANKNIFTY and stock logs):
about Rs2.47L on 2026-12-07 (-29.3%). The line is **Rs1,73,000 (-30% of the 2026-12-07 equity)**. At or below it the champion is
paused and the owner told. It is checked by hand at each review (350,000 + the sum of `pnl_net` in `bnf_trades_*` and
`bnf_stock_trades_*`); with 1 lot per trade the risk per trade is about Rs7-10k at the stop, so the line is roughly 8-10 full losses away.

**Also recorded (a FAILED pre-registered test, see `research/hypotheses/2026-12-07-strong-hot-vol-tax.md`).** Realised |move| /
VIX-implied move on NIFTY after a session with rv > 1.25 x its 60-session median: 0.871, month-block CI [0.815, 0.927], halves
0.807 / 0.923. FAIL. A strong hot regime narrows the buyer's vol tax but does not remove it. Buying straddles on hot days has no
support.

**Also recorded (exploratory result, 2026-12-07; `research/regime_gate_review.py`, pre-registered in its docstring).** On 14 years of
BANKNIFTY daily bars, two extra conditions on the live hot gate ("5-day mean vol > 60-session median", "yesterday's vol > 1.25 x
median") pass the rule on the NEXT session's best move (+0.26 / +0.30 points of about 1.4) but leave follow-through
(|close-open| / range) unchanged, and neither would have rescued the Nov 12 - Dec 7 losses on the live trades. Not adopted; not a
gate. The audit's other experiments (LEVELS without DAYH/DAYL, convex exits in shadow) need a held-out replay on NIFTY / SENSEX
5-minute history first; none is started.


## Amendment 2027-01-01: premium (selling) shadow switched back on with wider condor wings (owner approved)

**What.** `SHADOW_PREMIUM_ENABLED` True again. It was switched off on 2026-12-02 and never recorded an entry (no `bnf_premium*`
file exists on the host), so nothing below is chosen from this arm's data.

**Changed before the first entry.**
- The judged structure is still the iron condor SHORT, 15:20 entry -> 15:20 close on expiry day, short strikes at ATM +- the
  ATM straddle's mid price. Its wings are now **400 points** beyond the short strikes (`PREM_WING_POINTS`), not 200.
- `PREM_CHAIN_STRIKES` 25 -> 40. With 400-point wings, 25 strikes would not reach the wings when India VIX is high, and a missing
  leg records no entry, which would drop exactly the volatile days from the sample.

**Why 400.** On the 14-year weekly proxy (2026-12-01 result above) the 200-point condor is about zero (+0.004% of spot a week,
CI -0.020..+0.026); wings 1.5% of spot wide did best among the capped structures (+0.036%, CI -0.003..+0.074). 400 points is about
1.6% of NIFTY at 25,300. It is a fixed number of points, so its share of spot drifts with the index. The proxy is flat-volatility
and the 1.5% width was picked after looking at it: treat it as a prior that is probably optimistic.

**Unchanged.** The pass rule (>= 60 entries over >= 12 expiries, week-block bootstrap 95% CI of mean net P&L above 0, both
chronological halves above 0), the secondary GARCH question, and "a pass means a small live test with the maximum loss fixed in
advance". The arm stays virtual, places no orders, is not a book, and does not touch the champion or restart its n=30 count.
