#!/usr/bin/env bash
# Runs only on a disposable GitHub runner.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(id -u) == 0 ]]
scripts=$(cd "$(dirname "$0")" && pwd)
root=$(mktemp -d)
accounts=()
cleanup() {
  rm -rf -- "$root"
  for account in "${accounts[@]}"; do userdel "$account"; done
}
trap cleanup EXIT
for account in t4panel-router t4panel-agent t4b7654321098 t4b7654321099; do
  if ! getent passwd "$account" >/dev/null; then
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$account"
    accounts+=("$account")
  fi
done
chmod 0755 "$root"
parent="$root/worktrees"
mkdir -m 0755 "$parent"
create() { python3 "$scripts/provision-tenant-worktree.py" "$1" --parent "$parent"; }
bot=7654321098
tree="$parent/$bot"
create "$bot" > "$root/first" &
first=$!
create "$bot" > "$root/second"
wait "$first"
python3 - "$root" <<'PY'
import json, sys
from pathlib import Path
assert sorted(json.loads((Path(sys.argv[1]) / name).read_bytes())['created'] for name in ('first','second')) == [False, True]
PY
create 7654321099 >/dev/null
runuser -u "t4b$bot" -- git -C "$tree" rev-parse --is-inside-work-tree | grep -qx true
runuser -u "t4b$bot" -- sh -ec 'echo data > "$1/site.php"; git -C "$1" add site.php; git -C "$1" -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm initial' sh "$tree"
runuser -u t4panel-agent -- sh -ec 'echo edit >> "$1"' sh "$tree/site.php"
runuser -u t4panel-router -- grep -qx edit "$tree/site.php"
if runuser -u t4panel-router -- test -w "$tree/site.php"; then exit 1; fi
if runuser -u t4b7654321099 -- test -r "$tree/site.php"; then exit 1; fi
create "$bot" >/dev/null
grep -qx edit "$tree/site.php"
mv "$tree" "$root/held"
if create "$bot"; then exit 1; fi
mkdir "$tree"
if create "$bot"; then exit 1; fi
test -z "$(ls -A "$tree")"

# Exercise the packaged operator entry point with the real default paths.
# Use a fresh synthetic identity; this job runs on a disposable runner.
fresh=7654321101
[[ ! -e /t4panel/$fresh ]] && ! getent passwd "t4b$fresh" >/dev/null || exit 1
mkdir -p /t4panel
accounts+=("t4b$fresh")
for attempt in new retry; do
  python3 "$scripts/provision-fpm-runtime.py" "$fresh" --create-worktree > "$root/$attempt"
done
python3 - "$root" <<'PYVERIFY'
import json, sys
from pathlib import Path
first, retry = (json.loads((Path(sys.argv[1]) / name).read_bytes()) for name in ('new','retry'))
assert first['created']['user'] and first['worktree']['created']
assert not any(retry['created'].values()) and not retry['worktree']['created']
assert first['worktree']['path'] == retry['worktree']['path'] == '/t4panel/7654321101'
PYVERIFY
runuser -u "t4b$fresh" -- git -C "/t4panel/$fresh" rev-parse --is-inside-work-tree | grep -qx true
rm -rf -- "/t4panel/$fresh" "/t4panel/.provision/$fresh" "/run/t4panel-$fresh" "/run/t4panel-runtime/$fresh"
rm -f -- "/run/lock/t4panel-$fresh-php.lock"
echo 'Verified two isolated Git worktrees, concurrent provisioning, preserved edits and refusal to replace existing data'
