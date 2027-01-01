# FALSIFIED — tested and rejected. Do not re-test without new data.

One line per idea: date, the number that killed it, where the detail lives. This is an index, not the
record: the governing docs hold the full evidence. Seeded Dec 7 2026 from REBUILD_PLAN.md, futures_v2
(README + journal.md), mcx_kronos, the vol-regime skill and the research notes.
Add a line whenever a pre-registered test FAILS (see `research/CLAUDE.md`).

## Options (NSE index and stock options)
- **Entry direction, any method** (ORB, MACD, OI/PCR drift, max-pain, phantom-futures sign, held-level
  breaks, volume behind a break, constituent breadth, basket divergence, S/R quality, the live REV/TREND
  engines): all at their base rate, captured ~0.00%. DSR 0.0% over 3,072 variants; random-entry
  p=0.857. -> `fno_t_bot/REBUILD_PLAN.md` s.1-2
- **Walk-forward logistic direction model, 10 features** (Oct 27 2026): 50-53%, nothing beats cost.
  Opening PDH/PDL break -0.059%/trade. -> `bnf_breakout/research/direction_study.py`
- **The payability ceiling** (Oct 2 2026): even a PERFECT direction oracle leaves 70-75% of 10:00->14:30
  entries unable to reach the 0.51% break-even. Direction work has a hard, low ceiling.
- **rv_iv as a continuous input** (sizing, conviction, scoring): sign inverts across halves (p=0.0002).
  Only the binary 0.70 gate survives. Its forward-move claim had the wrong sign (Oct 15 2026).
- **rv_iv via the VIX fallback**, **REV ADX floor 18**, **REV rev_di_peak floor** (Oct 2 2026): rejected;
  the di_peak "signal" came from missing values defaulting to 0.
- **Runway gate >= 180 min**, **lowering the 55% target**, **conviction sizing** (Oct 2026). -> REBUILD_PLAN.md
- **chase_pos as a cause of TREND losses** (it is ~constant), **retrace depth**, **OI-zone walls as levels**
  (p=0.74 / 1.00), **"quiet before the move"**. -> REBUILD_PLAN.md s.2
- **17 exit-rule variants** on real Breeze premiums: the live stack was already best; cutting reds earlier is worse.
- **Long ATM straddle**: EV -38% of premium; top-quintile rv_iv improves it to -21% but never flips the sign.
- **Intraday short iron fly at 1 lot**: costs kill it. -> REBUILD_PLAN.md
- **MiroFish as a trail condition** (it calls direction; the trail fires regardless).
- **PCR / max-pain / skew / ADX-DI as direction signals** (Oct 22 2026): within +/-2 bps vs ~8 bps cost.
  ADX predicts next-hour RANGE only. PCR is coincident with price, not leading.
- **Volume gate on bnf_breakout** (Oct 27 2026): on -0.089% vs off -0.086% vs random -0.080%.
- **Graded / unified entry score** (Oct 30 2026): flat across quintiles, top-bottom +0.001%. Keep binary gates.
- **Realised-vol features forecasting next-window RV better than debiased implied vol** (Oct 28 2026): 0 of 8.
- **"Trade on high-vol days"** (Oct 16 2026): the market prices vol clustering; the residual is non-monotone.
- **Buy NIFTY vol when GARCH forecast > India VIX** (Dec 1 2026, 184 non-overlapping 21d windows 2011-26):
  buyer still -2.0 vol pts (CI -3.4..-0.3); VIX above realised in 79% of windows. -> `bnf_breakout/research/garch_vrp_study.py`
- **Adding bought options to the futures book** (futures_v2 H19, modelled prices): implied > realised in
  82% of months; buying pays that premium. (Modelled, not real premiums: weaker evidence.)
- **bnf_breakout exit / level / structure battery** (Dec 22 2026, option-level replay 506 trades 2025-26, pre-registered,
  13 variants): resting profit target +5..20% (worse on TRAIN, +10% TEST CI [-79,+210]); thesis-broken intrabar (worse
  both halves); wider trail 2.5/3.5 ATR or hold once armed; dropping DAYH/DAYL (TEST -34/session); debit spreads 0.5%/1%
  wide (significantly WORSE than naked, CI below 0). No variant profitable. Persistence after +X% flips sign between
  2025 and 2026. Live-only looks: rv/iv >= 0.70 kept the worst trades; limit-at-mid saves ~Rs 40/trade and selects
  losers past 60 s. -> `research/hypotheses/2026-12-22-bnf-exit-entry-structure-battery.md`
