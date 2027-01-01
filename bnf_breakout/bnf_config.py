# -*- coding: utf-8 -*-
"""Every tunable number for the BANKNIFTY breakout strategy, and nothing else.

THE POINT OF THIS FILE. Strategy logic lives in bnf_strategy.py and takes this
module as its only source of parameters. That separation is what lets a bad
result be diagnosed instead of argued about:

    setups almost never fire        -> a CONFIG problem  (thresholds too strict)
    setups fire, thesis is wrong    -> a STRATEGY problem (the idea does not hold)
    thesis right, still loses money -> a CONFIG problem  (exits / sizing / costs)

Each value below carries its origin. A number with no stated origin is a guess
and is marked as one.

STATUS: PAPER ONLY. There is no order-placement code anywhere in this package.
It reads prices and records what it WOULD have done. Going live is a separate,
deliberate piece of work, not a flag in this file.

ABOUT THE EVIDENCE (read before trusting any of it). Pre-registered tests on 420
BANKNIFTY sessions (research/breakout_study.py, breakout_study2.py) found that no
price, volume or compression setup beats a random entry once costs are paid:

    random entry, random direction      -0.058% of spot per trade
    best pre-registered setup           -0.052%   (fade a failed break)
    best of 36 tuned combos, in-sample  -0.033%
    same combo out-of-sample            -0.050%  vs random -0.071% on that period

Gross edge is ~0 and costs (~0.08% of spot) decide the sign. This strategy
therefore ships as a TESTBED with a pre-registered verdict (EVALUATION.md), not
as a claim that breakouts can be anticipated.
"""

# ── identity & mode ─────────────────────────────────────────────────────────
INSTRUMENT = 'BANKNIFTY'
INDEX_SYMBOL = 'NSE:NIFTYBANK-INDEX'
OPTION_PREFIX = 'NSE:BANKNIFTY'
LOT_SIZE = 30
STRIKE_GAP = 100                  # exchange lists BANKNIFTY strikes 100 apart
EXPIRY_WEEKDAY = 1                # Tuesday; BANKNIFTY has MONTHLY expiry only
                                  # (SEBI removed weeklies Nov 2023)
MIN_DAYS_TO_EXPIRY = 2
PAPER_TRADE_MODE = True           # there is no live path; see module docstring

# ── capital & sizing ────────────────────────────────────────────────────────
STARTING_CAPITAL = 350_000        # Rs3.5L PAPER book from 2026-12-02 (owner's call; was Rs50,000). Paper only: this package has no order path.
COMPOUND_ENABLED = True           # book = start + realised P&L (own trade log)
COMPOUND_FLOOR_PCT = 0.25         # sizing book never below 25% of start
RISK_PCT_OF_BOOK = 0.08           # rupee risk per trade = 8% of the book.
                                  # ORIGIN: the 8% default of the parked system,
                                  # chosen so sizing visibly engages as the book
                                  # grows. With Rs50k and one lot risking ~Rs2.9k
                                  # (premium ~390 x 30 x 25%), this is 1 lot until
                                  # the book reaches ~Rs73k, then 2.
MAX_DEPLOY_PCT = 0.50             # RISK sizing only: premium outlay never above 50% of the book
MAX_LOTS = 4                      # RISK sizing only (and the size the overnight/depth probes walk the book for).
                                  # NOT applied under SIZING_MODE='conviction'.
MIN_LOTS = 1                      # never silence the strategy by sizing to zero
DD_THROTTLE_ENABLED = False       # OFF from 2026-12-02 (owner: no limits). Was True: risk fell as the book dropped below its peak
DD_THROTTLE_FULL = 0.25           # full throttle at 25% drawdown ...
DD_THROTTLE_MIN_MULT = 0.25       # ... down to a quarter of normal risk

# -- conviction sizing (2026-12-02, owner's call: "no limits on lots, only conviction based trading") --
# SIZING_MODE 'conviction': the lots are set by the setup's CONVICTION, not by a risk budget or a lot cap. The
# only bound left is cash: premium outlay cannot exceed the free book (the paper P&L beyond that would be fiction).
#   conviction = mean of five 0..1 components, each already logged on every decision (bnf_strategy.conviction_score):
#     level    1 - distance_to_level / LEVEL_PROX_PCT      (right on the level = 1)
#     coil     1 - compression_ratio / COIL_RATIO_MAX      (tighter than the gate = higher)
#     regime   (previous-session vol / its median - 1) / 0.75   (hotter = higher)
#     pcr      direction x pcr_z / 2                        (0.5 when there is no PCR)
#     room     distance to the biggest OI wall ahead / OI_WALL_LOOKAHEAD_PCT   (1 when no wall in range)
#   per-trade budget = TOTAL book x CONV_SLICE_PCT x min(conviction, CONV_MAX_DEPLOY), never more than the free cash;
#   lots = floor(budget / cost of one lot), at least MIN_LOTS if one lot fits in the free cash.
#   (2026-12-02, owner agreed: it used to be a share of the FREE cash in arrival order; on the first day the first stock took
#   58% of the book and 20 later setups were refused for lack of cash.) The stock engine also ranks each bar's setups by
#   conviction before funding any, and leaves CONV_BNF_RESERVE_PCT of the book for BANKNIFTY.
# HONEST STATUS: none of these inputs has predicted P&L in this project (tight coil: 0 for 4; rv_iv as a continuous input
# flips sign; conviction sizing was one of the four levers falsified in REBUILD_PLAN). Sizing up on a signal that carries
# no information only multiplies the noise. It is logged on every trade and judged forward (EVALUATION.md, 2026-12-02).
SIZING_MODE = 'flat'              # 'flat' | 'conviction' | 'risk' (the old 8%-of-book budget with MAX_LOTS and the drawdown throttle).
                                  # 'flat' since 2026-12-07 (EVALUATION.md amendment): MIN_LOTS per trade. The pre-registered conviction
                                  # check (>= 30 trades, Spearman CI must exclude <= 0) was met on the stock sample: rho -0.03, p 0.69, n 139.
