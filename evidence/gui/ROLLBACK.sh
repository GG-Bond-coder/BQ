#!/usr/bin/env bash
set -euo pipefail
base="$(cd -- "$(dirname -- "$0")" && pwd)"
target="${1:?Pass a gui.py copy path}"
test "$(basename -- "$target")" = gui.py
expected=fecc87eeafc309edd7a95805a47b40cd7894b9cb18c1ebd277a7c117415d35f7
actual="$(sha256sum "$base/gui.baseline.py" | cut -d " " -f 1)"
test "$actual" = "$expected"
cp -- "$base/gui.baseline.py" "$target"
cmp --silent "$base/gui.baseline.py" "$target"
printf "GUI_ROLLBACK_RESTORED\n"
