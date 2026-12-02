#!/usr/bin/env python3
"""ChainTrace AI test runner.

    python3 run_tests.py            # run everything
    python3 run_tests.py -v         # verbose
    python3 run_tests.py api        # only tests/test_api.py

No pytest required - uses unittest from the standard library.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
TESTS_DIR = PROJECT_ROOT / "tests"
sys.path.insert(0, str(TESTS_DIR))

import context  # noqa: E402,F401  (test environment bootstrap)

SUITES = {
    "validation": "test_validation",
    "engines": "test_engines",
    "expansion": "test_expansion",
    "providers": "test_providers",
    "scoring": "test_scoring",
    "api": "test_api",
    "http": "test_http",
}


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    verbosity = 2 if any(a in ("-v", "--verbose") for a in sys.argv[1:]) else 1

    selected = [SUITES[a] for a in args if a in SUITES] or list(SUITES.values())
    unknown = [a for a in args if a not in SUITES]
    if unknown:
        print(f"Unknown suite(s): {', '.join(unknown)}")
        print(f"Available: {', '.join(SUITES)}")
        return 2

    context.fresh_database()

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for module in selected:
        suite.addTests(loader.loadTestsFromName(module))

    print("=" * 74, flush=True)
    print("  ChainTrace AI - test suite (SIH26182, Team CIPHER NOVA)", flush=True)
    print(f"  Suites: {', '.join(selected)}", flush=True)
    print("=" * 74, flush=True)

    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)

    print("-" * 74)
    print(f"  run={result.testsRun}  failures={len(result.failures)}  errors={len(result.errors)}"
          f"  skipped={len(result.skipped)}")
    print("  RESULT:", "PASS" if result.wasSuccessful() else "FAIL")
    print("-" * 74)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
