# futures_v2 — futures research and paper books (restart Nov 11 2026)

`README.md` holds the studies; `journal.md` holds the hypothesis table (H1, H2, ...) with decision rules
and the lessons log. Read both before proposing a futures change.

## Frozen baseline
The Kronos-era strategy is frozen at tag `kronos-fut-v2.0-kronos-era-final`; the live paper books
(BANKNIFTY Kronos book 14:55 IST, NIFTY 50 stock book 15:25 IST) run on the Kronos host 15.252.13.195
under `/opt/kronos_bot`. New work starts from research here, not from editing the frozen code.

## Standards (agreed Nov 9-11, binding)
1. Edge = net expectancy above break-even after costs. Always show payoff, break-even win rate, PF.
2. Both sides, every regime: longs and shorts separately, NIFTY above / below its 200-DMA,
   beta-hedged where relevant.
3. Pre-register in the script docstring before the run; count the looks; overlapping statistics get a
   non-overlapping version with a bootstrap interval.
4. Evidence ladder: history study -> shadow ledger -> paper book -> anything bigger.
   One change per tag (`kronos-fut-v*` / `futures-v2-*`), tag before deploy, name the rollback tag.

## Futures-specific checks (every study)
- Rollover: say how contracts are joined (back-adjusted or raw) and check for roll-day artefacts.
- Lots and margin: real lot sizes; broker margin ~17-23% of notional for stock futures; daily MTM.
- Overnight gaps: size losses at the gap, not the stop.
- Costs: futures STT 0.05% on sell; NIFTY ~0.047% and BANKNIFTY ~0.054% round trip; stock futures >= ~8 bps.
- Stock futures held into expiry are physically settled.
- Today's NIFTY 50 list flatters long results and penalises shorts (survivorship): say which way it cuts.

## Workflow
- New hypothesis: add a row to the `journal.md` table AND a file in `../research/hypotheses/`.
- When a row resolves NO, add a line to `../research/FALSIFIED.md` (Index or Stock futures section).
- The `/futures-game` skill (copy in `skills/futures-game/`) runs the paper pick contest; it follows the
  stock book's own entry and exit rules.