- **bnf_breakout: strong-hot gate (prev rv >= 1.25x median) and/or a 1% ITM strike** (Jan 1 2027, option-level replay 2025-26,
  pre-registered k=3): strong-hot -163/-403 Rs/trade vs -50/-87 (worse); ITM no change (-19, CI [-91,+63]); both -218/-483.
  -> `research/hypotheses/2027-01-01-bnf-buying-lose-less.md`
- **Long vol on a STRONG hot regime** (Dec 7 2026, NIFTY 2012-26, prev rv > 1.25x median, n=1098): realised/VIX-implied 0.871, CI 0.815..0.927. FAIL; the regime narrows the vol tax, never removes it. -> `research/hypotheses/2026-12-07-strong-hot-vol-tax.md` (script `bnf_breakout/research/strong_hot_vol_tax.py`)

## Index futures (NIFTY / BANKNIFTY)
- **Simple intraday rules on 10-min futures** (futures_v2 H21; ORB, last-30-min momentum, midday 3-sigma
  fade or continuation, gap fade or continuation): 12 pre-registered looks, 4.9 years, every rule net
  negative in BOTH halves at real costs (NIFTY 0.047%, BANKNIFTY 0.054%).
- **Overnight hold of NIFTY / BANKNIFTY futures** (Oct 7 2026): +2.2 / -0.6 bps a night vs >= 5 bps cost.
- **Phantom-futures direction** (sign of spot vs open, slope, drawdown-from-peak; Oct 1 2026): captured ~0.00%,
  halves flip.
- **Constituent price breadth / leader z-scores -> index direction** (futures_v2 Study 1): IC ~0; adds nothing
  to the index's own price. Volume breadth (Study 2): no edge established; faded after 2020.
- **Doing the opposite of the Kronos signal** (futures_v2 H20): inverted trades lose far more.
- **A sharp 20-day rally predicts a downturn** (H32): after >= +8% in 20 sessions the next 20 averaged +2.1%.
- **Vol-regime posture (vol trend x direction) as a long/short signal** (Nov 23 2026): no edge on NIFTY or
  BANKNIFTY; the "buy fear" variant FAILED out of sample (S&P 1950-2007 p=0.81; 3 of 7 other markets).
  -> `~/.claude/skills/vol-regime`, `preregistrations/2026-11-23_buy_fear.md`

## Stock futures / cash stocks
- **Shorting single stocks** in any form tested: breakdown shorts (H10, -1.31%/trade), five failed-breakout
  reversal shorts (all -1.1..-2.5%), shorts with the mirrored 4-ATR trail (H27), shorts gated to downturns
  (H30, four definitions), shorts as portfolio constructs (H17). Survivorship ran AGAINST shorts and they still lost.
- **Blanket "cut breakout losers earlier"** (H12): 5 variants all lowered expectancy.
- **Screening out the live book's worst names by an entry feature** (H31): nothing found on 1,581 trades.
- **Futures carry changes the shorting verdict** (H34): near-month premium median +0.33%; too small.
- **Rs3.5L capital ledger with 3 slots x 1 lot as a real account** (H35): margin is 17-23% of notional;
  the paper book never modelled it. (Fixed by the H36 margin-aware ledger, not a strategy falsification.)

## MCX commodities
- **Kronos-small zero-shot, 4h horizon, on gold / crude / silver / natgas** (Oct 17 2026, pre-registered,
  n=600 per asset): pooled IC -0.033 (95% CI -0.075..+0.011); FAIL on all four. -> `mcx_kronos/README.md`

## Overnight (close -> open)
- **India cash overnight without the 21-EMA filter**: 2025-26 -2.3%/yr, MDD -21%. With the filter it is the
  live paper runner, but the gross edge decayed ~60 -> ~30 bps/trade vs 25 bps cost.
