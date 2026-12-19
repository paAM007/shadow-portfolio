#!/bin/sh
# Daily batch: after the market closes, load the day's prices and the real fund's NAV, then strike
# every active programme's NAV. Runs once a day at SHADOWPF_DAILY_AT (24h, local time, default 23:15 IST:
# NSE bhavcopies are out by about 18:00 and AMFI NAVs by about 23:00 for most schemes). load-market
# catches up days whose NAV came late, and run-days processes them in order.
set -u
AT="${SHADOWPF_DAILY_AT:-23:15}"
run() {
  echo "$(date -Iseconds) loading market data"
  shadowpf load-market || echo "$(date -Iseconds) load-market reported a problem; see above"
  echo "$(date -Iseconds) running pending days"
  shadowpf run-days || echo "$(date -Iseconds) run-days stopped early; it will resume tomorrow"
}
[ "${1:-}" = "--now" ] && { run; exit 0; }
while true; do
  now=$(date +%s)
  next=$(date -d "today $AT" +%s)
  [ "$next" -le "$now" ] && next=$(date -d "tomorrow $AT" +%s)
  echo "$(date -Iseconds) next run at $(date -d "@$next" -Iseconds)"
  sleep $((next - now))
  run
done