CONV_MAX_DEPLOY = 1.0             # cap on the conviction used
CONV_SLICE_PCT = 0.20             # a conviction of 1.0 puts 20% of the total book into one trade
CONV_BNF_RESERVE_PCT = 0.20       # share of the book the stock engine may not use, so BANKNIFTY setups can be funded
CONV_MIN_TO_TRADE = 0.0           # 0 = every setup that passes the gates is traded; raise it to trade only high conviction

# ── when it may trade ───────────────────────────────────────────────────────
BAR_MINUTES = 5
ENTRY_START = '09:55'             # BAR CLOSE time. The opening range (09:15-09:45)
                                  # exists from 09:45; 09:55 is the first decision
                                  # the research tested (FIRST_BAR=7)
ENTRY_END = '13:45'               # BAR CLOSE time. ORIGIN: the last decision the
                                  # research tested (LAST_BAR=54). Matching the
                                  # tested window matters more than a preferred one.
FORCE_CLOSE = '15:00'
MAX_TRADES_PER_DAY = 10**6        # NO CAP from 2026-12-02 (owner's call). Was 2.
MAX_CONCURRENT_POSITIONS = 1      # one position per UNDERLYING (the runner holds one); the stock engine holds one per name
COOLDOWN_BARS_AFTER_LOSS = 0      # NO COOLDOWN from 2026-12-02 (owner's call). Was 6 (30 min after a loss).
                                  # GUESS: stops an immediate re-entry into the
                                  # same failed thesis.

# ── the setup (the thesis being tested) ─────────────────────────────────────
# "Price coils against a key level on real participation, in a volatile regime;
#  anticipate the break in the direction of the level."
LEVELS = ('PDH', 'PDL', 'ORH', 'ORL', 'DAYH', 'DAYL')
LEVEL_PROX_PCT = 0.15             # close within 0.15% of the level.
                                  # ORIGIN: pre-registered in breakout_study.py
COIL_GATE_ENABLED = True          # False = the coil is computed and REPORTED but does not gate an entry. The live
                                  # strategy keeps it True; the early-entry shadow arm and research scripts turn it off.
COIL_BARS = 6                     # 30 minutes
COIL_RATIO_MAX = 0.812            # range6 / (ATR14 * sqrt(6)) must be <= this.
                                  # ORIGIN: bottom third of the pooled ratio over
                                  # 420 sessions, from breakout_study.py. Re-derive
                                  # with bnf_replay.py --calibrate if history grows.
VOLUME_MODE = 'off'               # 'participate' | 'dryup' | 'off'. OFF since 2026-10-27 (was 'participate').
                                  # research/volume_study.py + replay: gate on -0.089% (n=200) vs off -0.086% (n=268)
                                  # vs random -0.080%: no change in the mean, 25% fewer trades. Volume forecasts
                                  # RANGE weakly (rho ~0.17) and direction not at all. Switch back to 'participate'
                                  # with the replay as evidence only.
VOL_REL_MIN = 1.0                 # mean volume of last 3 bars vs the median at the
                                  # same time of day over the previous 20 sessions
VOL_REL_MAX_DRYUP = 0.8
VOL_BASELINE_SESSIONS = 20
REQUIRE_HOT_REGIME = True         # previous session's realised vol above its own
                                  # trailing median. ORIGIN: the ONE conditioner
                                  # that survived testing (payable share +26.6 pts
                                  # top-vs-bottom vol quintile against an
                                  # IV-adjusted break-even, both halves).
HOT_REGIME_WINDOW = 60
DIRECTION = 'toward'              # 'toward' = anticipate the break (the thesis)
                                  # 'away'   = fade the level
                                  # ORIGIN: both are tested; 'toward' is what was
                                  # asked for. Research found pressing TOWARD a
                                  # level (-0.102%) worse than AWAY (-0.062%), so
                                  # flipping this one word is the first thing to
                                  # try if paper results disappoint.

