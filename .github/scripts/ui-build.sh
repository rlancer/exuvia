#!/usr/bin/env bash
# Builds exuvia/static (app, views runtime, chart renderer) in parallel with
# the theme check, TypeScript typecheck and (unless --build-only) Vitest unit
# tests. Vite's app build empties exuvia/static, so the runtime and chart
# builds write into sibling temp dirs and move in once all builds finish.
set -euo pipefail

run_tests=1
if [ "${1:-}" = "--build-only" ]; then
  run_tests=0
fi

root=$(pwd)
static="$root/exuvia/static"
tmp=$(mktemp -d "${RUNNER_TEMP:-/tmp}/exuvia-ui.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

cd ui
bun install --frozen-lockfile

pids=()
names=()

launch() {
  local name=$1
  shift
  "$@" >"$tmp/$name.log" 2>&1 &
  pids+=("$!")
  names+=("$name")
}

launch theme   bun run astryx theme build src/theme/exuviaTheme.ts --check
launch tsc     bun run tsc --noEmit
if [ "$run_tests" = "1" ]; then
  launch vitest bun run test
fi
launch app     bun run vite build --outDir "$static" --emptyOutDir
launch runtime bun run vite build -c vite.runtime.config.ts --outDir "$tmp/view-runtime" --emptyOutDir
launch chart   bun run vite build -c vite.chart.config.ts --outDir "$tmp/chart" --emptyOutDir

failed=0
for i in "${!pids[@]}"; do
  status=0
  wait "${pids[$i]}" || status=$?
  echo "::group::ui: ${names[$i]} (exit $status)"
  cat "$tmp/${names[$i]}.log"
  echo "::endgroup::"
  if [ "$status" -ne 0 ]; then
    echo "::error::ui step '${names[$i]}' failed with exit status $status"
    failed=1
  fi
done

if [ "$failed" -ne 0 ]; then
  exit 1
fi

rm -rf "$static/view-runtime" "$static/chart"
mv "$tmp/view-runtime" "$static/view-runtime"
mv "$tmp/chart" "$static/chart"
