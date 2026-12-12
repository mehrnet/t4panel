#!/bin/sh
# Disposable two-tenant rehearsal; built and executed only by GitHub Actions.
set -eu
repo=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cargo build -p t4panel-agent >/dev/null
docker build --file "$repo/scripts/t4panel-scheduler-test.Dockerfile" \
  --tag t4panel-scheduler-test:ci "$repo/scripts" >/dev/null
docker run -i --rm --network none \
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
  t4panel-scheduler-test:ci \
  /bin/sh -eu <<'CONTAINER'
export T4PANEL_SCHEDULER_CGROUP=0
trap 'code=$?; if [ "$code" -ne 0 ]; then cat /tmp/first-scheduler.log 2>/dev/null || true; for bot in 8863203143 8973044179; do cat "/run/t4panel-scheduler/$bot.json" 2>/dev/null || true; cat "/var/lib/t4panel-scheduler/$bot.json" 2>/dev/null || true; ls -l "/run/lock/t4panel-$bot-php.lock" 2>/dev/null || true; done; fi; exit "$code"' EXIT

users="8863203143 8973044179"
mkdir -p /run/lock
chmod 1777 /run/lock
for bot in $users; do
  user="t4b$bot"
  groupadd --system "$user"
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin \
    --gid "$user" "$user"
  if [ "$bot" = 8973044179 ]; then cron_dir=cron; cron_file=cron.php; else cron_dir=cronbot; cron_file=run.php; fi
  mkdir -p "/t4panel/$bot/$cron_dir" "/run/t4panel-runtime/$bot"
  chown -R "$user:$user" "/t4panel/$bot"
  chmod 0750 "/t4panel/$bot"
  chmod 0750 "/t4panel/$bot/$cron_dir"
  chown "root:$user" "/run/t4panel-runtime/$bot"
  chmod 0750 "/run/t4panel-runtime/$bot"
  touch "/run/lock/t4panel-$bot-php.lock"
  chmod 0600 "/run/lock/t4panel-$bot-php.lock"
  touch "/t4panel/$bot/$cron_dir/$cron_file"
  chown "$user:$user" "/t4panel/$bot/$cron_dir/$cron_file"
done

mkdir -p /usr/local/libexec/t4panel /etc/t4panel-scheduler \
  /etc/t4panel/php-fpm/8.2/pools /etc/t4panel/php-fpm/8.5/pools \
  /run/t4panel-scheduler /var/lib/t4panel-scheduler \
  /var/lib/t4panel-lifecycle /opt/t4panel/runtime/php \
  /opt/t4panel/php/8.5/usr/bin /opt/t4panel/php/8.5/config/conf.d
mkdir -m 0755 /etc/t4panel-scheduler/entrypoints
chmod 0750 /run/t4panel-scheduler
chmod 0700 /var/lib/t4panel-scheduler
chmod 0755 /var/lib/t4panel-lifecycle
chmod 0755 /opt/t4panel/runtime/php
for bot in $users; do
  printf '{"schema":1,"botId":"%s","owner":"shared"}\n' "$bot" \
    > "/var/lib/t4panel-lifecycle/scheduler-owner-$bot.json"
  if [ "$bot" = 8973044179 ]; then script=cron/cron.php; else script=cronbot/run.php; fi
  printf '{"schema":1,"botId":"%s","path":"%s"}\n' "$bot" "$script" \
    > "/etc/t4panel-scheduler/entrypoints/$bot.json"
done
install -m 0755 /run-cron.py /usr/local/libexec/t4panel/run-cron.py
install -m 0644 /t4panel_scheduler_entrypoint.py /usr/local/libexec/t4panel/t4panel_scheduler_entrypoint.py
install -m 0644 /t4panel_scheduler_cgroup.py /usr/local/libexec/t4panel/t4panel_scheduler_cgroup.py
install -m 0644 /t4panel_scheduler_cli.py /usr/local/libexec/t4panel/t4panel_scheduler_cli.py
install -m 0644 /t4panel_scheduler_output.py /usr/local/libexec/t4panel/t4panel_scheduler_output.py
install -m 0644 /t4panel_scheduler_external.py /usr/local/libexec/t4panel/t4panel_scheduler_external.py
install -m 0755 /check-t4panel-lifecycle.py \
  /usr/local/libexec/t4panel/check-t4panel-lifecycle.py
install -m 0755 /check-t4panel-scheduler-owner.py \
  /usr/local/libexec/t4panel/check-t4panel-scheduler-owner.py
