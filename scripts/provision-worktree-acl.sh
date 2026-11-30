#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -lt 2 || $# -gt 3 || $(id -u) -ne 0 ]]; then
  echo "Usage: $0 BOT_ID RUNTIME_USER [WORKTREE_PARENT] (run as root)" >&2
  exit 2
fi
bot=$1
runtime=$2
parent=${3:-/t4panel}
router=t4panel-router
[[ $bot =~ ^[1-9][0-9]{0,19}$ && $runtime =~ ^[a-z_][a-z0-9_-]{0,31}$ &&
   $router =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || exit 2
[[ $runtime != t4panel-agent && $router != t4panel-agent && $router != "$runtime" ]] || exit 2
for command_name in setfacl getfacl getent realpath stat find; do
  command -v "$command_name" >/dev/null || exit 2
done
for user in t4panel-agent "$router" "$runtime"; do getent passwd "$user" >/dev/null; done
[[ $parent == /* && $(realpath -e -- "$parent") == "$parent" ]]
[[ $(stat -c %u -- "$parent") == 0 ]] || {
  echo "Worktree parent must be owned by root" >&2
  exit 1
}
parent_mode=$(stat -c %a -- "$parent")
(( (8#$parent_mode & 0022) == 0 )) || {
  echo "Worktree parent must not be group- or world-writable" >&2
  exit 1
}
tree="$parent/$bot"
[[ -d $tree && ! -L $tree && $(realpath -e -- "$tree") == "$tree" ]]
[[ $(stat -c %d -- "$parent") == $(stat -c %d -- "$tree") ]] || {
  echo "Worktree root must be on the parent filesystem" >&2
  exit 1
}
if find "$tree" -xdev -type f -links +1 -print -quit | grep -q .; then
  echo "Refusing a worktree containing hard-linked files" >&2
  exit 1
fi
backup=$(mktemp)
complete=0
backup_ready=0
rollback() {
  status=$?
  if [[ $complete -eq 0 && $backup_ready -eq 1 ]]; then
    setfacl --restore="$backup" || echo "ACL rollback failed" >&2
  fi
  rm -f -- "$backup"
  exit "$status"
}
trap rollback EXIT
find "$tree" -xdev \( -type d -o -type f \) -print0 |
  xargs -0 getfacl -p > "$backup"
backup_ready=1

while IFS= read -r -d '' path; do
  setfacl -b -k -- "$path"
  setfacl -m "u:t4panel-agent:rwx,u:$runtime:rwx,u:$router:r-x,g::---,o::---,d:u:t4panel-agent:rwx,d:u:$runtime:rwx,d:u:$router:r-x,d:g::---,d:o::---" -- "$path"
done < <(find "$tree" -xdev -type d -print0)
while IFS= read -r -d '' path; do
  setfacl -b -- "$path"
  setfacl -m "u:t4panel-agent:rw-,u:$runtime:rw-,u:$router:r--,g::---,o::---" -- "$path"
done < <(find "$tree" -xdev -type f -print0)
complete=1
