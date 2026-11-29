#!/bin/sh
# Rehearse systemd KillMode=process without touching host system services.
set -eu
name="t4panel-scheduler-rehearsal-$$"
dir=$(mktemp -d)
cleanup() {
    systemctl --user stop "$name.service" >/dev/null 2>&1 || true
    if [ -f "$dir/pids" ]; then
        while IFS= read -r pid; do kill "$pid" 2>/dev/null || true; done < "$dir/pids"
    fi
    systemctl --user reset-failed "$name.service" >/dev/null 2>&1 || true
    rm -rf "$dir"
}
trap cleanup EXIT HUP INT TERM
systemd-run --user --unit="$name" --property=KillMode=process --property=Type=exec \
    /bin/sh -c 'sleep 120 & echo "$!" >> "$1"; wait' sh "$dir/pids" >/dev/null
count=0
while [ ! -s "$dir/pids" ]; do
    count=$((count + 1)); [ "$count" -le 50 ] || exit 1
    sleep .1
done
child=$(head -n 1 "$dir/pids")
systemctl --user restart "$name.service"
kill -0 "$child"
count=0
while [ "$(wc -l < "$dir/pids")" -lt 2 ]; do
    count=$((count + 1)); [ "$count" -le 50 ] || exit 1
    sleep .1
done
printf 'systemd restart preserved the existing cron child\n'