# ── OI / PCR entry gate (added 2026-10-23 at the user's direction) ─────────────
# The setup is "coil against a level, anticipate the break". Two ideas from positioning:
#   WALLS  Option writers defend the biggest open-interest strikes (call writers cap a rally,
#          put writers floor a fall). A break toward a level needs ROOM; if the biggest OI wall
#          on the side being traded toward sits within OI_WALL_CLEAR_PCT, expect rejection.
#   PCR    Put-writing is read as support. The trade direction must agree with PCR measured
#          against ITS OWN recent history (z-score at the same time of day over the prior
#          OI_PCR_HISTORY_SESSIONS sessions), because raw PCR is near-constant (the parked
#          quad voted bullish on it 61% of the time and bearish 4%).
#
# HONEST STATUS. research/oi_pcr_adx_study.py found NO directional or magnitude information in
# PCR, max-pain or skew over the next hour (follow-the-sign means -1.3..+1.7 bps against ~8 bps
# of cost, 121 sessions), and the parked quad built on them fired 88 CALLs to 1 PUT. WALLS CANNOT
# BE BACKTESTED at all: no strike-level OI history exists before the recorder began. So this gate
# is a theory-driven filter with no supporting evidence, switched on because it was asked for.
# Expect it to cut the trade count, which lengthens the time to a verdict; every setup it blocks
# is logged with its would-be direction so its effect can be measured (research/oi_gate_shadow.py).
OI_GATE_ENABLED = True
OI_GATE_BLOCKS = False            # 2026-12-07 (amendment): back to SHADOW. The PCR z (vs the same time of day, prior 20 sessions)
                                  # was negative on every scanned bar Nov 27 - Dec 4, so the veto acted as a 'puts only' switch.
                                  # The challenger (CHALLENGER_PIN) keeps it blocking, which makes the pair a forward A/B of the veto.
                                  # 2026-11-26 (owner's call): the PCR half REFUSED entries again. Shadow from 2026-10-24
                                  # (the 'wall' rule blocked all 7 PUT setups on a -1.2% day and left no trades to
                                  # measure). See EVALUATION.md, amendment 2026-11-26, for the evidence and its limits.
OI_USE_PCR = True
OI_USE_WALLS = True               # still evaluated and written to the decision/trade log ...
OI_WALLS_BLOCKS = False           # ... but only RECORDED: live, the 7 wall-blocked trades netted +Rs1,507 (4 winners)
                                  # and included the best winner, so the wall rule has not earned a veto. True = it also blocks.
OI_PCR_Z_MIN = 0.0                # direction-signed PCR z must be >= this (CALL: z>=+min, PUT: z<=-min)
OI_WALL_CLEAR_PCT = 0.5           # the biggest wall toward the trade must be farther than this (% of spot)
OI_WALL_LOOKAHEAD_PCT = 1.5       # walls are searched within this distance of spot
OI_MAX_SNAPSHOT_AGE_MIN = 20      # a chain snapshot older than this is treated as missing
SHADOW_STALE_ENABLED = False       # follow every trade the STALE rule closes as if it had stayed open (no orders,
                                  # never touches the real position); the record is bnf_shadow_<date>.jsonl
SHADOW_PROFIT_WAIT_ENABLED = True # a second shadow arm that follows EVERY entry: the stale / thesis-broken / trail rules
                                  # do not close it until it has been net profitable (replay: research/profit_wait_study.py)
PROFIT_WAIT_MIN_NET_RS = 0.0      # 'profitable' = net P&L after round-trip costs above this, at a premium poll
SHADOW_EARLY_ENTRY_ENABLED = False# a virtual copy of the strategy with the coil gate off (enters from 09:55, no compression needed)
SHADOW_POLL_SECONDS = 60          # premium poll for a shadow (the real position polls every 20 s)

# ── overnight carry shadow (2026-11-27, owner's request): is holding an option overnight worth anything? ──
# Virtual, no orders. Every session it 'buys' the ATM straddle (+ a wing strangle) of the contract the strategy
# trades at OVN_ENTRY_SAMPLES[0], re-quotes it at the next session's OVN_EXIT_SAMPLES, and records both the long and
# the short result at real bid/ask plus 5-level depth. See bnf_overnight.py and EVALUATION.md (amendment 2026-11-27).
SHADOW_OVERNIGHT_ENABLED = True
OVN_ENTRY_SAMPLES = ('15:20', '15:25', '15:28')   # the FIRST is the pre-registered entry; later ones are for the record
OVN_EXIT_SAMPLES = ('09:16', '09:20', '09:30', '10:00', '11:00', '15:00', '15:25')
OVN_EXIT_PRIMARY = '09:20'        # the pre-registered exit; the others are exploratory (descriptive only)
OVN_LOTS = 1
OVN_WING_POINTS = 500             # strangle legs this many index points out (0 = no strangle)
OVN_DEPTH = True                  # 5-level book for the ATM legs at the primary entry and exit
OVN_PRIMARY_TOLERANCE_MIN = 3     # a primary sample later than this is recorded as missed, not taken late
OVN_SAMPLE_TOLERANCE_MIN = 2
OVN_MAX_HOLD_DAYS = 6             # an entry with no exit session inside this many calendar days is abandoned
VIX_SYMBOL = 'NSE:INDIAVIX-INDEX'

