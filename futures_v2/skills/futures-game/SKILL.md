---
name: futures-game
description: Run the paper "Futures Game" for the Kronos futures project - Claude's pre-declared paper pick versus the user's private manual pick, tracked under the stock book's own entry and exit rules and compared on the December 2026 close. Use whenever the user says Futures_Game or futures game, asks how Claude's pick is doing, wants the scoreboard, a new round or a new pick declared, an exit declared, the user's own result added, or the comparison at the end of the month. Paper only; never investment advice.
---

# Futures Game (Kronos futures project)

A paper experiment: does a discretionary pick beat the rules, and how does Claude's pick compare with the user's? It belongs to the Kronos futures project only; do not mix in the options bot or any other project's findings.

## Ground rules
- PAPER ONLY. State once per conversation that nothing here is investment advice and that Claude is not a licensed advisor; any real-money decision is the user's, ideally with a SEBI-registered advisor. Never pose as a broker.
- Be honest about what the evidence supports. One pair of picks is a coin flip; the project's tests found no feature that ranks entries by upside probability (volume rank, extension, run-up, Kronos read, day-5 state). Say so when presenting results; repeat rounds (target ~30 picks each) before reading skill into it.
- Pre-register, never adjust. A pick is chosen by a screen declared BEFORE it is run, timestamped in the tracker and in `futures_v2/journal.md` (H38 and later). Never change the screen's criteria or swap the pick after seeing results.
- The user's pick stays private. Track it only if they hand over the symbol (add with `--add user SYMBOL`) or report numbers afterwards (`--self-report`).

## Claude's screen (H38; NIFTY 100 universe, excluding names the stock book holds)
1. Close within 0-3% BELOW the 20-day high that tomorrow's signal would use (the last 19 completed highs plus today's high).
2. Close above its 50-day and its 200-day average.
3. Rank by the 20-session return relative to NIFTY; the top name is the pick. Script: `futures_v2/review/pick_screen.py` (prints the top ten and the pick; run it, do not eyeball it).
The Nov 30 close run (NIFTY 100) ranked BAJAJHLDNG, RELIANCE, ENRIN, BANKBARODA, DLF, BSE, GAIL, UNIONBANK, POWERINDIA, BOSCHLTD; with the futures-eligibility restriction the top name is RELIANCE. New rounds: add the F&O restriction to `pick_screen.py` (names with a stock future) BEFORE running it.

## Entry and exit conventions (same as the stock book)
- Entry: the last trade at or before 15:14 IST on the first session on/after the declaration (declared before 15:00 IST on a weekday = same day, otherwise next weekday).
- Mechanical exits, judged daily on closes by the tracker's cron (16:40 IST): stop at entry - 2 ATR; trail at highest close - 4 ATR. Costs shown separately: 0.10% round trip.
- Discretionary exit: Claude may exit any time it judges the thesis broken, but only inside a live conversation (Claude does not watch the market in the background), only with a stated reason, and it is recorded at the live price with a timestamp: `--exit ID --reason "..."`. No exits justified by hindsight. A natural declared reason is the screen's own condition failing at a close (close below its 50-day average).
- Scoreboard: the close of 2026-12-31 (or the last session on/before it). Open picks are marked to market, net of 0.10%, against NIFTY over the same dates.

## Contest rules (refined Nov 30; the game is now Claude vs the user on net P&L at the Dec 31 2026 close)
- Objective: the best EXPECTED net P&L, honestly. No variance gaming, no hindsight. Say plainly that beating the user is mostly luck (about a coin flip); no signal in the project's tests ranks which stock does best.
- THE GAME IS ABOUT FUTURES PICKS (user clarification, Dec 1): the pick is a stock FUTURE, entered and marked on the contract (`--futures`), with the stop / trail and ATR judged on the underlying stock as in the stock book. The screen therefore only considers stocks that have a future (F&O). The first declaration, BAJAJHLDNG (a cash-only name), was cancelled before entry for that reason (claude-1, no trade).
- Current pick: claude-3 = BOSCHLTD FUT 25 JAN 27 (lot 15; next-month contract, because the near-month Dec 29 expiry falls inside the game and a roll is avoided), declared 2026-12-01 about 10:50 IST, entry at the 15:14 price the same day. It is Claude's BELIEF pick (the user asked for what Claude believes is best), chosen by `pick_screen_v2.py` with criteria fixed before the run: confirmed breakout at the Nov 30 close on >= 1.5x volume, above the 50/200-DMA, F&O, then the lowest Jan-future premium (least carry drag). History: claude-1 BAJAJHLDNG (cash-only) and claude-2 RELIANCE (first screen) were cancelled before any entry. Disclose: low conviction; Nov 30 was a heavy index-rebalance auction day so its 6.8x volume is partly flow, not conviction (H37); the Jan contract is thinly traded (about 2,000 contracts) so entry/marks can be stale; carry drag about -0.8% by Dec 31.
- Costs: FUTURES picks net 0.10% round trip (the stock book's assumption), cash picks 0.25%; compared on equal notional, as % return.
- One position at a time. Exit any time inside a live conversation (declared, timestamped, with a reason). No re-entry unless the user agrees (ask them; a single declared re-entry is the natural proposal). With several picks, the scoreboard compounds that owner's picks in order, flat in between.
- Integrity: rules are changed only before entry or with the user's agreement, always logged in the journal; never use a rule change that favours Claude after seeing prices. The user's pick is SEALED, not declared in the clear: a pick named after the fact with a Dec 1 entry assumed would be hindsight, so the user commits a SHA-256 of "SYMBOL|salt" (symbol upper-case, any private salt) BEFORE 15:00 IST on Dec 1 (`--commit user <hash>`; a later commit enters the next session), and reveals symbol and salt at the end (`--verify user SYMBOL SALT` proves the timestamp; then `--self-report` adds the result). Their futures pick is assumed to be the Jan 2027 contract, entered at the 15:14 price on the entry date.

## How to run it (EC2 holds the data; key and host)
```
KEY="/c/Users/Varun Kamath/Downloads/kronos-futures-key.pem"
ssh -i "$KEY" -o StrictHostKeyChecking=no ec2-user@15.252.13.195 'cd /opt/kronos_bot/repo && source /opt/kronos_bot/venv/bin/activate && git pull -q origin master && python3 futures_v2/review/pick_tracker.py <args>'
```
Tracker args: `--update --report` (mark everything and print), `--report`, `--add claude SYMBOL --futures --month next --note "..."` (futures pick; omit `--futures` only for a cash pick), `--add user SYMBOL --futures`, `--exit claude-1 --reason "..."`, `--final --as-of 2026-12-31`, `--self-report user SYMBOL ENTRY_PRICE LAST_PRICE --entry-date YYYY-MM-DD --last-date YYYY-MM-DD`. State file `/opt/kronos_bot/data/picks/picks_state.json`, log `/opt/kronos_bot/logs/pick_tracker.log`. Screen: `python3 futures_v2/review/pick_screen.py`.
After any declaration, exit or scoreboard, add the result to `futures_v2/journal.md`, commit and push (`git pull origin master --no-rebase` first; commit messages end with the Co-Authored-By line given in the session).

## What to say when presenting
Lead with the numbers (entry, last, net %, vs NIFTY, peak, status). Note the pick's quirks (BAJAJHLDNG is a holding company that overlaps the book's BAJAJFINSV position, cash-only, thinner liquidity). Never describe a pick as the best or most likely to rise; it is the screen's top name. For the user's own pick, ask only for entry date/price and last/exit price, and compute net % vs NIFTY the same way.
