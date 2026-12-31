#!/usr/bin/env bash
# Runs the three checks at the same time. They only read pages, and the UI mode
# is a cookie of each browser, so they do not affect each other. Prints each log
# when all have finished, and fails if any of them failed. A check that hangs is
# stopped after CHECK_TIMEOUT, so the logs are printed also then.
set -u
cd "$(dirname "$0")" || exit 1

# In CI all three finish in about 2 minutes.
limit=${CHECK_TIMEOUT:-10m}

# macOS has no timeout command, there the checks run without a limit.
run() {
  if command -v timeout >/dev/null; then
    timeout --kill-after=10s "$limit" "$@"
  else
    "$@"
  fi
}

logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT

names=("equivalence" "axe" "baseline")
run node equivalence_test.js >"$logs/equivalence" 2>&1 &
pids=($!)
run node axe_run.js --mode=wcag >"$logs/axe" 2>&1 &
pids+=($!)
run node baseline_diff.js >"$logs/baseline" 2>&1 &
pids+=($!)

failed=()
for i in "${!pids[@]}"; do
  wait "${pids[$i]}"
  code=$?
  # timeout ends with 124, or 137 when the check had to be killed.
  case $code in
    0) ;;
    124 | 137) failed+=("${names[$i]} (stopped after $limit)") ;;
    *) failed+=("${names[$i]}") ;;
  esac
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
