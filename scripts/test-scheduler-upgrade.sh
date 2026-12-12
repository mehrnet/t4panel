#!/bin/sh
# Run inside an isolated CI container; both executables are verified artifacts.
set -eu
export T4PANEL_SCHEDULER_CGROUP=0
bots='7654321101 7654321102'
scheduler_pid=
trap 'code=$?; if [ -n "$scheduler_pid" ]; then kill "$scheduler_pid" 2>/dev/null || true; wait "$scheduler_pid" 2>/dev/null || true; fi; if [ "$code" -ne 0 ]; then cat /tmp/scheduler-upgrade.log 2>/dev/null || true; fi; exit "$code"' EXIT
mkdir -p /run/lock /usr/local/libexec/t4panel /etc/t4panel-scheduler \
  /etc/t4panel/php-fpm/8.2/pools /run/t4panel-scheduler /var/lib/t4panel-scheduler \
  /var/lib/t4panel-lifecycle /opt/t4panel/runtime/php
mkdir -m 0755 /etc/t4panel-scheduler/entrypoints
chmod 1777 /run/lock
chmod 0750 /run/t4panel-scheduler
chmod 0700 /var/lib/t4panel-scheduler
python3 /fixture/scripts/provision-scheduler-state.py --fresh-offline-zone
chmod 0755 /var/lib/t4panel-lifecycle /opt/t4panel/runtime/php
install -m 0755 /fixture/deploy/run-cron.py /usr/local/libexec/t4panel/run-cron.py
install -m 0644 /fixture/deploy/t4panel_scheduler_entrypoint.py /usr/local/libexec/t4panel/t4panel_scheduler_entrypoint.py
for module in t4panel_scheduler_cgroup.py t4panel_scheduler_cli.py t4panel_scheduler_output.py t4panel_scheduler_external.py t4panel_scheduler_owner.py; do
  install -m 0644 "/fixture/scripts/$module" "/usr/local/libexec/t4panel/$module"
done
for script in check-t4panel-lifecycle.py check-t4panel-scheduler-owner.py; do
  install -m 0755 "/fixture/scripts/$script" "/usr/local/libexec/t4panel/$script"
done
printf '<?php\n' > /opt/t4panel/runtime/php/bootstrap.php
cat > /usr/bin/php8.2 <<'PHP'
#!/bin/sh
set -eu
printf '%s\n' started >> "$BOTSAZ_INSTANCE_DIR/starts"
exec sleep 180
PHP
chmod 0755 /usr/bin/php8.2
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
printf '%s\n' '{"schema":1,"botIds":["7654321101","7654321102"]}' > /etc/t4panel-scheduler/bots.json
chmod 0644 /etc/t4panel-scheduler/bots.json
/fixture/baseline/t4panel-agent scheduler >/tmp/scheduler-upgrade.log 2>&1 &
scheduler_pid=$!
i=0
until [ -s /t4panel/7654321101/starts ] && [ -s /t4panel/7654321102/starts ]; do
  kill -0 "$scheduler_pid"
  sleep 1; i=$((i + 1)); [ "$i" -lt 80 ] || exit 1
done
kill -9 "$scheduler_pid"
wait "$scheduler_pid" 2>/dev/null || true
/fixture/candidate/t4panel-agent scheduler >>/tmp/scheduler-upgrade.log 2>&1 &
scheduler_pid=$!
wait_for_skip() {
  required=$1
  i=0
  until REQUIRED="$required" python3 - 2>/dev/null <<'PY'
import json
import os
from pathlib import Path
required = int(os.environ['REQUIRED'])
for bot in ('7654321101', '7654321102'):
    state = json.loads((Path('/var/lib/t4panel-scheduler') / (bot + '.json')).read_text())
    assert state['overlap_skips'] >= required
    assert (Path('/t4panel') / bot / 'starts').read_text().splitlines() == ['started']
PY
  do
    kill -0 "$scheduler_pid"
    sleep 1; i=$((i + 1)); [ "$i" -lt 80 ] || exit 1
  done
}
wait_for_skip 1
echo 'candidate retained both surviving cron locks across a new minute'
kill -9 "$scheduler_pid"
wait "$scheduler_pid" 2>/dev/null || true
/fixture/baseline/t4panel-agent scheduler >>/tmp/scheduler-upgrade.log 2>&1 &
scheduler_pid=$!
wait_for_skip 2
echo 'baseline rollback retained both surviving cron locks across another minute'
