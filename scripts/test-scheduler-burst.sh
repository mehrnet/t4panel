#!/bin/sh
# Six disposable bots must all run within a minute with four worker slots.
set -eu
repo=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
docker run -i --rm --network none -e "T4PANEL_TEST_BURST_MODE=${T4PANEL_TEST_BURST_MODE:-short}" \
  -v "$repo/target/debug/t4panel-agent:/agent:ro" \
  -v "$repo/deploy/shared-scheduler/run-cron.py:/run-cron.py:ro" \
  -v "$repo/deploy/shared-scheduler/t4panel_scheduler_entrypoint.py:/t4panel_scheduler_entrypoint.py:ro" \
  -v "$repo/scripts/t4panel_scheduler_cgroup.py:/t4panel_scheduler_cgroup.py:ro" \
  -v "$repo/scripts/t4panel_scheduler_cli.py:/t4panel_scheduler_cli.py:ro" \
  -v "$repo/scripts/t4panel_scheduler_output.py:/t4panel_scheduler_output.py:ro" \
  -v "$repo/scripts/t4panel_scheduler_external.py:/t4panel_scheduler_external.py:ro" \
  -v "$repo/scripts/check-t4panel-lifecycle.py:/check-t4panel-lifecycle.py:ro" \
  -v "$repo/scripts/check-t4panel-scheduler-owner.py:/check-t4panel-scheduler-owner.py:ro" \
  -v "$repo/scripts/t4panel_scheduler_owner.py:/t4panel_scheduler_owner.py:ro" \
  -v "$repo/scripts/provision-scheduler-state.py:/provision-scheduler-state.py:ro" \
  t4panel-scheduler-test:ci /bin/sh -eu <<'CONTAINER'
export T4PANEL_SCHEDULER_CGROUP=0
trap 'code=$?; if [ "$code" -ne 0 ]; then cat /tmp/scheduler.log 2>/dev/null || true; for bot in $bots; do cat "/var/lib/t4panel-scheduler/$bot.json" 2>/dev/null || true; done; fi; exit "$code"' EXIT
bots="7654321101 7654321102 7654321103 7654321104 7654321105 7654321106"
mkdir -p /run/lock /usr/local/libexec/t4panel /etc/t4panel-scheduler \
  /etc/t4panel/php-fpm/8.2/pools /run/t4panel-scheduler /var/lib/t4panel-scheduler \
  /var/lib/t4panel-lifecycle /opt/t4panel/runtime/php
mkdir -m 0755 /etc/t4panel-scheduler/entrypoints
chmod 1777 /run/lock
chmod 0750 /run/t4panel-scheduler
chmod 0700 /var/lib/t4panel-scheduler
python3 /provision-scheduler-state.py --fresh-offline-zone
chmod 0755 /var/lib/t4panel-lifecycle /opt/t4panel/runtime/php
mkdir -m 1777 /tmp/burst-active
touch /tmp/burst-count
chmod 0666 /tmp/burst-count
install -m 0755 /run-cron.py /usr/local/libexec/t4panel/run-cron.py
install -m 0644 /t4panel_scheduler_entrypoint.py /usr/local/libexec/t4panel/t4panel_scheduler_entrypoint.py
install -m 0644 /t4panel_scheduler_cgroup.py /usr/local/libexec/t4panel/t4panel_scheduler_cgroup.py
install -m 0644 /t4panel_scheduler_cli.py /usr/local/libexec/t4panel/t4panel_scheduler_cli.py
install -m 0644 /t4panel_scheduler_output.py /usr/local/libexec/t4panel/t4panel_scheduler_output.py
install -m 0644 /t4panel_scheduler_external.py /usr/local/libexec/t4panel/t4panel_scheduler_external.py
install -m 0755 /check-t4panel-lifecycle.py /usr/local/libexec/t4panel/check-t4panel-lifecycle.py
install -m 0755 /check-t4panel-scheduler-owner.py /usr/local/libexec/t4panel/check-t4panel-scheduler-owner.py
install -m 0644 /t4panel_scheduler_owner.py /usr/local/libexec/t4panel/t4panel_scheduler_owner.py
printf '<?php\n' > /opt/t4panel/runtime/php/bootstrap.php
cat > /usr/bin/php8.2 <<'PHP'
#!/bin/sh
touch "/tmp/burst-active/$T4PANEL_BOT_ID"
trap 'rm -f "/tmp/burst-active/$T4PANEL_BOT_ID"' EXIT
find /tmp/burst-active -type f | wc -l >> /tmp/burst-count
printf '%s\n' started >> "$BOTSAZ_INSTANCE_DIR/starts"
sleep 2
PHP
chmod 0755 /usr/bin/php8.2
if [ "$T4PANEL_TEST_BURST_MODE" = saturation ]; then
  sed -i 's/sleep 2/sleep 65/' /usr/bin/php8.2