install -m 0644 /t4panel_scheduler_owner.py /usr/local/libexec/t4panel/t4panel_scheduler_owner.py
printf '<?php\n' > /opt/t4panel/runtime/php/bootstrap.php
printf '; Generated for PHP 8.2\n' > /etc/t4panel/php-fpm/8.2/pools/8863203143.conf
printf '; Generated for PHP 8.5\n' > /etc/t4panel/php-fpm/8.5/pools/8973044179.conf
chmod 0644 /etc/t4panel/php-fpm/8.2/pools/8863203143.conf /etc/t4panel/php-fpm/8.5/pools/8973044179.conf

write_php() {
  path=$1
  cat > "$path" <<'PHP'
#!/bin/sh
printf '%s %s %s %s\n' "$T4PANEL_BOT_ID" "$(id -u)" "$PHPRC" "$PWD" > "$BOTSAZ_INSTANCE_DIR/execution"
echo started >> "$BOTSAZ_INSTANCE_DIR/starts"
exec sleep 95
PHP
  chmod 0755 "$path"
}
write_php /usr/bin/php8.2
write_php /opt/t4panel/php/8.5/usr/bin/php8.5

cat > /etc/t4panel-scheduler/bots.json <<'ROSTER'
{"schema":1,"botIds":["8863203143","8973044179"]}
ROSTER
chmod 0644 /etc/t4panel-scheduler/bots.json

# The root dispatcher must refuse both lock contention and a bot-local drain.
rm /var/lib/t4panel-lifecycle/scheduler-owner-8863203143.json
set +e
/usr/local/libexec/t4panel/run-cron.py 8863203143
owner_status=$?
set -e
[ "$owner_status" -eq 75 ]
printf '%s\n' '{"schema":1,"botId":"8863203143","owner":"shared"}' > /var/lib/t4panel-lifecycle/scheduler-owner-8863203143.json
exec 8</run/lock/t4panel-8863203143-php.lock
flock -n 8
set +e
/usr/local/libexec/t4panel/run-cron.py 8863203143
busy_status=$?
set -e
[ "$busy_status" -eq 75 ]
flock -u 8
touch /run/t4panel-runtime/8863203143/draining
chmod 0600 /run/t4panel-runtime/8863203143/draining
set +e
/usr/local/libexec/t4panel/run-cron.py 8863203143
drain_status=$?
set -e
[ "$drain_status" -eq 75 ]
rm /run/t4panel-runtime/8863203143/draining
echo "root cron dispatcher enforced the tenant lock and drain fence"

printf '%s\n' '{"schema":1,"botId":"8863203143","owner":"legacy"}' > /var/lib/t4panel-lifecycle/scheduler-owner-8863203143.json
set +e
/usr/local/libexec/t4panel/run-cron.py 8863203143
owner_status=$?
set -e
[ "$owner_status" -eq 75 ]
printf '%s\n' '{"schema":1,"botId":"8863203143","owner":"transition"}' > /var/lib/t4panel-lifecycle/scheduler-owner-8863203143.json
set +e
/usr/local/libexec/t4panel/run-cron.py 8863203143
owner_status=$?
set -e
[ "$owner_status" -eq 75 ]
printf '%s\n' 'invalid' > /var/lib/t4panel-lifecycle/scheduler-owner-8863203143.json
set +e
/usr/local/libexec/t4panel/run-cron.py 8863203143
owner_status=$?
set -e
[ "$owner_status" -eq 74 ]
printf '%s\n' '{"schema":1,"botId":"8863203143","owner":"shared"}' > /var/lib/t4panel-lifecycle/scheduler-owner-8863203143.json
echo "shared cron dispatcher enforced durable legacy ownership"

chown root:root /t4panel/8863203143
set +e
/usr/local/libexec/t4panel/run-cron.py 8863203143 >/tmp/unsafe-worktree.log 2>&1
unsafe_worktree_status=$?
set -e
[ "$unsafe_worktree_status" -eq 74 ]
chown t4b8863203143:t4b8863203143 /t4panel/8863203143
echo "root cron dispatcher rejected a worktree owned by another identity"

cat > /var/lib/t4panel-lifecycle/8863203143.json <<'STOPPED'
{"schema":1,"botId":"8863203143","state":"stopped","updatedAt":1}
STOPPED
chmod 0644 /var/lib/t4panel-lifecycle/8863203143.json
# A corrupt bot-local state must not prevent a peer from being scheduled.
python3 /provision-scheduler-state.py --fresh-offline-zone
mkdir /var/lib/t4panel-scheduler/8863203143.json
/agent scheduler >/tmp/first-scheduler.log 2>&1 &
first=$!
i=0
until [ -e /run/t4panel-scheduler/scheduler.lock ] &&
      [ -s /run/t4panel-scheduler/8973044179.json ]; do
  sleep .1; i=$((i+1)); [ "$i" -lt 50 ] || exit 1