# ── NIFTY weekly premium shadow (2026-12-01, owner's request: a strategy that scales with capital) ──
# Virtual, no orders, independent of the BANKNIFTY strategy. Each session at PREM_ENTRY_TIME it 'opens' NIFTY weekly
# straddle / strangle / iron fly / iron condor (strikes sized from the ATM straddle) and marks every leg every
# PREM_MARK_EVERY_MIN minutes to expiry, both sides, real bid/ask, exact costs. PRIMARY = iron condor SHORT held to
# PREM_EXIT_TIME on expiry day. See bnf_premium.py and EVALUATION.md (amendment 2026-12-01).
SHADOW_PREMIUM_ENABLED = True    # ON again 2027-01-01 with wider wings, before its first entry (EVALUATION.md amendment)
PREM_INDEX_SYMBOL = 'NSE:NIFTY50-INDEX'
PREM_LOT_SIZE = 65                # NIFTY lot since Jan 2026
PREM_LOTS = 1
PREM_STRIKE_GAP = 50
PREM_ENTRY_TIME = '15:20'         # pre-registered
PREM_ENTRY_TOLERANCE_MIN = 3
PREM_MIN_DTE = 1                  # calendar days; on expiry day the NEXT weekly is used
PREM_SHORT_MULT = 1.0             # condor/strangle short strikes at ATM +- this x the ATM straddle (~0.8 sigma to expiry)
PREM_WING_POINTS = 400            # condor wings this far beyond the short strikes (200 until 2027-01-01, never traded)
PREM_EXIT_TIME = '15:20'          # pre-registered: close on expiry day at this mark (before settlement: no exercise STT)
PREM_MARK_EVERY_MIN = 5
PREM_FIRST_MARK = '09:20'
PREM_LAST_MARK = '15:25'
PREM_MARK_TOLERANCE_MIN = 2       # a slot not marked within this many minutes is skipped (and simply absent)
PREM_TP_FRAC = 0.5                # exploratory rule: take profit at +50% of the credit ...
PREM_SL_FRAC = 1.0                # ... or stop at a loss equal to the credit (closing cost = 2 x credit)
PREM_CHAIN_STRIKES = 40           # optionchain strikecount: +/- 40 strikes of 50 = +/- 2,000 points (reaches the wings on high-VIX days)
PREM_QUOTE_BATCH = 50             # Fyers quotes accepts up to 50 symbols per request

# -- CHAMPION / CHALLENGER (2026-12-02, owner's call) ----------------------------------------------------------------
# CHAMPION = this module's live config: Rs3.5L book, conviction sizing, no caps, the stock-option engine.
# CHALLENGER = the immediate old strategy (as of commit 7231b37, 2026-12-01): the SAME entry and exit logic on the same market,
# but Rs50,000 book, the 8%-of-book risk budget with a 4-lot ceiling and the drawdown throttle, 2 trades a day, a 30-minute
# cooldown after a loss, BANKNIFTY only. It runs in the same process, in parallel, as a second Runner with its own state and
# logs (<STATE_DIR>/challenger/), sharing the broker, the API budget, the option chain and the PCR history, and NONE of the
# shadow arms. Both decide from identical data, so any difference in results is the sizing/caps (and the stock engine), not luck
# of the draw. CHALLENGER_PIN freezes every entry/exit/sizing parameter at its 2026-12-01 value, so a later change to the champion's
# rules does not silently change the challenger; to change the challenger on purpose, edit the pin and say why in EVALUATION.md.
CHALLENGER_ENABLED = True
CHALLENGER_STATE_SUBDIR = 'challenger'
CHALLENGER_PIN = dict(
    LEVELS=('PDH', 'PDL', 'ORH', 'ORL', 'DAYH', 'DAYL'),
    LEVEL_PROX_PCT=0.15,
    COIL_GATE_ENABLED=True,
    COIL_BARS=6,
    COIL_RATIO_MAX=0.812,
    VOLUME_MODE='off',
    VOL_REL_MIN=1.0,
    VOL_REL_MAX_DRYUP=0.8,
    VOL_BASELINE_SESSIONS=20,
    REQUIRE_HOT_REGIME=True,
    HOT_REGIME_WINDOW=60,
    DIRECTION='toward',
    OI_GATE_ENABLED=True,
    OI_GATE_BLOCKS=True,
    OI_USE_PCR=True,
    OI_USE_WALLS=True,
    OI_WALLS_BLOCKS=False,
    OI_ON_MISSING='pass',
    OI_PCR_Z_MIN=0.0,
    OI_WALL_CLEAR_PCT=0.5,
    OI_WALL_LOOKAHEAD_PCT=1.5,
    OI_SKIP_ON_EXPIRY_DAY=True,
    OI_PCR_HISTORY_SESSIONS=20,
    OI_PCR_MIN_HISTORY=10,
    OI_MAX_SNAPSHOT_AGE_MIN=20,
    HARD_STOP_PREMIUM_PCT=0.25,
    TARGET_PREMIUM_PCT=0.55,
    THESIS_BREAK_BUFFER_PCT=0.05,
    THESIS_CONFIRM_PCT=0.15,
    THESIS_CONFIRM_BARS=6,
    TRAIL_ARM_INDEX_PCT=0.3,
    TRAIL_ATR_MULT=1.5,
    ENTRY_START='09:55',
    ENTRY_END='13:45',
    FORCE_CLOSE='15:00',
    MAX_CONCURRENT_POSITIONS=1,
    MIN_DAYS_TO_EXPIRY=2,
    COMPOUND_ENABLED=True,
    COMPOUND_FLOOR_PCT=0.25,
    RISK_PCT_OF_BOOK=0.08,
    MAX_DEPLOY_PCT=0.5,
    MAX_LOTS=4,
    MIN_LOTS=1,
    DD_THROTTLE_FULL=0.25,
    DD_THROTTLE_MIN_MULT=0.25,
)
CHALLENGER_OVERRIDES = dict(
    STARTING_CAPITAL=50_000, SIZING_MODE='risk', MAX_TRADES_PER_DAY=2, COOLDOWN_BARS_AFTER_LOSS=6, DD_THROTTLE_ENABLED=True,
    STOCKS_ENABLED=False, SHADOW_STALE_ENABLED=False, SHADOW_PROFIT_WAIT_ENABLED=False, SHADOW_EARLY_ENTRY_ENABLED=False,
    SHADOW_OVERNIGHT_ENABLED=False, SHADOW_PREMIUM_ENABLED=False, CHALLENGER_ENABLED=False)

