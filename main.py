#!/usr/bin/env python3
"""Run the compiler directly from a source checkout."""

from pathlib import Path

if __package__:
    from .src.command import main as _main
    if __name__ != "__main__":
        from .src.cli import check_output, compile_source
else:
    from src.command import main as _main
    if __name__ != "__main__":
        from src.cli import check_output, compile_source


ROOT = Path(__file__).resolve().parent


def main(argv=None):
    output = Path("output") if __package__ else ROOT / "output"
    return _main(argv, default_output=output)


if __name__ == "__main__":
    raise SystemExit(main())
