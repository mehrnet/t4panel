#!/usr/bin/env bash
set -euo pipefail
[[ $(id -u) -eq 0 ]]
root=$(mktemp -d /tmp/t4panel-dynamic-enable.XXXXXX)
created=0
cleanup() { if [[ $created == 1 ]]; then userdel t4panel-agent; fi; rm -rf -- "$root"; }
trap cleanup EXIT
parent="$root/t4panel"
systemd_root="$root/etc"
mkdir -p "$parent" "$systemd_root/systemd/system"
chmod 0711 "$parent"
install -m 0644 deploy/t4panel-agent.service "$systemd_root/systemd/system/t4panel-agent.service"
if ! getent passwd t4panel-agent >/dev/null; then
  useradd --system --no-create-home t4panel-agent
  created=1
fi
T4PANEL_SYSTEMD_ROOT="$systemd_root" T4PANEL_SKIP_DAEMON_RELOAD=1 \
  scripts/enable-dynamic-worktrees.sh "$parent"
dropin="$systemd_root/systemd/system/t4panel-agent.service.d/dynamic-worktrees.conf"
grep -Fx "Environment=T4PANEL_AGENT_WORKTREE_PARENT=$parent" "$dropin"
grep -Fx 'Environment=T4PANEL_AGENT_DYNAMIC_WORKTREES=1' "$dropin"
grep -Fx "ReadWritePaths=$parent" "$dropin"
getfacl -cp "$parent" | grep -Fx 'user:t4panel-agent:r-x'
before=$(sha256sum "$dropin")
T4PANEL_SYSTEMD_ROOT="$systemd_root" T4PANEL_SKIP_DAEMON_RELOAD=1 \
  scripts/enable-dynamic-worktrees.sh "$parent" >/dev/null
[[ $before == "$(sha256sum "$dropin")" ]]
echo 'dynamic worktree systemd activation is idempotent and scoped'
