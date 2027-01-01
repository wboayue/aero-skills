#!/usr/bin/env python3
"""Run an XFOIL viscous polar without graphics and report which angles did not converge.

    polar.py naca0012 --re 630000 --alpha -4 14 0.5
    polar.py section.dat --re 630000 --flap 0.77 -5 --json
"""
import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


MISSING = "xfoil not found on PATH or in ~/.local/bin; run scripts/install_xfoil.sh from this skill"


def executable():
    """XFOIL's path, also looking in the installer's folder in case it is not on PATH yet."""
    return shutil.which("xfoil") or shutil.which("xfoil", path=str(Path.home() / ".local/bin"))


def read_coordinates(path):
    """Points from the trailing edge around the nose and back, from a Selig or Lednicer file."""
    if not Path(path).is_file():
        raise SystemExit(f"no such coordinate file: {path}")
    points = []
    for line in Path(path).read_text(errors="replace").splitlines():
        try:
            x, y = map(float, line.split()[:2])
        except ValueError:
            continue
        points.append((x, y))
    # Lednicer files give the number of upper and lower points, then each surface from the nose back.
    if points and min(points[0]) >= 2 and sum(points[0]) == len(points) - 1:
        upper = int(points[0][0])
        top, bottom = points[1:upper + 1], points[upper + 1:]
        points = top[::-1] + (bottom[1:] if bottom[0] == top[0] else bottom)
    if len(points) < 20:
        raise SystemExit(f"{path}: expected at least 20 coordinate rows")
    low, high = min(x for x, _ in points), max(x for x, _ in points)
    if abs(low) > 0.02 or abs(high - 1) > 0.02:
        raise SystemExit(f"{path}: x runs from {low:g} to {high:g}; scale the section to a chord of 1")
    if min(points[0][0], points[-1][0]) < 0.9:
        raise SystemExit(f"{path}: points must run from the trailing edge around the nose and back")
    return points


def sweep(start, stop, step):
    """Two branches moving away from the angle nearest zero, where XFOIL converges best."""
    if not (step > 0 and stop >= start):
        raise SystemExit("--alpha needs START <= STOP and a STEP above 0")
    count = math.floor((stop - start) / step + 1e-6)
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
    """Return {'points', 'missing' angles, 'timed_out', 'cl_max'}. `airfoil` is 'naca0012' or a .dat path."""
    program = executable()
    if not program:
        raise SystemExit(MISSING)
    is_naca = re.fullmatch(r"(?i)naca ?\d{4,5}", airfoil)
    coordinates = None if is_naca else read_coordinates(airfoil)
    branches = sweep(*alpha)
    # XFOIL truncates long paths and prompts before overwriting, so work in a fresh directory.
    with tempfile.TemporaryDirectory() as folder:
        if not is_naca:
            # Without a name line, XFOIL prompts for one and swallows the next command.
            (Path(folder) / "section.dat").write_text(
                "section\n" + "".join(f"{x:.7f} {y:.7f}\n" for x, y in coordinates))
        script = commands(airfoil, re_number, branches, ncrit, mach, xtr, flap, panels, iterations)
        timed_out = False
        try:
            done = subprocess.run([program], input=script, cwd=folder, capture_output=True,
                                  text=True, timeout=timeout)
            log = done.stdout + done.stderr
        except subprocess.TimeoutExpired:
            log, timed_out = f"stopped after {timeout} s", True
        points = read_polar(Path(folder) / "polar.txt")
    if not points:
        raise SystemExit("XFOIL produced no polar. End of its output:\n" + log[-1500:])
    if flap and not timed_out and "Flap hinge: x,y" not in log:
        raise SystemExit("XFOIL did not apply the flap. End of its output:\n" + log[-1500:])
    found = {round(point["alpha"], 3) for point in points}
    missing = [a for a in sorted(branches[0] + branches[1]) if round(a, 3) not in found]
    return {"points": points, "missing": missing, "timed_out": timed_out,
            "cl_max": peak(points, missing, timed_out)}


def peak(points, missing, cut_short=False):
    """First lift maximum above zero degrees that nothing in the next 3 degrees exceeds.

    Small dips at low Reynolds number are not stall. `reached` is False if CL was not seen to fall after it.
    """
    points = [p for p in points if p["alpha"] >= 0] or points
    for i, here in enumerate(points[:-1]):
        later = [p for p in points[i + 1:] if p["alpha"] <= here["alpha"] + 3] or [points[i + 1]]
        if max(p["CL"] for p in later) < here["CL"]:
            lower = next((p for p in later if p["CL"] < here["CL"] - 0.005), None)
            gap = lower and any(here["alpha"] < angle < lower["alpha"] for angle in missing)
            return {"CL": here["CL"], "alpha": here["alpha"], "reached": bool(lower) and not gap and not cut_short}
    return {"CL": points[-1]["CL"], "alpha": points[-1]["alpha"], "reached": False}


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
        best = result["cl_max"]
        print(f"\nmaximum CL {'' if best['reached'] else 'at least '}{best['CL']:.3f} at {best['alpha']:g} deg")
    if result["timed_out"]:
        print("stopped by the time limit, so later angles were never tried", file=sys.stderr)
    if result["missing"]:
        print(("no result: " if result["timed_out"] else "not converged: ") + ", ".join(f"{a:g}" for a in result["missing"]), file=sys.stderr)


if __name__ == "__main__":
    main()
