
from pathlib import Path
import sys
from xml.etree import ElementTree

report = Path(sys.argv[1])
root = ElementTree.parse(report).getroot()
suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
cases = sum(int(suite.get("tests", 0)) for suite in suites)
failed = sum(int(suite.get("failures", 0)) for suite in suites)
print(f"tests={cases}; failures={failed}")
raise SystemExit(1 if failed else 0)
