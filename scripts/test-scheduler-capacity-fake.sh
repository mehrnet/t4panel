#!/bin/sh
set -eu
cat > /usr/bin/php8.2 <<'PHP'
#!/bin/sh
set -eu
active="$BOTSAZ_INSTANCE_DIR/.capacity-active"
if ! mkdir "$active" 2>/dev/null; then
  echo overlap >> "$BOTSAZ_INSTANCE_DIR/overlap"
  exit 1
fi
trap 'rmdir "$active"' EXIT
if mkdir /tmp/t4capacity-first 2>/dev/null; then
  awk '$1 == "usage_usec" { print $2 }' /sys/fs/cgroup/cpu.stat > /tmp/t4capacity-first/cpu
fi
/usr/bin/date +%s%N >> "$BOTSAZ_INSTANCE_DIR/starts"
sleep 1
/usr/bin/date +%s%N >> "$BOTSAZ_INSTANCE_DIR/ends"
PHP
chmod 0755 /usr/bin/php8.2
