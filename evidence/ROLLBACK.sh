#!/usr/bin/env bash
set -euo pipefail
# Restore only an explicitly named CLI file. No directories are removed.
base="$(cd -- "$(dirname -- "$0")" && pwd)"
target="${1:?Usage: ROLLBACK.sh /path/to/cli.py}"
test "$(basename -- "$target")" = "cli.py" || { echo 'TARGET_MUST_BE_CLI_PY'; exit 2; }
expected='f8a9aec7898114d1b2fcf64474de63369832d4f3cb4f77dc91ce1dc1c76d6cda'
actual="$(sha256sum "$base/cli.baseline.py" | cut -d ' ' -f 1)"
test "$actual" = "$expected" || { echo 'BASELINE_HASH_MISMATCH'; exit 3; }
cp -- "$base/cli.baseline.py" "$target"
cmp --silent "$base/cli.baseline.py" "$target"
printf 'ROLLBACK_RESTORED\n'