# -- NIFTY 100 stock-option engine (2026-12-02, owner's call: "open trades into NIFTY 100 option trading too") --
# The SAME strategy (coil at a level, break toward it, same exits) on the monthly options of the NIFTY 100 stocks that have
# them (96 of 100), as PAPER trades in their own log (bnf_stock_trades_<date>.jsonl), sharing the BANKNIFTY book and the
# conviction sizing. One position per name, any number of names at once, bounded by cash only. See bnf_stocks.py.
# What is NOT the same: no OI/PCR gate (no per-stock chain history), no volume gate, and the spot-% thresholds are scaled by
# each stock's own daily range relative to BANKNIFTY's (STOCKS_REF_DAILY_RANGE_PCT), because they were calibrated on BANKNIFTY.
STOCKS_ENABLED = False            # 2026-12-07 (amendment): PAUSED. 139 trades, net pnl_pct -2.18%/trade, day-resampled CI
                                  # [-2.52, -1.86], all 4 days negative; ~55% friction, the rest direction. Restart only on a
                                  # pre-registered replay on stock 5-minute history net of the measured spreads.
STOCKS_UNIVERSE_FILE = 'nifty100_universe.json'
STOCKS_REF_DAILY_RANGE_PCT = 1.1  # BANKNIFTY median daily (high-low)/open, 2023-26 (long_history_review.py: 0.94-1.17 by year)
STOCKS_SCALE_MIN = 0.7
STOCKS_SCALE_MAX = 3.0
STOCKS_MAX_SPREAD_PCT = 2.0       # skip an entry whose ATM option spread (ask-bid)/mid exceeds this; liquid names are ~0.5-1.5%
STOCKS_ALLOCATE_BY_SEC = 100      # a bar's setups are ranked by conviction and funded once all are evaluated, or at this age
STOCKS_MAX_CANDIDATES_PER_BAR = 15   # at most this many names get an intraday history request per bar (closest to a level first)
STOCKS_PRESCREEN_SLACK_PCT = 0.05    # the quote prescreen is this much looser than LEVEL_PROX_PCT (x the stock's scale)
STOCKS_API_DAILY_MAX = 1800       # requests the engine may spend a day (budget refuses non-essential ones beyond it)
STOCKS_POLL_SECONDS = 30          # premium poll for open stock positions (one batched request for all of them)
STOCKS_STEP_SOFT_SECONDS = 6      # one engine step never works longer than this, so BANKNIFTY's loop is never starved
STOCKS_CTX_DAYS = 100             # calendar days of daily candles read for PDH/PDL and the regime
STOCKS_MIN_PRIOR_SESSIONS = 25
STOCKS_OR_FETCH_AT = '09:50'      # opening range (first 6 bars) is read once per name after this time
OI_SOURCE = 'fyers'             # 'fyers' | 'nse'. Where the GATE reads its chain from. 'fyers' = the broker's option
                                  # chain for the series the bot actually TRADES (the next monthly on the nearest
                                  # series' expiry day), ~77 calls/day. 'nse' = NSE's public page, which only ever
                                  # returns the NEAREST expiry. NSE is still recorded either way (it alone has IV).
