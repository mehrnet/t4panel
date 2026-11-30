#!/usr/bin/env bash
set -euo pipefail
[[ $(id -u) -eq 0 ]]
stage=users
trap 'status=$?; printf "::error file=scripts/test-worktree-acl.sh,line=%d::stage=%s failed command: %s (exit %d)\n" "$LINENO" "$stage" "$BASH_COMMAND" "$status" >&2; exit "$status"' ERR
created=()
for user in t4panel-agent caddy t4panel-ci-a t4panel-ci-b; do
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
stage=caddy-read-only
seed="$parent/7654321098/nested/seed.txt"
if ! runuser -u caddy -- test -r "$seed"; then
  identity=$(runuser -u caddy -- sh -c \
    'printf "identity="; id; test -r "$1"; printf "readable=%s " "$?"' \
    sh "$seed" 2>&1 | tr '\n' ';' || true)
  traversal=$(namei -l "$seed" 2>&1 | tr '\n' ';' || true)
  acl_chain=$(for path in "$tmp" "$parent" "$parent/7654321098" \
    "$parent/7654321098/nested" "$seed"; do
    printf '%s ' "${path##*/}"
    getfacl -cp "$path" | tr '\n' ';'
  done)
  echo "::error::Caddy read denied. Identity: $identity. Traversal: $traversal. ACL chain: $acl_chain"
  exit 1
fi
if runuser -u caddy -- test -w "$parent/7654321098/nested/seed.txt"; then echo '::error::Caddy unexpectedly has write access'; exit 1; fi
if runuser -u t4panel-ci-a -- test -r "$parent/7654321099/peer.txt"; then echo '::error::peer bot read was allowed'; exit 1; fi
if runuser -u t4panel-ci-a -- test -w "$parent/7654321099/peer.txt"; then echo '::error::peer bot write was allowed'; exit 1; fi
if runuser -u t4panel-agent -- test -r "$parent/7654321100/secret.txt"; then echo '::error::unprovisioned tree access was allowed'; exit 1; fi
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
stage=hardlink-rejection
touch "$parent/7654321098/nested/hardlink.txt"
ln "$parent/7654321098/nested/hardlink.txt" "$parent/7654321098/nested/other-link.txt"
if scripts/provision-worktree-acl.sh 7654321098 t4panel-ci-a "$parent" 2>/dev/null; then exit 1; fi
echo 'per-bot workspace ACL handoff passed'
