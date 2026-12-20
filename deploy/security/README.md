# Ask's security checks on the server

The Security tab on Ask's admin page shows what these checks found: the 14 protections, each
with its checks, when they last ran and whether they passed, the runs, and an alert when
something failed or the checks stopped running. Only admins (Chiron superusers) see the tab.

The checks never run inside Ask. A timer on the server runs `checks.py` every minute; it
starts each check in a short-lived container of its own and writes what it found into
`deploy/security-state/results/`, which Ask can only read. An admin's **Run** or **Stop**
leaves one small request file for the timer; that is all Ask can do with the checks.

## What runs, and when

| | What | Time | Cost |
|---|---|---|---|
| Quick checks | the live pages and their policy, the containers' locks, Ask's log, 30 suites in Ask's own image (no network), the code boxes' walls | about 12 minutes | none |
| Full checks | the quick ones, then 61 real questions as test accounts, each figure against raw SQL | about 1.5 hours | about 60 cents |

Every night at 07:00 UTC: the full checks on Sundays, the quick ones on the other days. A night
the server missed is not made up during the day. From the tab, a full run at most every 6 hours
and a quick one at most every 30 minutes, one at a time.

The full checks use the test dataset (`synthea-10k`, or `ASK_CHECKS_DATASET`) and the demo
accounts, and remove the conversations and sessions they made.

## Set it up (once, as root)

```sh
cd /home/ec2-user/chiron-mcp            # the server's copy of the repo
sudo python3 deploy/security/checks.py install
(cd deploy && docker compose up -d --no-build ask)   # Ask with the two folders mounted
```

`install` makes `deploy/security-state/` (results readable by all, requests for Ask's user
only, logs for root only) and the systemd timer `chiron-ask-checks.timer`. Recreating the Ask
container is a few seconds: pick a moment when nobody is mid-answer.

## By hand

```sh
sudo python3 deploy/security/checks.py status        # the last runs
sudo python3 deploy/security/checks.py run quick     # now, in this terminal
sudo systemctl disable --now chiron-ask-checks.timer # off (the tab then says the timer stopped)
```

Each check's full output is in `deploy/security-state/logs/<run>/`, readable by root only:
the question suites' logs hold answers' text, so Ask never shows them.

## What keeps it safe

- Ask gains nothing it could misuse: it reads the results folder (mounted read-only) and can
  leave a request whose only effect is a quick run, a full run or a stop. The timer reads a
  request only if it is a small regular file owned by Ask's user, never a link; it acts on the
  kind alone, and keeps its own limits whatever Ask says.
- Every command is run without a shell and with fixed arguments. The suites in Ask's image run
  with no network and no Linux powers; the real questions run in a short-lived copy of the Ask
  container (its own memory), never in the live one.
- The results hold counts, suite names and the names of failed checks: never an answer, a
  value from the data, or a check's output.
- The timer runs as root, from the server's copy of the repo (it needs Docker). Keep that copy
  writable only by people who may already use sudo on the server.