OI_SKIP_ON_EXPIRY_DAY = True      # On the nearest series' expiry day the chain NSE gives us (nse_oi/jugaad returns only the
                                  # NEAREST expiry's rows) is the series that is expiring, not the one the bot trades
                                  # (the next monthly). Its PCR and OI collapse over the day (Oct 27: PCR 0.80 -> 0.60,
                                  # ATM IV 20.7 -> 5.3) and are not comparable with the history, so the gate is skipped
                                  # (passes, and says so) rather than judging on a different instrument.
OI_ON_MISSING = 'pass'            # 'block' | 'pass'. 'pass' since 2026-11-26, when the gate began to refuse for real: a
                                  # chain outage must not stop the bot trading. The decision/trade log says
                                  # 'no chain data' / 'pcr n/a' so those trades can be excluded from the gate's score.
                                  # ('block' while the gate was shadow, so only evaluable trades were counted.)
OI_MISSING_WARN_EVERY_BARS = 6     # 2026-12-07 (audit): a bar judged with no usable chain snapshot is logged at WARNING on the
                                  # first such bar of the day and every 6th after (30 min), and counted in status.json
                                  # (oi_missing). Dec 7 ran all day on missing data with no warning.
OI_PCR_HISTORY_SESSIONS = 20
OI_PCR_MIN_HISTORY = 10


# ── exits ───────────────────────────────────────────────────────────────────
# Hard risk limit on the option premium.
HARD_STOP_PREMIUM_PCT = 0.25      # ORIGIN: the parked system's stop. Its trough
                                  # data showed the best winner dipped -10.9%
                                  # before running +56%, so anything tighter than
                                  # ~11% would have killed it; 25% survived.
TARGET_PREMIUM_PCT = 0.55         # ORIGIN: fired on Oct 21 within 1-2 points of
                                  # the peak twice; every LOWER target tested
                                  # lost money once capped winners were counted.

# Thesis exits: the idea, not the price, says get out.
THESIS_BREAK_BUFFER_PCT = 0.05    # exit if a bar CLOSES back through the far edge
                                  # of the coil by this much (spot %). GUESS.
THESIS_CONFIRM_PCT = 0.15         # the break must carry this far past entry ...
THESIS_CONFIRM_BARS = 6           # ... within this many bars, or the thesis is
                                  # stale and we leave. ORIGIN: parked system's
                                  # losers averaged a +2.6% peak against +29.4%
                                  # for winners -- a trade that has not worked
                                  # early rarely does. GUESS on the exact numbers.

# Profit protection, scaled to volatility rather than a fixed premium distance.
TRAIL_ARM_INDEX_PCT = 0.30        # arms once price is this far in favour (spot %)
TRAIL_ATR_MULT = 1.5              # then exits on a retrace of this many ATR14(5m)
                                  # from the best price. ORIGIN: a fixed 10-point
                                  # premium trail is ~0.13% of spot, much tighter
                                  # than a 30-minute consolidation, and sold the
                                  # Oct 21 NIFTY trade at +4% before it ran +88%.

# Round-trip cost in INDEX terms, for replay only (live uses real rupee costs).
# ORIGIN: ~Rs78 commission and charges on a ~Rs11.6k premium is 0.67% of the
# premium, i.e. ~0.05% of spot at 71 premium-% per index-%; 0.08% adds slippage.
REPLAY_COST_INDEX_PCT = 0.08

# Mapping between index moves and premium, for replay only. Live trading uses the
# real premium. ORIGIN: delta 0.5 on a ~390 premium at spot 55,500, so 0.35% of
# spot (194 pts x 0.5 = 97) is 25% of the premium.
PREMIUM_PCT_PER_INDEX_PCT = 71.4

# ── execution realism (paper fills must not flatter) ─────────────────────────
SLIPPAGE_PCT = 0.005              # fill 0.5% worse than LTP when no bid/ask given
BROKERAGE_PER_ORDER = 20.0
STT_SELL_PCT = 0.0015             # on option SELL premium value. 0.15% since 2026-04-01 (Budget 2026; was 0.10%,
                                  # which this file still said until 2026-12-01: costs were understated ~Rs18/trade)
EXCH_TXN_PCT = 0.0003503          # on option premium turnover
GST_PCT = 0.18                    # on brokerage + exchange charge
STAMP_BUY_PCT = 0.00003

# ── API budget (Fyers Standard plan: 5,000 requests/day, 5/second) ───────────
# The parked system exhausted this at 14:43 on Oct 19 and 13:05 on Oct 21 by
# polling three indices, three strategies and every phantom position. This one
# fetches ONE series once per closed bar and polls an option only while holding.
EXIT_POLL_SECONDS = 20
MAX_API_CALLS_PER_DAY = 4300      # 86% of the 5,000 plan (was 3,000; raised 2026-12-02 for the stock engine and the
                                  # challenger: expected ~2,500-3,000 a day after the polling-cadence fix); entries stop past
                                  # this, exits NEVER stop
