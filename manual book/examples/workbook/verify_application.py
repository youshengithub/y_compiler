
from hashlib import file_digest
import json
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8")
root = Path(sys.argv[1]).resolve()
manifest = json.loads((root / "application.json").read_text(encoding="utf-8"))
for relative, expected in sorted(manifest["files"].items()):
    source = (root / relative).resolve()
    if not source.is_relative_to(root):
        raise SystemExit(f"path escapes the application: {relative}")
    with source.open("rb") as data:
        actual = file_digest(data, "sha256").hexdigest()
    if actual != expected:
        raise SystemExit(f"content changed: {relative}")
    print(f"verified {relative}")
print(f"program={manifest['program']}; target={manifest['target']}")
