#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["aerosandbox==4.6.2"]
# ///
"""Rank airfoils by drag at one lift coefficient with NeuralFoil, then check the best few with XFOIL.

    screen.py naca0012 naca2412 clarky mine.dat --re 150000 250000 --cl 0.4
    screen.py --all --re 150000 250000 --cl 0.4 --thickness 0.10 0.14 --min-cm -0.03 --confirm 3

Names are NACA or UIUC database names, or coordinate files with a chord of 1. --all takes the whole database.
Each section is run clean and with transition forced near the nose, and ranked by the average drag of both.
"""
import argparse
import json
import multiprocessing
import os
import tempfile
import warnings
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial
from pathlib import Path

# One math thread per worker. By default on Linux each worker starts one per core, and the scan all but stops. This must
# be set before numpy loads.
for library in ("OPENBLAS", "OMP", "MKL"):
    os.environ.setdefault(f"{library}_NUM_THREADS", "1")

import aerosandbox as asb  # noqa: E402
import numpy as np  # noqa: E402

import polar  # noqa: E402

ALPHAS = np.arange(-10, 20.01, 0.5)
SURFACES = {"clean": 1.0, "rough": 0.05}  # where transition is forced, as a chord fraction
CONFIDENT = 0.8  # below this NeuralFoil is unsure of its own answer
BAD_FIT = 0.005  # thickness error, in chords, of the smooth shape NeuralFoil sees
ROUNDING = 0.0005  # thickness allowance, in chords: NACA 0014 measures 14.003%


def load(name):
    """A section with its chord line level, so that NeuralFoil and XFOIL measure angles the same way."""
    if name.lower().endswith(".dat"):
        return asb.Airfoil(name=Path(name).stem, coordinates=np.array(polar.read_coordinates(name))).normalize()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # An unknown name is reported below.
        section = asb.Airfoil(name)
    if section.coordinates is None:
        raise SystemExit(f"unknown airfoil: {name}. Use a NACA 4-digit or UIUC database name, or a .dat file")
    return section.normalize()


def at_lift(points, cl, step=0.5):
    """Values where CL first rises through `cl` on the way to stall, or None. Never bridges a missing angle."""
    for a, b in zip(points, points[1:]):
        if a["CL"] <= cl < b["CL"] and b["alpha"] - a["alpha"] < 1.5 * step:
            f = (cl - a["CL"]) / (b["CL"] - a["CL"])
            return {key: a[key] + f * (b[key] - a[key]) for key in a}
    return None


def neural_polar(shape, re_number, xtr, ncrit):
    result = shape.get_aero_from_neuralfoil(alpha_deg=ALPHAS, Re=re_number, n_crit=ncrit, xtr_upper=xtr, xtr_lower=xtr,
                                            model_size="xlarge", include_360_deg_effects=False)
    columns = {"alpha": ALPHAS, "CL": result["CL"], "CD": result["CD"], "CM": result["CM"],
               "confidence": result["analysis_confidence"]}
    return [{key: float(values[i]) for key, values in columns.items()} for i in range(len(ALPHAS))]