API_MIN_GAP_SECONDS = 0.35        # stays under 5 requests/second
# FOUND 2026-12-02: the Standard plan ALSO allows only 50 requests/MINUTE ('You've reached the Standard plan limit of 50
# requests/minute', returned with code -360, the same code as the daily cap, which this bot used to answer with a 30-minute
# freeze of EVERY call, exits included). These keep the whole process under it, with headroom:
API_MAX_PER_MINUTE = 44           # no call of any kind beyond this many in any rolling 60 s
API_OPTIONAL_PER_MINUTE = 34      # non-essential calls stop here, leaving 10 for exits and pricing
STOCKS_PER_MINUTE = 18            # the stock engine's optional calls stop here, leaving 16 for BANKNIFTY and the other arms
RATE_LIMIT_BACKOFF_SECONDS = 1800 # on a daily-cap error, wait half an hour

# ── option-chain recorder: LOGGING ONLY (bnf_chain.py) ───────────────────────
# PCR, max-pain, IV skew and open interest by strike. research/oi_pcr_adx_study.py found no
# directional or magnitude information in them, so NOTHING reads this. It is recorded
# because it cannot be rebuilt later (Fyers deletes expired chains) and the untested ideas
# - event IV crush, strike/expiry choice, positioning near expiry - need it. Source is NSE's
# public website, so it costs NO Fyers requests.
CHAIN_RECORD_ENABLED = True
CHAIN_RECORD_EVERY_MIN = 5            # 15 until 2026-10-22: one failed fetch then left a 30-min-old snapshot, past OI_MAX_SNAPSHOT_AGE_MIN (20), blocking entries
CHAIN_STRIKES_EACH_SIDE = 15          # +/- 15 strikes of 100 = +/- 1,500 points around ATM
CHAIN_FETCH_STALE_SEC = 180           # a fetch hung this long is abandoned so later slots run
CHAIN_LEGACY_HISTORY_FILE = '/opt/trading_bot/live_bot/logs/oi_intraday.jsonl'
                                      # also continue the old 5-min file in its original shape


# ── data & files ────────────────────────────────────────────────────────────
HISTORY_DIR = '/opt/trading_bot/data/banknifty_5min'   # written by the nightly
                                                       # data collector; used for
                                                       # levels and baselines, so
                                                       # they cost no API calls
STATE_DIR = '/opt/trading_bot/bnf_state'
TOKEN_FILE = '/opt/trading_bot/live_bot/logs/token.txt'
LEGACY_DIR = '/opt/trading_bot/live_bot'   # only for FyersAuth (the shared token job)