fi
for bot in $bots; do
  user="t4b$bot"
  groupadd --system "$user"
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$user" "$user"
  mkdir -p "/t4panel/$bot/cronbot" "/run/t4panel-runtime/$bot"
  touch "/t4panel/$bot/cronbot/run.php" "/run/lock/t4panel-$bot-php.lock"
  chown -R "$user:$user" "/t4panel/$bot"
  chmod 0750 "/t4panel/$bot" "/t4panel/$bot/cronbot"
  chown "root:$user" "/run/t4panel-runtime/$bot"
  chmod 0750 "/run/t4panel-runtime/$bot"
  chmod 0600 "/run/lock/t4panel-$bot-php.lock"
  printf '; Generated for PHP 8.2\n' > "/etc/t4panel/php-fpm/8.2/pools/$bot.conf"
  printf '{"schema":1,"botId":"%s","owner":"shared"}\n' "$bot" > "/var/lib/t4panel-lifecycle/scheduler-owner-$bot.json"
  printf '{"schema":1,"botId":"%s","path":"cronbot/run.php"}\n' "$bot" > "/etc/t4panel-scheduler/entrypoints/$bot.json"
done
printf '%s\n' '{"schema":1,"botIds":["7654321101","7654321102","7654321103","7654321104","7654321105","7654321106"]}' > /etc/t4panel-scheduler/bots.json
chmod 0644 /etc/t4panel-scheduler/bots.json
/agent scheduler >/tmp/scheduler.log 2>&1 &
pid=$!
i=0
if [ "$T4PANEL_TEST_BURST_MODE" = saturation ]; then
  until python3 - 2>/dev/null <<'PY'
import json
from pathlib import Path
waiting = []
for path in Path('/run/t4panel-scheduler').glob('*.json'):
    status = json.loads(path.read_text())
    if status.get('activity') == 'waiting' and isinstance(status.get('queuedSince'), int):
        waiting.append(status)
assert len(waiting) == 2
PY
  do
    kill -0 "$pid"
    sleep 1; i=$((i+1)); [ "$i" -lt 75 ] || exit 1
  done
  echo 'two capacity-limited bots reported waiting and their queued time'
  kill -9 "$pid"
  wait "$pid" 2>/dev/null || true
  /agent scheduler >>/tmp/scheduler.log 2>&1 &
  pid=$!
  restart=0
  until python3 - 2>/dev/null <<'PY'
import json
from pathlib import Path
states = [json.loads(path.read_text()) for path in Path('/var/lib/t4panel-scheduler').glob('765432*.json')]
assert len(states) == 6
assert sum(state.get('pending_minute') is not None for state in states) == 2
assert sum(state.get('interrupted', 0) for state in states) == 4
PY
  do
    kill -0 "$pid"
    sleep 1; restart=$((restart+1)); [ "$restart" -lt 12 ] || exit 1
  done
  echo 'scheduler restored two pending ticks without restarting four surviving runners'
fi
i=0
while :; do
  kill -0 "$pid"
  count=0
  for bot in $bots; do [ ! -s "/t4panel/$bot/starts" ] || count=$((count+1)); done
  [ "$count" -eq 6 ] && break
  sleep 1; i=$((i+1)); [ "$i" -lt 155 ] || exit 1
done
python3 - <<'PY'
import json
import os
from pathlib import Path
bots = [str(7654321101 + n) for n in range(6)]
concurrency = [int(value) for value in Path('/tmp/burst-count').read_text().splitlines()]
assert len(concurrency) == 6 and max(concurrency) <= 4, concurrency
skips, coalesced = [], []
for bot in bots:
    state = json.loads((Path('/var/lib/t4panel-scheduler') / f'{bot}.json').read_text())
    assert state['attempts'] == 1, (bot, state)
    skips.append(state['capacity_skips'])
    coalesced.append(state.get('capacity_coalesced', 0))
if os.environ['T4PANEL_TEST_BURST_MODE'] == 'saturation':
    assert sorted(coalesced) == [0, 0, 0, 0, 1, 1], coalesced
else:
    assert coalesced == [0] * 6, coalesced
assert skips == [0] * 6, skips
PY
kill "$pid"
wait "$pid" 2>/dev/null || true
echo "six-bot scheduler burst verified: $T4PANEL_TEST_BURST_MODE"
CONTAINER
