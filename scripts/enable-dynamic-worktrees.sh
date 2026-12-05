#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $(id -u) -ne 0 || $# -gt 1 ]]; then
  echo 'Usage: enable-dynamic-worktrees.sh [WORKTREE_PARENT]' >&2
  exit 2
fi
parent=${1:-/t4panel}
etc_root=${T4PANEL_SYSTEMD_ROOT:-/etc}
systemd_dir="$etc_root/systemd/system"
service_file="$systemd_dir/t4panel-agent.service"
dropin_dir="$systemd_dir/t4panel-agent.service.d"
dropin="$dropin_dir/dynamic-worktrees.conf"
[[ $parent =~ ^/[A-Za-z0-9._/-]+$ && $parent != / && $(realpath -e -- "$parent") == "$parent" ]] || {
  echo 'worktree parent must be an existing absolute path' >&2; exit 1;
}
[[ $(stat -c %u -- "$parent") == 0 ]] || { echo 'worktree parent must be root-owned' >&2; exit 1; }
(( (8#$(stat -c %a -- "$parent") & 0022) == 0 )) || {
  echo 'worktree parent must not be group- or world-writable' >&2; exit 1;
}
[[ -d $systemd_dir && ! -L $systemd_dir && $(realpath -e -- "$systemd_dir") == "$systemd_dir"
   && $(stat -c %u -- "$systemd_dir") == 0 ]] || { echo 'unsafe systemd directory' >&2; exit 1; }
(( (8#$(stat -c %a -- "$systemd_dir") & 0022) == 0 )) || { echo 'unsafe systemd directory' >&2; exit 1; }
[[ -f $service_file && ! -L $service_file && $(stat -c %u -- "$service_file") == 0
   && $(stat -c %h -- "$service_file") == 1 ]] || { echo 'unsafe agent service' >&2; exit 1; }
(( (8#$(stat -c %a -- "$service_file") & 0022) == 0 )) || { echo 'unsafe agent service' >&2; exit 1; }
for command_name in setfacl getfacl; do
  command -v "$command_name" >/dev/null || { echo "$command_name is required" >&2; exit 1; }
done
getent passwd t4panel-agent >/dev/null || { echo 't4panel-agent user is missing' >&2; exit 1; }
if getfacl -cp -- "$parent" | grep -v '^#' | grep -Ev \
  '^(user::rwx|user:t4panel-agent:r-x|group::--x|mask::r-x|other::--x)$' | grep -q .; then
  echo 'worktree parent has unexpected ACL entries' >&2
  exit 1
fi
if [[ -e $dropin_dir || -L $dropin_dir ]]; then
  [[ -d $dropin_dir && ! -L $dropin_dir && $(stat -c %u -- "$dropin_dir") == 0 ]] || {
    echo 'unsafe agent drop-in directory' >&2; exit 1;
  }
  (( (8#$(stat -c %a -- "$dropin_dir") & 0022) == 0 )) || { echo 'unsafe agent drop-in directory' >&2; exit 1; }
else
  install -d -o root -g root -m 0755 -- "$dropin_dir"
fi
content=$'[Service]\nEnvironment=T4PANEL_AGENT_WORKTREE_PARENT='"$parent"$'\nEnvironment=T4PANEL_AGENT_DYNAMIC_WORKTREES=1\nReadWritePaths='"$parent"$'\n'
publish=0
if [[ -e $dropin || -L $dropin ]]; then
  [[ -f $dropin && ! -L $dropin && $(stat -c %u -- "$dropin") == 0
     && $(stat -c %h -- "$dropin") == 1 ]] &&
    (( (8#$(stat -c %a -- "$dropin") & 0022) == 0 )) &&
    cmp -s <(printf '%s' "$content") "$dropin" || {
    echo 'refusing to replace an unexpected dynamic-worktrees drop-in' >&2; exit 1;
  }
else
  publish=1
fi
setfacl -m u:t4panel-agent:rx -- "$parent"
for acl_entry in 'user::rwx' 'user:t4panel-agent:r-x' 'group::--x' 'mask::r-x' 'other::--x'; do
  getfacl -cp -- "$parent" | grep -Fx "$acl_entry" >/dev/null || {
    echo "worktree parent ACL is missing $acl_entry" >&2; exit 1;
  }
done
if [[ $publish == 1 ]]; then
  temporary=$(mktemp "$dropin_dir/.dynamic-worktrees.XXXXXX")
  trap 'rm -f -- "$temporary"' EXIT
  printf '%s' "$content" >"$temporary"
  chmod 0644 "$temporary"
  chown root:root "$temporary"
  mv -- "$temporary" "$dropin"
  trap - EXIT
fi
if [[ ${T4PANEL_SKIP_DAEMON_RELOAD:-0} != 1 ]]; then
  systemctl daemon-reload
fi
printf '%s\n' "dynamic worktrees enabled for $parent; restart t4panel-agent to apply"