def validate() -> list:
    """Return a list of problems; empty means the config is coherent."""
    p = []
    if not (0 < RISK_PCT_OF_BOOK <= 0.25):
        p.append('RISK_PCT_OF_BOOK outside (0, 0.25]')
    if not (0 < HARD_STOP_PREMIUM_PCT < 1):
        p.append('HARD_STOP_PREMIUM_PCT must be in (0,1)')
    if TARGET_PREMIUM_PCT <= HARD_STOP_PREMIUM_PCT:
        p.append('target must exceed the stop or the payoff is inverted')
    if ENTRY_START >= ENTRY_END:
        p.append('ENTRY_START must precede ENTRY_END')
    if ENTRY_END >= FORCE_CLOSE:
        p.append('ENTRY_END must precede FORCE_CLOSE')
    if SHADOW_POLL_SECONDS < 20:
        p.append('SHADOW_POLL_SECONDS under 20 would out-poll the real position')
    if OI_SOURCE not in ('fyers', 'nse'):
        p.append("OI_SOURCE must be 'fyers' or 'nse'")
    if DIRECTION not in ('toward', 'away'):
        p.append("DIRECTION must be 'toward' or 'away'")
    if VOLUME_MODE not in ('participate', 'dryup', 'off'):
        p.append("VOLUME_MODE must be 'participate', 'dryup' or 'off'")
    if MAX_LOTS < MIN_LOTS:
        p.append('MAX_LOTS < MIN_LOTS')
    if STARTING_CAPITAL <= 0:
        p.append('STARTING_CAPITAL must be positive')
    if SIZING_MODE not in ('conviction', 'risk', 'flat'):
        p.append("SIZING_MODE must be 'conviction', 'risk' or 'flat'")
    if not (0 < CONV_SLICE_PCT <= 1.0) or not (0 <= CONV_BNF_RESERVE_PCT < 1.0):
        p.append('CONV_SLICE_PCT must be in (0,1] and CONV_BNF_RESERVE_PCT in [0,1)')
    if STOCKS_ENABLED and not (30 <= STOCKS_ALLOCATE_BY_SEC <= 140):
        p.append('STOCKS_ALLOCATE_BY_SEC must be 30..140 (a bar is only acted on for 150 s)')
    if not (0 < CONV_MAX_DEPLOY <= 1.0) or not (0.0 <= CONV_MIN_TO_TRADE < 1.0):
        p.append('CONV_MAX_DEPLOY must be in (0,1] and CONV_MIN_TO_TRADE in [0,1)')
    if API_MIN_GAP_SECONDS < 0.2:
        p.append('API_MIN_GAP_SECONDS would breach 5 requests/second')
    if CHAIN_RECORD_EVERY_MIN < 5:
        p.append('CHAIN_RECORD_EVERY_MIN under 5 would hammer NSE, which rate-limits')
    if OI_ON_MISSING not in ('block', 'pass'):
        p.append("OI_ON_MISSING must be 'block' or 'pass'")
    if SHADOW_OVERNIGHT_ENABLED:
        if not OVN_ENTRY_SAMPLES or list(OVN_ENTRY_SAMPLES) != sorted(OVN_ENTRY_SAMPLES) \
                or OVN_ENTRY_SAMPLES[0] <= FORCE_CLOSE or OVN_ENTRY_SAMPLES[-1] > '15:29':
            p.append('OVN_ENTRY_SAMPLES must be ascending, after FORCE_CLOSE and no later than 15:29')
        if (not OVN_EXIT_SAMPLES or list(OVN_EXIT_SAMPLES) != sorted(OVN_EXIT_SAMPLES)
                or OVN_EXIT_SAMPLES[0] < '09:16' or OVN_EXIT_SAMPLES[-1] > '15:28'):
            p.append('OVN_EXIT_SAMPLES must be ascending, between 09:16 and 15:28')
        if OVN_EXIT_PRIMARY not in OVN_EXIT_SAMPLES:
            p.append('OVN_EXIT_PRIMARY must be one of OVN_EXIT_SAMPLES')
        if OVN_LOTS < 1 or OVN_WING_POINTS < 0:
            p.append('OVN_LOTS must be >= 1 and OVN_WING_POINTS >= 0')
    if SHADOW_PREMIUM_ENABLED:
        if not ('15:00' <= PREM_ENTRY_TIME <= '15:25'):
            p.append('PREM_ENTRY_TIME must be between 15:00 and 15:25')
        if not (PREM_FIRST_MARK <= PREM_EXIT_TIME <= PREM_LAST_MARK <= '15:29'):
            p.append('PREM_EXIT_TIME must lie inside the marking window, which must end by 15:29')
        if PREM_MIN_DTE < 1 or PREM_LOTS < 1 or PREM_WING_POINTS <= 0 or PREM_SHORT_MULT <= 0:
            p.append('PREM_MIN_DTE, PREM_LOTS, PREM_WING_POINTS and PREM_SHORT_MULT must be positive')
        if PREM_MARK_EVERY_MIN < 1 or PREM_MARK_TOLERANCE_MIN >= PREM_MARK_EVERY_MIN:
            p.append('PREM_MARK_TOLERANCE_MIN must be shorter than PREM_MARK_EVERY_MIN')
        if not (0 < PREM_TP_FRAC < 1) or PREM_SL_FRAC <= 0:
            p.append('PREM_TP_FRAC must be in (0,1) and PREM_SL_FRAC positive')
        if not (3 <= PREM_QUOTE_BATCH <= 50):
            p.append('PREM_QUOTE_BATCH must be 3..50 (Fyers limit)')
    if STOCKS_ENABLED:
        if not (0 < STOCKS_SCALE_MIN <= 1.0 <= STOCKS_SCALE_MAX):
            p.append('STOCKS_SCALE_MIN must be <= 1 <= STOCKS_SCALE_MAX')
        if STOCKS_MAX_SPREAD_PCT <= 0 or STOCKS_MAX_CANDIDATES_PER_BAR < 1 or STOCKS_STEP_SOFT_SECONDS < 1:
            p.append('STOCKS_MAX_SPREAD_PCT, STOCKS_MAX_CANDIDATES_PER_BAR and STOCKS_STEP_SOFT_SECONDS must be positive')
        if not (STOCKS_PER_MINUTE < API_OPTIONAL_PER_MINUTE < API_MAX_PER_MINUTE <= 48):
            p.append('need STOCKS_PER_MINUTE < API_OPTIONAL_PER_MINUTE < API_MAX_PER_MINUTE <= 48 (the plan allows 50/minute)')
        if STOCKS_POLL_SECONDS < 10:
            p.append('STOCKS_POLL_SECONDS under 10 would hammer the API')
    if OI_GATE_ENABLED and not (OI_USE_PCR or OI_USE_WALLS):
        p.append('OI_GATE_ENABLED with neither OI_USE_PCR nor OI_USE_WALLS gates nothing')
    if PAPER_TRADE_MODE is not True:
        p.append('this package has no live path; PAPER_TRADE_MODE must be True')
    if not set(LEVELS) <= {'PDH', 'PDL', 'ORH', 'ORL', 'DAYH', 'DAYL'}:
        p.append('unknown level name in LEVELS')
    return p
