"""Run the installed Y compiler with python -m ycompiler."""

from .src.command import main


if __name__ == "__main__":
    raise SystemExit(main())
