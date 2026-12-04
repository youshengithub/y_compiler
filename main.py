#!/usr/bin/env python3
"""Run the compiler directly from a source checkout."""

from pathlib import Path

if __package__:
    from .src.cli import ROOT, check_output, compile_source, main as _main
else:
    from src.cli import ROOT, check_output, compile_source, main as _main


def main(argv=None):
    output = Path("output") if __package__ else ROOT / "output"
    return _main(argv, default_output=output)


if __name__ == "__main__":
    raise SystemExit(main())