done
kill -0 "$first"
[ ! -e /run/t4panel-scheduler/8863203143.json ]
i=0
until [ -s /t4panel/8973044179/starts ]; do
  kill -0 "$first"
  sleep 1; i=$((i+1)); [ "$i" -lt 70 ] || exit 1
done
python3 -c 'import json; assert "8863203143" in json.load(open("/var/lib/t4panel-scheduler/fault-reservations.json"))["bots"]'
printf '%s\n' '{"schema":1,"botIds":[]}' > /etc/t4panel-scheduler/bots.next
chmod 0644 /etc/t4panel-scheduler/bots.next
mv /etc/t4panel-scheduler/bots.next /etc/t4panel-scheduler/bots.json
sleep 6
kill -9 "$first"
wait "$first" 2>/dev/null || true
/agent scheduler >>/tmp/first-scheduler.log 2>&1 &
first=$!
sleep 2
kill -0 "$first"
python3 -c 'import json; assert set(json.load(open("/var/lib/t4panel-scheduler/fault-reservations.json"))["bots"]) == {"8863203143", "8973044179"}'
python3 -c 'import json; s=json.load(open("/run/t4panel-scheduler/8973044179.json")); assert s["running"] and not s["enabled"]'
printf '%s\n' '{"schema":1,"botIds":["8863203143","8973044179"]}' > /etc/t4panel-scheduler/bots.next
chmod 0644 /etc/t4panel-scheduler/bots.next
mv /etc/t4panel-scheduler/bots.next /etc/t4panel-scheduler/bots.json
rmdir /var/lib/t4panel-scheduler/8863203143.json
[ "$(grep -c 'scheduler initialization failed for 8863203143' /tmp/first-scheduler.log)" -eq 1 ]
echo "peer cron started while bot-local scheduler state was invalid"
set +e
/agent scheduler >/tmp/duplicate-scheduler.log 2>&1
duplicate_status=$?
set -e
[ "$duplicate_status" -ne 0 ]
grep -q 'scheduler is already active' /tmp/duplicate-scheduler.log
echo "scheduler singleton lock rejected a second owner"
i=0
until grep -q '"paused":true' /run/t4panel-scheduler/8863203143.json 2>/dev/null &&
      [ -s /t4panel/8973044179/starts ]; do
  sleep 1; i=$((i+1)); [ "$i" -lt 70 ] || exit 1
done
python3 -c 'import json; assert set(json.load(open("/var/lib/t4panel-scheduler/fault-reservations.json"))["bots"]) == {"8863203143", "8973044179"}'
grep -q "8973044179 $(id -u t4b8973044179) /opt/t4panel/php/8.5/config/php.ini /t4panel/8973044179" /t4panel/8973044179/execution
before=$(python3 -c 'import json; print(json.load(open("/run/t4panel-scheduler/8973044179.json"))["observedAt"])')
chmod 0666 /run/lock/t4panel-8863203143-php.lock
i=0
while :; do
  kill -0 "$first"
  after=$(python3 -c 'import json; print(json.load(open("/run/t4panel-scheduler/8973044179.json"))["observedAt"])')
  [ "$after" -gt "$before" ] && break
  sleep 1; i=$((i+1)); [ "$i" -lt 12 ] || exit 1
done
[ ! -s /t4panel/8863203143/starts ]
[ "$(grep -c 'scheduler poll failed for 8863203143' /tmp/first-scheduler.log)" -eq 1 ]
chmod 0600 /run/lock/t4panel-8863203143-php.lock
echo "unsafe tenant lock did not stop the scheduler or its healthy peer"
before=$after
chmod 0777 /run/t4panel-runtime/8863203143
i=0
while :; do
  kill -0 "$first"
  after=$(python3 -c 'import json; print(json.load(open("/run/t4panel-scheduler/8973044179.json"))["observedAt"])')
  [ "$after" -gt "$before" ] && break
  sleep 1; i=$((i+1)); [ "$i" -lt 12 ] || exit 1