def evaluate(name, conditions):
    """One section's results, or {"name", "rejected": reason}."""
    section = load(name)
    found = {"name": name, "thickness": float(section.max_thickness())}
    low, high = conditions["thickness"] or (0, 1)
    if not low - ROUNDING <= found["thickness"] <= high + ROUNDING:
        return found | {"rejected": "thickness"}
    try:
        shape = section.to_kulfan_airfoil()
        misfit = abs(float(shape.max_thickness()) - found["thickness"])
    except Exception:  # Odd database entries, such as sections with slots, fail in many ways.
        return found | {"rejected": "shape NeuralFoil cannot represent"}
    if not misfit <= BAD_FIT:
        return found | {"rejected": "shape NeuralFoil cannot represent"}
    cruise = {surface: [at_lift(neural_polar(shape, re_number, xtr, conditions["ncrit"]), conditions["cl"])
                        for re_number in conditions["re"]] for surface, xtr in SURFACES.items()}
    points = [point for row in cruise.values() for point in row]
    if None in points:
        return found | {"rejected": "never reaches the lift coefficient"}
    peaks = []
    for xtr in SURFACES.values():
        stall = neural_polar(shape, conditions["stall_re"], xtr, conditions["ncrit"])
        peak = polar.peak(stall, [])
        confidence = next(point["confidence"] for point in stall if point["alpha"] == peak["alpha"])
        peaks.append(peak | {"sure": peak["reached"] and confidence >= CONFIDENT})
    lowest = min(peaks, key=lambda peak: peak["CL"])
    found |= {f"cd_{surface}": [point["CD"] for point in row] for surface, row in cruise.items()}
    found |= {f"alpha_{surface}": [point["alpha"] for point in row] for surface, row in cruise.items()}
    found |= {"cd": sum(point["CD"] for point in points) / len(points), "cm": min(point["CM"] for point in points),
              "cl_max": lowest["CL"], "cl_max_sure": lowest["sure"],
              "confidence": min(point["confidence"] for point in points)}
    if conditions["min_cm"] is not None and found["cm"] < conditions["min_cm"]:
        return found | {"rejected": "pitching moment"}
    if conditions["min_clmax"] is not None and found["cl_max"] < conditions["min_clmax"]:
        return found | {"rejected": "maximum lift"}
    if found["confidence"] < CONFIDENT:
        return found | {"rejected": "low NeuralFoil confidence"}
    return found


def confirm(rows, conditions):
    """Add XFOIL's drag for the same cases to each row."""
    with tempfile.TemporaryDirectory() as folder:
        def one(job):
            row, surface, i = job
            path, angle = Path(folder) / f"{rows.index(row)}.dat", row[f"alpha_{surface}"][i]
            # Only the angles near cruise, since XFOIL can hang far from it. Thin sections may need fewer panels.
            for reach, step, panels in ((1.5, 0.5, 200), (1.5, 0.5, 160), (3, 0.25, 160)):
                start = round(2 * (angle - reach)) / 2
                try:
                    result = polar.run(str(path), conditions["re"][i], (start, start + 2 * reach, step),
                                       conditions["ncrit"], xtr=(SURFACES[surface],) * 2, panels=panels, timeout=5)
                except SystemExit:  # No angle converged.
                    continue
                point = at_lift(result["points"], conditions["cl"], step)
                if point:
                    return point["CD"]
            return None

        for i, row in enumerate(rows):
            points = load(row["name"]).coordinates
            (Path(folder) / f"{i}.dat").write_text("".join(f"{x:.7f} {y:.7f}\n" for x, y in points))
        jobs = [(row, surface, i) for row in rows for surface in SURFACES for i in range(len(conditions["re"]))]
        with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
            drags = list(pool.map(one, jobs))
    for row in rows:
        mine = [drag for job, drag in zip(jobs, drags) if job[0] is row]
        row["xfoil_cd"] = None if None in mine else sum(mine) / len(mine)


def screen(names, conditions, workers=1):
    job = partial(evaluate, conditions=conditions)
    if workers > 1:
        # Linux may fork by default, which is unsafe once a numerical library has started threads.
        with ProcessPoolExecutor(workers, multiprocessing.get_context("spawn")) as pool:
            results = list(pool.map(job, names, chunksize=16))
    else:
        results = [job(name) for name in names]
    rejected = {}
    for row in results:
        if "rejected" in row:
            rejected.setdefault(row["rejected"], []).append(row["name"])
    return sorted((row for row in results if "rejected" not in row), key=lambda row: row["cd"]), rejected


