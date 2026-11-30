#!/usr/bin/env bash
set -euo pipefail
[[ $(id -u) -eq 0 && $# -eq 1 ]]
stage=users
trap 'status=$?; printf "::error title=Agent ACL fixture::stage=%s failed with status=%s at %s\n" "$stage" "$status" "$BASH_COMMAND" >&2; exit "$status"' ERR
created=()
fixture_dir=
cleanup() {
  for user in "${created[@]}"; do userdel "$user" 2>/dev/null || true; done
  if [[ -n "$fixture_dir" ]]; then rm -rf -- "$fixture_dir"; fi
}
trap cleanup EXIT
for user in t4panel-agent t4panel-router t4panel-ci-a t4panel-ci-b t4panel-ci-c; do
  if ! getent passwd "$user" >/dev/null; then
    useradd --system --no-create-home "$user"
    created+=("$user")
  fi
done
script_dir=$(cd -- "$(dirname -- "$0")" && pwd)
stage=publish-agent-fixture
fixture_dir=$(mktemp -d /tmp/t4panel-agent-ci.XXXXXX)
chmod 0755 "$fixture_dir"
install -m 0755 -- "$1" "$fixture_dir/t4panel-agent"
stage=restricted-agent-http
T4PANEL_TEST_AGENT_USER=t4panel-agent \
T4PANEL_TEST_RUNTIME_USERS=t4panel-ci-a,t4panel-ci-b,t4panel-ci-c \
  python3 "$script_dir/test-agent-worktrees.py" "$fixture_dir/t4panel-agent"
