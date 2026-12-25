#!/usr/bin/env bash
# Run from trusted base code. Only regular-file edits to the two resolver
# outputs can be auto-merged. Don't let rename detection hide a source path.
set -euo pipefail
base=${1:?base revision required}
head=${2:?refresh revision required}
git merge-base --is-ancestor "$base" "$head"
git diff --no-renames --raw --no-abbrev "$base" "$head" | awk '
  /^:100644 100644 [0-9a-f]+ [0-9a-f]+ M\tbuild-inputs\/(lock|config)\.json$/ { next }
  { print "Unexpected dependency refresh change: " $0 > "/dev/stderr"; exit 1 }
  END { if (!NR) exit 1 }
'