done
[ "$(grep -c 'scheduler drain check failed for 8863203143' /tmp/first-scheduler.log)" -eq 1 ]
chmod 0750 /run/t4panel-runtime/8863203143
echo "unsafe tenant drain state did not stop the scheduler or its healthy peer"
cat > /var/lib/t4panel-lifecycle/8863203143.next <<'RUNNING'
{"schema":1,"botId":"8863203143","state":"running","updatedAt":2}
RUNNING
chmod 0644 /var/lib/t4panel-lifecycle/8863203143.next
mv /var/lib/t4panel-lifecycle/8863203143.next /var/lib/t4panel-lifecycle/8863203143.json
i=0
until [ -s /t4panel/8863203143/starts ]; do
  sleep 1; i=$((i+1)); [ "$i" -lt 70 ] || exit 1
done
grep -q "8863203143 $(id -u t4b8863203143) /etc/php/8.2/cli/php.ini /t4panel/8863203143" /t4panel/8863203143/execution
echo "both tenants ran under distinct Unix users and selected PHP versions"

if runuser -u t4b8863203143 -- test -r /t4panel/8973044179/execution; then
  echo 'tenant could read peer worktree' >&2; exit 1
fi
if runuser -u t4b8973044179 -- test -r /t4panel/8863203143/execution; then
  echo 'tenant could read peer worktree' >&2; exit 1
fi
echo "cross-tenant worktree reads were denied"

touch /run/t4panel-runtime/8863203143/draining
chmod 0600 /run/t4panel-runtime/8863203143/draining
kill -9 "$first"
wait "$first" 2>/dev/null || true
/agent scheduler &
second=$!
i=0
until grep -q '"activity":"draining"' /run/t4panel-scheduler/8863203143.json 2>/dev/null &&
      grep -q '"running":true' /run/t4panel-scheduler/8863203143.json 2>/dev/null &&
      grep -q '"activity":"running"' /run/t4panel-scheduler/8973044179.json 2>/dev/null; do
  sleep 1; i=$((i+1)); [ "$i" -lt 12 ] || exit 1
done
[ "$(wc -l < /t4panel/8863203143/starts)" -eq 1 ]
[ "$(wc -l < /t4panel/8973044179/starts)" -eq 1 ]
echo "restart recovered both runner locks; draining one tenant left its peer active"

i=0
until grep -q '"paused":true' /run/t4panel-scheduler/8863203143.json 2>/dev/null; do
  sleep 1; i=$((i+1)); [ "$i" -lt 115 ] || exit 1
done
[ "$(wc -l < /t4panel/8863203143/starts)" -eq 1 ]
rm /run/t4panel-runtime/8863203143/draining
i=0
until [ "$(wc -l < /t4panel/8863203143/starts)" -ge 2 ]; do
  sleep 1; i=$((i+1)); [ "$i" -lt 70 ] || exit 1
done
grep -q '"interrupted":1' /var/lib/t4panel-scheduler/8863203143.json
printf '%s\n' '{"schema":1,"botIds":[]}' > /etc/t4panel-scheduler/bots.next
chmod 0644 /etc/t4panel-scheduler/bots.next
mv /etc/t4panel-scheduler/bots.next /etc/t4panel-scheduler/bots.json
i=0
until python3 -c 'import json,sys; sys.exit(bool(json.load(open("/var/lib/t4panel-scheduler/fault-reservations.json"))["bots"]))'; do
  kill -0 "$second"
  sleep 1; i=$((i+1)); [ "$i" -lt 115 ] || exit 1
done
echo "removed bots retired only after their running cron locks were released"
kill "$second"
wait "$second" 2>/dev/null || true
rm /var/lib/t4panel-scheduler/fault-reservations.json
set +e
/agent scheduler >/tmp/missing-journal.log 2>&1
missing_status=$?
set -e
[ "$missing_status" -ne 0 ]
grep -q 'scheduler fault journal is missing' /tmp/missing-journal.log
echo "scheduler refused restart after its initialized checkpoint was removed"
rm -rf /var/lib/t4panel-scheduler
mkdir -m 0700 /var/lib/t4panel-scheduler
set +e
/agent scheduler >/tmp/missing-state.log 2>&1
missing_state_status=$?
python3 /provision-scheduler-state.py --fresh-offline-zone >/tmp/reinitialize.log 2>&1
reinitialize_status=$?
set -e
[ "$missing_state_status" -ne 0 ]
[ "$reinitialize_status" -ne 0 ]
grep -q 'scheduler initialization marker' /tmp/missing-state.log
grep -q 'scheduler initialization seal already exists' /tmp/reinitialize.log
echo "scheduler and provisioner refused a lost state directory with an existing seal"
echo "multi-tenant scheduler restart, per-bot drain, PHP selection and isolation passed"
CONTAINER
