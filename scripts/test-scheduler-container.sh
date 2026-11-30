#!/bin/sh
# Disposable container rehearsal: a child survives restart and its per-bot lock prevents overlap.
set -eu
repo=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cargo build -p t4panel-agent >/dev/null
docker run -i --rm --network none -v "$repo/target/debug/t4panel-agent:/agent:ro" debian:trixie-slim /bin/sh -eu <<'CONTAINER'
trap 'code=$?; if [ "$code" -ne 0 ]; then echo "scheduler fixture failed: $code"; cat /run/t4panel-scheduler/8863203143.json 2>/dev/null || true; cat /var/lib/t4panel-scheduler/8863203143.json 2>/dev/null || true; ls -l /run/lock/t4panel-test.lock /run/t4panel-runtime/8863203143 2>/dev/null || true; fi; exit "$code"' EXIT
useradd -M -s /usr/sbin/nologin t4pilot886320
mkdir -p /run/t4panel-scheduler /run/t4panel-runtime/8863203143 /var/lib/t4panel-scheduler /etc/t4panel-pizza-pilot /t4panel/8863203143
mkdir -p /run/lock
chmod 777 /t4panel/8863203143
cat > /etc/t4panel-pizza-pilot/run-cron.sh <<"RUNNER"
#!/bin/sh
exec 9</run/lock/t4panel-test.lock
flock -n 9 || exit 75
touch /t4panel/8863203143/lock-acquired
while [ -e /t4panel/8863203143/wait-after-lock ]; do sleep .05; done
[ ! -e /run/t4panel-runtime/8863203143/draining ] || exit 75
echo started >> /t4panel/8863203143/starts
exec sleep 95
RUNNER
chmod 755 /etc/t4panel-pizza-pilot/run-cron.sh
touch /run/lock/t4panel-test.lock
chmod 644 /run/lock/t4panel-test.lock
export T4PANEL_SCHEDULER_LOCK=/run/lock/t4panel-test.lock
touch /t4panel/8863203143/wait-after-lock
runuser -u t4pilot886320 -- /etc/t4panel-pizza-pilot/run-cron.sh &
race=$!
i=0
until [ -e /t4panel/8863203143/lock-acquired ]; do
  sleep .1; i=$((i+1)); [ "$i" -lt 30 ] || exit 1
done
touch /run/t4panel-runtime/8863203143/draining
chmod 600 /run/t4panel-runtime/8863203143/draining
rm /t4panel/8863203143/wait-after-lock
set +e
wait "$race"
race_status=$?
set -e
[ "$race_status" -eq 75 ]
[ ! -e /t4panel/8863203143/starts ]
echo "runner rechecked drain after acquiring the PHP lock"
rm /run/t4panel-runtime/8863203143/draining
touch /run/t4panel-runtime/8863203143/draining
chmod 600 /run/t4panel-runtime/8863203143/draining
/agent scheduler-pilot &
first=$!
i=0
until grep -q '"paused":true' /run/t4panel-scheduler/8863203143.json 2>/dev/null; do
  sleep 1; i=$((i+1)); [ "$i" -lt 30 ] || exit 1
done
echo "scheduler reported paused before any cron launch"
[ ! -e /t4panel/8863203143/starts ]
rm /run/t4panel-runtime/8863203143/draining
i=0
until [ -s /t4panel/8863203143/starts ] && grep -q "\"running\":true" /var/lib/t4panel-scheduler/8863203143.json 2>/dev/null; do
  sleep 1; i=$((i+1)); [ "$i" -lt 70 ] || exit 1
done
echo "scheduler launched one cron child"
kill -9 "$first"
wait "$first" 2>/dev/null || true
touch /run/t4panel-runtime/8863203143/draining
chmod 600 /run/t4panel-runtime/8863203143/draining
/agent scheduler-pilot &
second=$!
i=0
until grep -q '"activity":"draining"' /run/t4panel-scheduler/8863203143.json 2>/dev/null &&
      grep -q '"running":true' /run/t4panel-scheduler/8863203143.json 2>/dev/null &&
      grep -q '"paused":false' /run/t4panel-scheduler/8863203143.json 2>/dev/null; do
  sleep 1; i=$((i+1)); [ "$i" -lt 10 ] || exit 1
done
echo "restarted scheduler detected the surviving cron while draining"
[ "$(wc -l < /t4panel/8863203143/starts)" -eq 1 ]
rm /run/t4panel-runtime/8863203143/draining
i=0
until grep -q '"overlapSkips":1' /run/t4panel-scheduler/8863203143.json; do
  sleep 1; i=$((i+1)); [ "$i" -lt 70 ] || exit 1
done
echo "restarted scheduler skipped its due minute while the child held the lock"
[ "$(wc -l < /t4panel/8863203143/starts)" -eq 1 ]
grep -q "\"interrupted\":1" /run/t4panel-scheduler/8863203143.json
kill "$second"
wait "$second" 2>/dev/null || true
echo "scheduler drain paused launches and restart skipped a due tick while the surviving child held its lock"
CONTAINER
