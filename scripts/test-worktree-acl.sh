#!/usr/bin/env bash
set -euo pipefail
[[ $(id -u) -eq 0 ]]
stage=users
trap 'status=$?; printf "::error file=scripts/test-worktree-acl.sh,line=%d::stage=%s failed command: %s (exit %d)\n" "$LINENO" "$stage" "$BASH_COMMAND" "$status" >&2; exit "$status"' ERR
created=()
for user in t4panel-agent t4panel-router caddy t4panel-ci-a t4panel-ci-b; do
  if ! getent passwd "$user" >/dev/null; then
    useradd --system --no-create-home "$user"
    created+=("$user")
  fi
done
tmp=$(mktemp -d)
cleanup() {
  rm -rf "$tmp"
  for user in "${created[@]}"; do userdel "$user" 2>/dev/null || true; done
}
trap cleanup EXIT
as_user() {
  local account=$1 command=$2
  shift 2
  runuser -u "$account" -- sh -eu -c "$command" sh "$@"
}
parent="$tmp/worktrees"
mkdir -p "$parent/7654321098/nested" "$parent/7654321099" "$parent/7654321100"
chmod 0711 "$tmp" "$parent"
setfacl -m u:t4panel-agent:rx "$parent"
printf 'seed\n' > "$parent/7654321098/nested/seed.txt"
printf 'peer\n' > "$parent/7654321099/peer.txt"
printf 'unprovisioned\n' > "$parent/7654321100/secret.txt"
chmod 600 "$parent/7654321098/nested/seed.txt" "$parent/7654321099/peer.txt"
chmod 700 "$parent/7654321100"
scripts/provision-worktree-acl.sh 7654321098 t4panel-ci-a "$parent"
scripts/provision-worktree-acl.sh 7654321099 t4panel-ci-b "$parent"
stage=agent-created-file
runuser -u t4panel-agent -- env TREE="$parent/7654321098" sh -eu -c \
  'umask 077; printf agent > "$TREE/nested/agent.txt"; test -r "$TREE/nested/seed.txt"'
stage=runtime-created-file
runuser -u t4panel-ci-a -- env TREE="$parent/7654321098" sh -eu -c \
  'test -r "$TREE/nested/agent.txt" && test -w "$TREE/nested/agent.txt"; printf runtime > "$TREE/nested/seed.txt"; mkdir "$TREE/new"; printf child > "$TREE/new/child.txt"'
stage=agent-reads-runtime-changes
runuser -u t4panel-agent -- env TREE="$parent/7654321098" sh -eu -c \
  'grep -q runtime "$TREE/nested/seed.txt"; test -r "$TREE/new/child.txt" && test -w "$TREE/new/child.txt"'
stage=router-read-only
seed="$parent/7654321098/nested/seed.txt"
if ! as_user t4panel-router 'test -r "$1"' "$seed"; then
  identity=$(runuser -u t4panel-router -- sh -c \
    'printf "identity="; id; test -r "$1"; printf "readable=%s " "$?"' \
    sh "$seed" 2>&1 | tr '\n' ';' || true)
  traversal=$(namei -l "$seed" 2>&1 | tr '\n' ';' || true)
  acl_chain=$(for path in "$tmp" "$parent" "$parent/7654321098" \
    "$parent/7654321098/nested" "$seed"; do
    printf '%s ' "${path##*/}"
    getfacl -cp "$path" | tr '\n' ';'
  done)
  echo "::error::Router read denied. Identity: $identity. Traversal: $traversal. ACL chain: $acl_chain"
  exit 1
fi
if as_user t4panel-router 'test -w "$1"' "$seed"; then echo '::error::Router unexpectedly has write access'; exit 1; fi
if as_user caddy 'test -r "$1" || test -w "$1"' "$seed"; then echo '::error::Caddy unexpectedly has filesystem access'; exit 1; fi
if as_user t4panel-ci-a 'test -r "$1" || test -w "$1"' "$parent/7654321099/peer.txt"; then echo '::error::peer bot access was allowed'; exit 1; fi
if as_user t4panel-agent 'test -r "$1"' "$parent/7654321100/secret.txt"; then echo '::error::unprovisioned tree access was allowed'; exit 1; fi
stage=acl-rollback
getfacl -R -p "$parent/7654321098" > "$tmp/acl-before"
mkdir "$tmp/shim"
cat > "$tmp/shim/setfacl" <<'SHIM'
#!/usr/bin/env bash
if [[ " $* " == *" --restore="* ]]; then exec /usr/bin/setfacl "$@"; fi
count=$(cat "$T4PANEL_TEST_ACL_COUNT" 2>/dev/null || echo 0)
count=$((count + 1))
printf '%s\n' "$count" > "$T4PANEL_TEST_ACL_COUNT"
[[ $count -ne 3 ]] || exit 1
exec /usr/bin/setfacl "$@"
SHIM
chmod +x "$tmp/shim/setfacl"
if PATH="$tmp/shim:$PATH" T4PANEL_TEST_ACL_COUNT="$tmp/count" \
  scripts/provision-worktree-acl.sh 7654321098 t4panel-ci-a "$parent" 2>/dev/null; then exit 1; fi
getfacl -R -p "$parent/7654321098" > "$tmp/acl-after"
diff -u "$tmp/acl-before" "$tmp/acl-after"
stage=untrusted-parent-rejection
unsafe="$tmp/unsafe-parent"
mkdir -p "$unsafe/7654321110"
chmod 0777 "$unsafe"
if scripts/provision-worktree-acl.sh 7654321110 t4panel-ci-a "$unsafe" 2>/dev/null; then
  echo '::error::group/world-writable worktree parent was accepted'; exit 1
fi
chown t4panel-ci-a "$unsafe"
chmod 0755 "$unsafe"
if scripts/provision-worktree-acl.sh 7654321110 t4panel-ci-a "$unsafe" 2>/dev/null; then
  echo '::error::non-root worktree parent was accepted'; exit 1
fi
stage=hardlink-rejection
touch "$parent/7654321098/nested/hardlink.txt"
ln "$parent/7654321098/nested/hardlink.txt" "$parent/7654321098/nested/other-link.txt"
if scripts/provision-worktree-acl.sh 7654321098 t4panel-ci-a "$parent" 2>/dev/null; then exit 1; fi
echo 'per-bot workspace ACL handoff passed'
