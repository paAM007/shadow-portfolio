#!/bin/sh
# Daily batch: after the market closes, load the day's prices and the real fund's NAV, then strike
# every active programme's NAV. Runs once a day at SHADOWPF_DAILY_AT (24h, local time, default 19:30 IST:
# NSE bhavcopies are out by about 18:00 and AMFI NAVs by about 23:00 for most schemes, so set it later
# if your real fund publishes late). A failed day is retried the next evening; run-days catches up in order.
set -u
AT="${SHADOWPF_DAILY_AT:-19:30}"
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
