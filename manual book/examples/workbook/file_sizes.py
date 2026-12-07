
from pathlib import Path
import sys

for argument in sys.argv[1:]:
    file = Path(argument)
    if not file.is_file():
        raise SystemExit(f"not a file: {argument}")
    print(f"{file.name}: {file.stat().st_size} bytes")
