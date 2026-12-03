#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if command -v llvm-cov >/dev/null 2>&1; then
  LLVM_COV="$(command -v llvm-cov)"
  LLVM_PROFDATA="$(command -v llvm-profdata)"
elif command -v xcrun >/dev/null 2>&1; then
  LLVM_COV="$(xcrun --find llvm-cov)"
  LLVM_PROFDATA="$(xcrun --find llvm-profdata)"
else
  printf 'Install LLVM coverage tools (llvm-cov and llvm-profdata).\n' >&2
  exit 2
fi

profile=".pio/build/native-coverage/coverage-$$.profraw"
cleanup() {
  rm -f "$profile"
}
trap cleanup EXIT

LLVM_PROFILE_FILE="$profile" pio test -e native-coverage
"$LLVM_PROFDATA" merge -sparse "$profile" \
  -o .pio/build/native-coverage/coverage.profdata

report="$("$LLVM_COV" report .pio/build/native-coverage/program \
  -instr-profile=.pio/build/native-coverage/coverage.profdata \
  --show-branch-summary \
  --ignore-filename-regex='test_acquisition_node|\.pio/')"
printf '%s\n' "$report"

line_coverage="$(printf '%s\n' "$report" | awk '$1 == "TOTAL" { print $10 }')"
if [[ "$line_coverage" != "100.00%" ]]; then
  printf 'Expected 100%% firmware-core line coverage; got %s.\n' "${line_coverage:-no report}" >&2
  exit 1
fi

branch_coverage="$(printf '%s\n' "$report" | awk '$1 == "TOTAL" { print $13 }')"
if ! awk -v coverage="$branch_coverage" 'BEGIN { sub(/%$/, "", coverage); exit !(coverage > 90) }'; then
  printf 'Expected more than 90%% firmware-core branch coverage; got %s.\n' \
    "${branch_coverage:-no report}" >&2
  exit 1
fi
