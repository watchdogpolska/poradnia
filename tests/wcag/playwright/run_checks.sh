#!/usr/bin/env bash
# Runs the three checks at the same time. They only read pages, and the UI mode
# is a cookie of each browser, so they do not affect each other. Prints each log
# when all have finished, and fails if any of them failed.
set -u
cd "$(dirname "$0")" || exit 1

logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT

names=("equivalence" "axe" "baseline")
node equivalence_test.js >"$logs/equivalence" 2>&1 &
pids=($!)
node axe_run.js --mode=wcag >"$logs/axe" 2>&1 &
pids+=($!)
node baseline_diff.js >"$logs/baseline" 2>&1 &
pids+=($!)

failed=()
for i in "${!pids[@]}"; do
  wait "${pids[$i]}" || failed+=("${names[$i]}")
done

for name in "${names[@]}"; do
  echo "::group::$name"
  cat "$logs/$name"
  echo "::endgroup::"
done

if [ ${#failed[@]} -gt 0 ]; then
  echo "FAILED: ${failed[*]}"
  exit 1
fi
echo "All checks passed."
