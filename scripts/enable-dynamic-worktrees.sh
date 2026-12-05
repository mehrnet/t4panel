#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $(id -u) -ne 0 || $# -gt 1 ]]; then
  echo 'Usage: enable-dynamic-worktrees.sh [WORKTREE_PARENT]' >&2
  exit 2
fi
parent=${1:-/t4panel}
etc_root=${T4PANEL_SYSTEMD_ROOT:-/etc}
service_file="$etc_root/systemd/system/t4panel-agent.service"
dropin_dir="$etc_root/systemd/system/t4panel-agent.service.d"
dropin="$dropin_dir/dynamic-worktrees.conf"
[[ $parent =~ ^/[A-Za-z0-9._/-]+$ && $parent != / && $(realpath -e -- "$parent") == "$parent" ]] || {
  echo 'worktree parent must be an existing absolute path' >&2; exit 1;
}
[[ $(stat -c %u -- "$parent") == 0 ]] || { echo 'worktree parent must be root-owned' >&2; exit 1; }
[[ $(stat -c %a -- "$parent") == 711 ]] || { echo 'worktree parent must be mode 0711' >&2; exit 1; }
(( (8#$(stat -c %a -- "$parent") & 0022) == 0 )) || {
  echo 'worktree parent must not be group- or world-writable' >&2; exit 1;
}
[[ -f $service_file && ! -L $service_file ]] || { echo 'agent service is missing' >&2; exit 1; }
command -v setfacl >/dev/null || { echo 'setfacl is required' >&2; exit 1; }
getent passwd t4panel-agent >/dev/null || { echo 't4panel-agent user is missing' >&2; exit 1; }
install -d -o root -g root -m 0755 -- "$dropin_dir"
content=$'[Service]\nEnvironment=T4PANEL_AGENT_WORKTREE_PARENT='"$parent"$'\nEnvironment=T4PANEL_AGENT_DYNAMIC_WORKTREES=1\nReadWritePaths='"$parent"$'\n'
if [[ -e $dropin || -L $dropin ]]; then
  [[ ! -L $dropin ]] && cmp -s <(printf '%s' "$content") "$dropin" || {
    echo 'refusing to replace an unexpected dynamic-worktrees drop-in' >&2; exit 1;
  }
else
  temporary=$(mktemp "$dropin_dir/.dynamic-worktrees.XXXXXX")
  trap 'rm -f -- "$temporary"' EXIT
  printf '%s' "$content" >"$temporary"
  chmod 0644 "$temporary"
  chown root:root "$temporary"
  mv -- "$temporary" "$dropin"
  trap - EXIT
fi
setfacl -m u:t4panel-agent:rx -- "$parent"
if [[ ${T4PANEL_SKIP_DAEMON_RELOAD:-0} != 1 ]]; then
  systemctl daemon-reload
fi
printf '%s\n' "dynamic worktrees enabled for $parent; restart t4panel-agent to apply"
