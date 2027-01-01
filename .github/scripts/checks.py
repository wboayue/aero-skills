"""Shared by the check_*.py scripts: compare values with expected ones and remember failures."""
failures = []


def check(name, value, expected, tolerance=0.01):
    """Relative tolerance, or absolute when the expected value is zero."""
    good = abs(value - expected) <= tolerance * (abs(expected) or 1)
    if not good:
        failures.append(name)
    print(f"{'ok  ' if good else 'FAIL'} {name}: {value:.5g}, expected {expected:.5g}")