def report(result):
    c = result["conditions"]
    print(f"CL {c['cl']:g} at Re {', '.join(f'{r:,.0f}' for r in c['re'])}; maximum CL at Re {c['stall_re']:,.0f}\n")
    checked = any("xfoil_cd" in row for row in result["ranked"])
    print(f"{'':>4}{'airfoil':<20}{'CD avg':>9}{'clean':>9}{'rough':>9}{'CM':>8}{'CL max':>8}{'thick':>8}"
          + (f"{'XFOIL CD':>10}" if checked else ""))
    for i, row in enumerate(result["ranked"], 1):
        clean, rough = (sum(row[key]) / len(row[key]) for key in ("cd_clean", "cd_rough"))
        line = (f"{i:>3} {row['name']:<20}{row['cd']:9.5f}{clean:9.5f}{rough:9.5f}{row['cm']:8.3f}"
                f"{row['cl_max']:7.2f}{' ' if row['cl_max_sure'] else '?'}{row['thickness']:8.1%}")
        if "xfoil_cd" in row:
            line += f"{row['xfoil_cd']:10.5f}" if row["xfoil_cd"] else f"{'failed':>10}"
        print(line)
    if not all(row["cl_max_sure"] for row in result["ranked"]):
        print("? NeuralFoil is unsure of this maximum CL, or saw no stall. Check it with polar.py")
    print(f"\n{result['passed']} of {result['tried']} sections passed")
    for reason, names in result["rejected"].items():
        print(f"  rejected, {reason}: " + (", ".join(names) if len(names) <= 5 else str(len(names))))
    for warning in result["warnings"]:
        print("WARNING: " + warning)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("airfoils", nargs="*", help="names or .dat files")
    parser.add_argument("--all", action="store_true", help="every section in AeroSandbox's copy of the UIUC database")
    parser.add_argument("--re", type=float, nargs="+", required=True, help="Reynolds numbers, such as root and tip")
    parser.add_argument("--cl", type=float, required=True, help="section lift coefficient in cruise")
    parser.add_argument("--stall-re", type=float, help="for maximum lift; the lowest --re by default")
    parser.add_argument("--ncrit", type=float, default=9)
    parser.add_argument("--thickness", type=float, nargs=2, metavar=("LOW", "HIGH"), help="chord fractions")
    parser.add_argument("--min-cm", type=float, help="most nose-down moment allowed, such as -0.03")
    parser.add_argument("--min-clmax", type=float)
    parser.add_argument("--top", type=int, default=15, help="rows to show")
    parser.add_argument("--confirm", type=int, default=0, metavar="N", help="check the best N with XFOIL")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if bool(args.airfoils) == args.all:
        parser.error("give airfoils, or --all")
    if min(args.re) <= 0:
        parser.error("--re must be above 0")
    if args.stall_re is not None and args.stall_re <= 0:
        parser.error("--stall-re must be above 0")
    if args.confirm < 0 or args.top < 1:
        parser.error("--confirm must be 0 or more, and --top 1 or more")
    if args.thickness and not 0 <= args.thickness[0] < args.thickness[1] <= 1:
        parser.error("--thickness takes chord fractions: 0.10 0.14 for 10-14%")
    names = args.airfoils
    if args.all:
        folder = Path(asb.__file__).parent / "geometry/airfoil/airfoil_database"
        names = sorted(path.stem for path in folder.glob("*.dat"))
        if not names:
            raise SystemExit(f"no airfoil database in {folder}")
    if args.confirm and not polar.executable():
        raise SystemExit(polar.MISSING)
    conditions = {"re": args.re, "cl": args.cl, "stall_re": args.stall_re or min(args.re), "ncrit": args.ncrit,
                  "thickness": args.thickness, "min_cm": args.min_cm, "min_clmax": args.min_clmax}
    ranked, rejected = screen(names, conditions, min(4, os.cpu_count() or 1) if len(names) > 100 else 1)
    notes = []
    shown = ranked[:max(args.top, args.confirm)]
    if args.confirm and shown:
        best = shown[:args.confirm]
        confirm(best, conditions)
        for row in best:
            if row["xfoil_cd"] is None:
                notes.append(f"{row['name']}: XFOIL gave no result at this lift; look at it with polar.py")
            elif abs(row["xfoil_cd"] / row["cd"] - 1) > 0.1:
                error = row["xfoil_cd"] / row["cd"] - 1
                notes.append(f"{row['name']}: XFOIL's drag is {error:+.0%} from NeuralFoil's")
    elif shown:
        notes.append("not checked with XFOIL: use --confirm 3 before choosing")
    result = {"conditions": conditions, "tried": len(names), "passed": len(ranked), "ranked": shown,
              "rejected": rejected, "warnings": notes}
    print(json.dumps(result, indent=2)) if args.json else report(result)


if __name__ == "__main__":
    main()
