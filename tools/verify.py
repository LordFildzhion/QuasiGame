"""Run the project-owned checks; vendor libraries are not collected as tests."""
import argparse
import ast
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-loopback", action="store_true", help="Fail if loopback checks are skipped")
    args = parser.parse_args()
    for folder in ("Game", "Bridge", "Integration", "Resonance/mulines", "tests", "tools"):
        for path in (ROOT / folder).rglob("*.py"):
            ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    suite = unittest.TestSuite()
    for folder in (ROOT / "Resonance/mulines/tests", ROOT / "tests"):
        suite.addTests(unittest.TestLoader().discover(str(folder)))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if args.require_loopback and result.skipped:
        print("Required checks were skipped:", result.skipped, file=sys.stderr)
        return 1
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
