#!/usr/bin/env bash
# Run the tests from anywhere:
#   bash tests/run_tests.sh              all tests
#   bash tests/run_tests.sh fast         without the GUI tests (no display needed)
#   bash tests/run_tests.sh -k Snap -v   only tests whose name contains "Snap", verbose
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "${1:-}" = "fast" ]; then
    shift
    exec python3 -m unittest discover -s tests -p "test_[!g]*.py" "$@"
fi
exec python3 -m unittest discover -s tests "$@"
