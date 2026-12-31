#!/usr/bin/env python3
"""Run an XFOIL viscous polar without graphics and report which angles did not converge.

    polar.py naca0012 --re 630000 --alpha -4 14 0.5
    polar.py section.dat --re 630000 --flap 0.77 -5 --json
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def sweep(start, stop, step):
    """Two branches moving away from the angle nearest zero, where XFOIL converges best."""
    count = round((stop - start) / step)
    angles = [round(start + i * step, 4) for i in range(count + 1)]
    first = min(range(len(angles)), key=lambda i: abs(angles[i]))
    return angles[first:], angles[:first][::-1]


def commands(airfoil, re_number, branches, ncrit, mach, xtr, flap, panels, iterations):
    lines = ["PLOP", "G F", ""]
    lines += [airfoil.upper()] if re.fullmatch(r"(?i)naca ?\d{4,5}", airfoil) else ["LOAD section.dat"]
    if flap:
        hinge, deflection = flap
        # XFOIL ignores a flap at exactly zero and would report a hinge moment of zero.
        deflection = deflection or 0.001
        lines += ["GDES", "FLAP", f"{hinge}", "999", "0.5", f"{deflection}", "EXEC", ""]
    lines += ["PPAR", f"N {panels}", "", "", "PANE", "OPER", f"VISC {re_number:.0f}",
              f"MACH {mach}", f"ITER {iterations}", "VPAR", f"N {ncrit}", f"XTR {xtr[0]} {xtr[1]}", ""]
    if flap:
        lines += ["HINC"]
    lines += ["PACC", "polar.txt", ""]
    for number, branch in enumerate(branches):
        # INIT is a toggle: sent before the first solution, it would disable initialization.
        lines += (["INIT"] if number else []) + [f"ALFA {angle}" for angle in branch]
    return "\n".join(lines + ["PACC", "", "QUIT", ""])


def read_polar(path):
    if not path.exists():
        return []
    lines = path.read_text().splitlines()
    ruler = next((i for i, line in enumerate(lines) if line.strip().startswith("---")), None)
    if ruler is None:
        return []
    names = lines[ruler - 1].split()
    rows = [dict(zip(names, map(float, line.split()))) for line in lines[ruler + 1:] if line.strip()]
    return sorted(rows, key=lambda row: row["alpha"])


def run(airfoil, re_number, alpha=(-4, 14, 0.5), ncrit=9, mach=0.0, xtr=(1, 1), flap=None,
        panels=200, iterations=100, timeout=60):
    """Return {'points': [...], 'missing': [angles]}. `airfoil` is 'naca0012' or a .dat path."""
    if not shutil.which("xfoil"):
        raise SystemExit("xfoil is not on PATH; run scripts/install_xfoil.sh from this skill")
    is_naca = re.fullmatch(r"(?i)naca ?\d{4,5}", airfoil)
    if not is_naca and not Path(airfoil).is_file():
        raise SystemExit(f"no such coordinate file: {airfoil}")
    branches = sweep(*alpha)
    # XFOIL truncates long paths and prompts before overwriting, so work in a fresh directory.
    with tempfile.TemporaryDirectory() as folder:
        if not is_naca:
            shutil.copy(airfoil, Path(folder) / "section.dat")
        script = commands(airfoil, re_number, branches, ncrit, mach, xtr, flap, panels, iterations)
        try:
            done = subprocess.run(["xfoil"], input=script, cwd=folder, capture_output=True,
                                  text=True, timeout=timeout)
            log = done.stdout + done.stderr
        except subprocess.TimeoutExpired:
            log = f"stopped after {timeout} s"
        points = read_polar(Path(folder) / "polar.txt")
    if not points:
        raise SystemExit("XFOIL produced no polar. End of its output:\n" + log[-1500:])
    found = {round(point["alpha"], 3) for point in points}
    missing = [a for a in sorted(branches[0] + branches[1]) if round(a, 3) not in found]
    return {"points": points, "missing": missing}


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("airfoil", help="NACA 4- or 5-digit name, or a coordinate file")
    parser.add_argument("--re", type=float, required=True, help="Reynolds number on chord")
    parser.add_argument("--alpha", type=float, nargs=3, default=(-4, 14, 0.5),
                        metavar=("START", "STOP", "STEP"))
    parser.add_argument("--ncrit", type=float, default=9, help="9 clean air, 5 or less rough or in prop wash")
    parser.add_argument("--mach", type=float, default=0.0)
    parser.add_argument("--xtr", type=float, nargs=2, default=(1, 1), metavar=("TOP", "BOTTOM"),
                        help="force transition at these chord fractions")
    parser.add_argument("--flap", type=float, nargs=2, metavar=("HINGE", "DEGREES"),
                        help="hinge at chord fraction, mid-thickness; positive is trailing edge down")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = run(args.airfoil, args.re, args.alpha, args.ncrit, args.mach, args.xtr, args.flap)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        names = list(result["points"][0])
        print("".join(f"{name:>10}" for name in names))
        for point in result["points"]:
            print("".join(f"{point[name]:10.5f}" for name in names))
        best = max(result["points"], key=lambda p: p["CL"])
        print(f"\nhighest converged CL {best['CL']:.3f} at {best['alpha']:g} deg")
    if result["missing"]:
        print("not converged: " + ", ".join(f"{a:g}" for a in result["missing"]), file=sys.stderr)


if __name__ == "__main__":
    main()
