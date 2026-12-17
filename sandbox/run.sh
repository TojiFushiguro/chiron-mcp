#!/bin/sh
# The trusted start of one Ask code box (chiron_mcp/runner.py starts the box; see the notes
# there). It runs as nobody, with no network, in a fresh box that is deleted afterwards.
#
#   stdin:  a tar of the inputs: main.py or main.R, and the data files
#   stdout: a tar of run/ (what the code saved in its working folder, the data in run/in
#           left out) and meta/ (its printed output, errors, exit code and run time)
#
# The code runs in /work/run with its data in /work/run/in. It never writes to this stdout:
# its own output goes to files. The runner reads the tar as untrusted (plain files with
# plain names, allowed kinds, size caps), because the code runs beside this script and could
# tamper with it; that would only spoil its own run.
set -u
umask 022
lang="${1:-}"
secs="${2:-60}"
case "$secs" in ''|*[!0-9]*) secs=60 ;; esac

mkdir -p /work/run/in /work/meta || exit 90
tar -x -o -f - -C /work/run/in 2>/dev/null || exit 91
case "$lang" in
  python) src=main.py ;;
  r)      src=main.R ;;
  *)      echo "unknown language: $lang" >/work/meta/.stderr; src= ;;
esac
if [ -n "$src" ]; then
  mv "/work/run/in/$src" "/work/$src" 2>/dev/null || exit 93
fi
cd /work/run || exit 92

start=$(date +%s)
case "$lang" in
  python) timeout -s KILL "$secs" python3 -I /work/main.py </dev/null >/work/meta/.stdout 2>/work/meta/.stderr ;;
  r)      timeout -s KILL "$secs" Rscript --vanilla /work/main.R </dev/null >/work/meta/.stdout 2>/work/meta/.stderr ;;
  *)      false ;;
esac
code=$?
end=$(date +%s)
printf '%s\n' "$code" >/work/meta/.exit
printf '%s\n' "$((end - start))" >/work/meta/.seconds
exec tar -c -f - -C /work --exclude=run/in meta run
