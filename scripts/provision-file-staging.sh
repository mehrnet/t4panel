#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $(id -u) -ne 0 || $# -gt 2 ]]; then
  echo 'Usage: provision-file-staging.sh [WORKTREE_PARENT] [AGENT_USER]' >&2
  exit 2
fi
parent=${1:-/t4panel}
agent=${2:-t4panel-agent}
[[ $parent =~ ^/[A-Za-z0-9._/-]+$ && $parent != / &&
   $(realpath -e -- "$parent") == "$parent" &&
   $agent =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || exit 2
agent_uid=$(id -u -- "$agent")
agent_gid=$(id -g -- "$agent")
command -v getfacl >/dev/null
command -v setfacl >/dev/null
cursor=$parent
while :; do
  [[ -d $cursor && ! -L $cursor && $(stat -c %u -- "$cursor") == 0 ]] || {
    echo 'Staging ancestors must be root-owned directories' >&2; exit 1;
  }
  (( (8#$(stat -c %a -- "$cursor") & 0022) == 0 )) || {
    echo 'Staging ancestors must not be writable by other users' >&2; exit 1;
  }
  [[ $cursor == / ]] && break
  cursor=$(dirname -- "$cursor")
done

stage=$parent/.t4panel-agent-staging
if [[ ! -e $stage && ! -L $stage ]]; then
  mkdir -m 0700 -- "$stage"
  chown "$agent_uid:$agent_gid" -- "$stage"
  setfacl -k -- "$stage"
  chmod 0700 -- "$stage"
fi
[[ -d $stage && ! -L $stage && $(stat -c %u -- "$stage") == "$agent_uid" &&
   $(stat -c %a -- "$stage") == 700 &&
   $(stat -c %d -- "$stage") == $(stat -c %d -- "$parent") ]] || {
  echo 'Refusing unsafe existing staging directory' >&2; exit 1;
}
if getfacl -cp -- "$stage" | grep -q '^default:'; then
  echo 'Refusing staging directory with inherited default ACLs' >&2
  exit 1
fi
printf '%s\n' "Private file staging is ready at $stage"
