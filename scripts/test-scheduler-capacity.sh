#!/bin/sh
# Run only in a disposable, network-isolated, resource-limited CI container.
set -eu
count=${T4PANEL_CAPACITY_BOTS:?missing synthetic tenant count}
case "$count" in 10|25|50) ;; *) echo 'unsupported fixture size' >&2; exit 1;; esac
export T4PANEL_SCHEDULER_CGROUP=0
scheduler_pid=
trap 'code=$?; if [ -n "$scheduler_pid" ]; then kill "$scheduler_pid" 2>/dev/null || true; wait "$scheduler_pid" 2>/dev/null || true; fi; if [ "$code" -ne 0 ]; then cat /tmp/scheduler.log 2>/dev/null || true; fi; exit "$code"' EXIT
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
workload=${T4PANEL_CAPACITY_WORKLOAD:-sleep}
case "$workload" in
  sleep) sh /fixture/scripts/test-scheduler-capacity-fake.sh ;;
  php-mariadb) sh /fixture/scripts/test-scheduler-capacity-db.sh start ;;
  *) exit 1 ;;
esac
bots=
i=0
while [ "$i" -lt "$count" ]; do
  bot=$((7654321101 + i))
  bots="$bots $bot"
  user="t4b$bot"
  groupadd --system "$user"
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$user" "$user"
  mkdir -p "/t4panel/$bot/cronbot" "/run/t4panel-runtime/$bot"
  touch "/t4panel/$bot/cronbot/run.php" "/run/lock/t4panel-$bot-php.lock"
  if [ "$workload" = php-mariadb ]; then
    sh /fixture/scripts/test-scheduler-capacity-db.sh prepare "$bot"
    cp /fixture/scripts/test-scheduler-capacity-job.php "/t4panel/$bot/cronbot/run.php"
  fi
  chown -R "$user:$user" "/t4panel/$bot"
  chmod 0750 "/t4panel/$bot" "/t4panel/$bot/cronbot"
  chown "root:$user" "/run/t4panel-runtime/$bot"
  chmod 0750 "/run/t4panel-runtime/$bot"
  chmod 0600 "/run/lock/t4panel-$bot-php.lock"
  printf '; Generated for PHP 8.2\n' > "/etc/t4panel/php-fpm/8.2/pools/$bot.conf"
  printf '{"schema":1,"botId":"%s","owner":"shared"}\n' "$bot" > "/var/lib/t4panel-lifecycle/scheduler-owner-$bot.json"
  printf '{"schema":1,"botId":"%s","path":"cronbot/run.php"}\n' "$bot" > "/etc/t4panel-scheduler/entrypoints/$bot.json"
  i=$((i + 1))
done
T4PANEL_CAPACITY_IDS="$bots" python3 - <<'PY'
import json
import os
from pathlib import Path
path = Path('/etc/t4panel-scheduler/bots.json')
path.write_text(json.dumps({'schema': 1, 'botIds': os.environ['T4PANEL_CAPACITY_IDS'].split()}) + '\n')
path.chmod(0o644)
PY
cpu_before=$(awk '$1 == "usage_usec" { print $2 }' /sys/fs/cgroup/cpu.stat)
/fixture/agent/t4panel-agent scheduler >/tmp/scheduler.log 2>&1 &
scheduler_pid=$!
i=0
while :; do
  kill -0 "$scheduler_pid"
  complete=0
  for bot in $bots; do [ ! -s "/t4panel/$bot/ends" ] || complete=$((complete + 1)); done
  [ "$complete" -eq "$count" ] && break
  sleep 1
  i=$((i + 1))
  [ "$i" -lt 180 ] || { echo 'synthetic cron completion timed out' >&2; exit 1; }
done
cpu_after=$(awk '$1 == "usage_usec" { print $2 }' /sys/fs/cgroup/cpu.stat)
if [ "$workload" = php-mariadb ]; then
  for bot in $bots; do sh /fixture/scripts/test-scheduler-capacity-db.sh verify "$bot"; done
fi
cpu_first=$(cat /tmp/t4capacity-first/cpu)
T4PANEL_CAPACITY_IDS="$bots" T4PANEL_CAPACITY_CPU_US="$((cpu_after - cpu_before))" \
  T4PANEL_CAPACITY_BUSY_CPU_US="$((cpu_after - cpu_first))" python3 /fixture/scripts/test-scheduler-capacity-result.py
