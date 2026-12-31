"""Check values in a script's JSON output (stdin): expect.py KEY=VALUE~TOLERANCE ...

KEY may be nested, as in points.0.CL.
"""
import json
import sys

data = json.load(sys.stdin)
failed = False
for check in sys.argv[1:]:
    key, _, target = check.partition("=")
    value = data
    for part in key.split("."):
        value = value[int(part)] if isinstance(value, list) else value[part]
    expected, _, tolerance = target.partition("~")
    good = abs(value - float(expected)) <= float(tolerance)
    failed |= not good
    print(f"{'ok  ' if good else 'FAIL'} {key} = {value:.5g}, expected {expected} +/- {tolerance}")
sys.exit(failed)
