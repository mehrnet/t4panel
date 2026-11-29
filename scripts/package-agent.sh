#!/usr/bin/env sh
set -eu

mkdir -p "${1:?specify an output directory}"
output=$(cd "$1" && pwd)
cd "$(dirname "$0")/.."

version=$(cargo metadata --no-deps --locked --format-version 1 | node --input-type=module -e '
  import { readFileSync } from "node:fs";
  const { packages } = JSON.parse(readFileSync(0, "utf8"));
  process.stdout.write(packages.find(({ name }) => name === "t4panel-agent").version);
')
archive="t4panel-agent-source-$version.tar.gz"

tar -czf "$output/$archive" \
  Cargo.toml Cargo.lock clippy.toml crates/t4panel-agent \
  contracts/fixtures/agent-messages.json contracts/fixtures/read-grant.json
(cd "$output" && sha256sum "$archive" > "$archive.sha256")

platform=${T4PANEL_AGENT_TARGET:-$(rustc -vV | sed -n 's/^host: //p')}
cargo build --release --locked --package t4panel-agent --target "$platform" --target-dir "$output/build"
binary="t4panel-agent-$version-$platform.tar.gz"
tar -czf "$output/$binary" -C "$output/build/$platform/release" t4panel-agent
(cd "$output" && sha256sum "$binary" > "$binary.sha256")
