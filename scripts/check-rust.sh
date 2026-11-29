#!/usr/bin/env sh
set -eu

cd "$(dirname "$0")/.."
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
find crates -path '*/src/*.rs' -type f -exec awk '
  FNR == 251 { print FILENAME " exceeds 250 lines"; failed = 1 }
  END { print "Rust source files:", ARGC - 1, "lines:", NR; exit failed }
' {} +
