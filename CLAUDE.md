# MyRepo — git rules (github.com/varunkamath123/MyRepo, branch master)

The root `C:\quant_trading\CLAUDE.md` evidence standard applies here too. This file covers git and deploy.

## Before you change anything
- Another session may be committing here (futures_v2 / futures-game work). Run `git pull --rebase` before
  starting and before every push. Commit only when the owner asks.
- EC2's `deploy.sh` pulls the WHOLE repo, so anything pushed to master reaches the live host on the next deploy.
- Never commit secrets: `.env`, `*.pem`, `fno-t-bot-new-key*`, `token.txt`, `breeze_keys.json`,
  `logs/upstox_token.txt`. Logs, state JSON and data CSVs are git-ignored on purpose.

## Areas
| Folder | State | Governing doc |
|---|---|---|
| `bnf_breakout/` | ACTIVE paper (FnO host 3.108.16.113, service `bnf_breakout`) | `bnf_breakout/EVALUATION.md` |
| `fno_t_bot/` | PARKED Oct 21 2026 | `fno_t_bot/REBUILD_PLAN.md` |
| `futures_v2/` | ACTIVE futures research + paper books (Kronos host 15.252.13.195) | `futures_v2/README.md`, `journal.md` |
| `research/` | Cross-market ledger: `FALSIFIED.md`, `hypotheses/` | `research/CLAUDE.md` |
| `research_nov2026/` | Nov 2026 Kronos-futures scripts, run on EC2 with hard-coded paths | its README |

## Deploy discipline
- One change per tag; tag BEFORE deploy; note the rollback tag in the commit message.
  Tag families: `v*` (FnO bot), `kronos-fut-v*` and `futures-v2-*` (futures).
- Never leave uncommitted code on EC2: every file that runs there must be in git.
- After any service restart: confirm `systemctl is-active` and read the first log lines.
  A crash-loop from an import inside a function has happened twice.
- Run the area's tests before pushing (e.g. `python bnf_breakout/tests/test_bnf.py` must show 0 failed).
