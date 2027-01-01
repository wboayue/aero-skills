#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["gmsh==5.0.0"]
# ///
"""Mesh one or more 2D shapes, run SU2 on them and report drag per meter of span.

    section.py naca0012:0.211 --speed 45 --alpha 2           # airfoil, 0.211 m chord
    section.py naca0030:0.045 --speed 45                     # strut fairing
    section.py circle:0.010 circle:0.010@0.026 --speed 45 --unsteady  # tubes 26 mm apart in the flow
    section.py section.dat:0.211 --speed 45 --mesh-only

A shape is NAME:SIZE[@X[,Y]] in meters: a NACA 00xx name, `circle`, or a coordinate file that runs
from the trailing edge around the nose and back. X is the leading edge. The flow is toward +X.
"""
import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

DENSITY, VISCOSITY = 1.225, 1.789e-5


def parse_shape(text):
    match = re.fullmatch(r"(.+?):([\d.eE+-]+)(?:@([\d.eE+-]+)(?:,([\d.eE+-]+))?)?", text)
    if not match:
        raise SystemExit(f"cannot read shape {text!r}; expected NAME:SIZE[@X[,Y]]")
    name, size, x, y = match.groups()
    return {"name": name, "size": float(size), "x": float(x or 0), "y": float(y or 0)}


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


def outline(name, count=121):
    """Unit-chord points from the upper trailing edge around the nose to the lower one."""
    if match := re.fullmatch(r"(?i)naca00(\d\d)", name):
        thickness = int(match[1]) / 100
        shares = [(1 + math.cos(math.pi * i / (count - 1))) / 2 for i in range(count)]
        half = [5 * thickness * (0.2969 * math.sqrt(s) - 0.1260 * s - 0.3516 * s**2
                                 + 0.2843 * s**3 - 0.1015 * s**4) for s in shares]
        return list(zip(shares, half)) + [(s, -h) for s, h in list(zip(shares, half))[-2::-1]]
    if re.fullmatch(r"(?i)naca ?\d+", name) and not Path(name).exists():
        raise SystemExit(f"{name}: only symmetric NACA 00xx sections are built in; give a coordinate file instead")
    return read_coordinates(name)


def shedding_size(shapes):
    """Size that sets the time step: the smallest tube, or the smallest shape if there are none."""
    return min([s["size"] for s in shapes if s["name"].lower() == "circle"] or [s["size"] for s in shapes])


def find_warnings(shapes, speed, unsteady):
    """Cases outside the range this setup was checked in."""
    found = []
    for shape in shapes:
        reynolds = DENSITY * speed * shape["size"] / VISCOSITY
        label = f"{shape['name']}:{shape['size']:g} at Re {reynolds:,.0f}"
        if shape["name"].lower() == "circle":
            if not unsteady:
                found.append(f"{label}: a steady run suppresses vortex shedding; use --unsteady")
            if not 1e4 <= reynolds <= 1e5:
                found.append(f"{label}: tubes were only checked near Re 31,000, and real drag falls sharply "
                             "somewhere above 200,000; low confidence")
        elif reynolds < 1e5:
            found.append(f"{label}: a real boundary layer may stay laminar and separate, which this fully turbulent "
                         "setup cannot show; drag may be too low")
    return found


def mesh(shapes, path, speed, refine, farfield):
    import gmsh
    gmsh.initialize(["gmsh", "-v", "2"], interruptible=False)
    geo = gmsh.model.geo
    length = max(s["size"] for s in shapes)
    loops, corners = [], []
    for shape in shapes:
        size, x0, y0 = shape["size"], shape["x"], shape["y"]
        if shape["name"].lower() == "circle":
            radius = size / 2
            center = geo.addPoint(x0 + radius, y0, 0)
            ring = [geo.addPoint(x0 + radius + radius * math.cos(a), y0 + radius * math.sin(a), 0)
                    for a in (0, math.pi / 2, math.pi, 3 * math.pi / 2)]
            curves = [geo.addCircleArc(ring[i], center, ring[(i + 1) % 4]) for i in range(4)]
            around = round(40 * refine)
            for curve in curves:
                geo.mesh.setTransfiniteCurve(curve, around + 1)
        else:
            points = outline(shape["name"])
            tags = [geo.addPoint(x0 + size * x, y0 + size * y, 0) for x, y in points]
            if math.dist(points[0], points[-1]) < 1e-6:
                tags[-1] = tags[0]
            nose = min(range(len(points)), key=lambda i: points[i][0])
            curves = [geo.addSpline(tags[:nose + 1]), geo.addSpline(tags[nose:])]
            for curve in curves:
                geo.mesh.setTransfiniteCurve(curve, round(140 * refine) + 1, "Bump", 0.15)
            corners.append(tags[0])
            if tags[-1] != tags[0]:
                base = geo.addLine(tags[-1], tags[0])
                geo.mesh.setTransfiniteCurve(base, max(4, round(6 * refine)) + 1)
                curves.append(base)
                corners.append(tags[-1])
        shape["curves"] = curves
        loops.append(geo.addCurveLoop(curves))

    middle = sum(s["x"] + s["size"] / 2 for s in shapes) / len(shapes)
    radius = farfield * length
    hub = geo.addPoint(middle, 0, 0)
    ring = [geo.addPoint(middle + radius * math.cos(a), radius * math.sin(a), 0)
            for a in (0, math.pi / 2, math.pi, 3 * math.pi / 2)]
    outer = [geo.addCircleArc(ring[i], hub, ring[(i + 1) % 4]) for i in range(4)]
    surface = geo.addPlaneSurface([geo.addCurveLoop(outer), *loops])
    geo.synchronize()

    for number, shape in enumerate(shapes):
        gmsh.model.addPhysicalGroup(1, shape["curves"], name=f"body{number}")
    gmsh.model.addPhysicalGroup(1, outer, name="farfield")
    gmsh.model.addPhysicalGroup(2, [surface], name="fluid")

    field = gmsh.model.mesh.field
    walls = [curve for shape in shapes for curve in shape["curves"]]
    # First cell for y+ near 1, from flat-plate skin friction on the smallest shape.
    reynolds = DENSITY * speed * min(s["size"] for s in shapes) / VISCOSITY
    friction_speed = speed * math.sqrt(0.5 * 0.058 * reynolds**-0.2)
    first = VISCOSITY / (DENSITY * friction_speed) / refine
    smallest = min(s["size"] for s in shapes)
    layer = field.add("BoundaryLayer")
    field.setNumbers(layer, "CurvesList", walls)
    field.setNumber(layer, "Size", first)
    field.setNumber(layer, "Ratio", 1.2)
    field.setNumber(layer, "Thickness", 0.06 * smallest)
    field.setNumber(layer, "Quads", 1)
    if corners:
        field.setNumbers(layer, "FanPointsList", corners)
    field.setAsBoundaryLayer(layer)

    near = field.add("Distance")
    field.setNumbers(near, "CurvesList", walls)
    field.setNumber(near, "Sampling", 200)
    spread = field.add("Threshold")
    for key, value in {"InField": near, "SizeMin": 0.02 * smallest / refine, "SizeMax": radius / 12,
                       "DistMin": 0.1 * smallest, "DistMax": radius}.items():
        field.setNumber(spread, key, value)
    wake = field.add("Box")
    end = max(s["x"] + s["size"] for s in shapes)
    top, bottom = max(s["y"] for s in shapes), min(s["y"] for s in shapes)
    width = max(s["size"] * (1 if s["name"].lower() == "circle" else 0.25) for s in shapes)
    for key, value in {"VIn": 0.04 * width / refine, "VOut": radius, "XMin": min(s["x"] for s in shapes),
                       "XMax": end + 6 * width, "YMin": bottom - width, "YMax": top + width,
                       "Thickness": 20 * width}.items():
        field.setNumber(wake, key, value)
    smallest_size = field.add("Min")
    field.setNumbers(smallest_size, "FieldsList", [spread, wake])
    field.setAsBackgroundMesh(smallest_size)
    for option in ("MeshSizeExtendFromBoundary", "MeshSizeFromPoints", "MeshSizeFromCurvature"):
        gmsh.option.setNumber(f"Mesh.{option}", 0)
    gmsh.model.mesh.generate(2)
    cells = sum(len(tags) for tags in gmsh.model.mesh.getElements(2)[1])
    gmsh.write(str(path))
    gmsh.finalize()
    return cells


def config(shapes, args):
    angle = math.radians(args.alpha)
    velocity = f"( {args.speed * math.cos(angle):.8g}, {args.speed * math.sin(angle):.8g}, 0.0 )"
    bodies = [f"body{i}" for i in range(len(shapes))]
    listed = ", ".join(bodies)
    settings = {
        "SOLVER": "INC_RANS", "KIND_TURB_MODEL": args.model,
        "INC_DENSITY_MODEL": "CONSTANT", "INC_DENSITY_INIT": DENSITY, "INC_VELOCITY_INIT": velocity,
        "VISCOSITY_MODEL": "CONSTANT_VISCOSITY", "MU_CONSTANT": VISCOSITY,
        # Coefficients use the first shape's size, per meter of span.
        "REF_LENGTH": shapes[0]["size"], "REF_AREA": shapes[0]["size"],
        "REF_ORIGIN_MOMENT_X": shapes[0]["x"] + shapes[0]["size"] / 4,
        "REF_ORIGIN_MOMENT_Y": shapes[0]["y"], "REF_ORIGIN_MOMENT_Z": 0.0,
        "MARKER_HEATFLUX": "( " + ", ".join(f"{b}, 0.0" for b in bodies) + " )",
        "MARKER_FAR": "( farfield )", "MARKER_MONITORING": f"( {listed} )", "MARKER_PLOTTING": f"( {listed} )",
        # Least-squares gradients diverge on the thin wall cells of this mesh.
        "NUM_METHOD_GRAD": "GREEN_GAUSS", "CONV_NUM_METHOD_FLOW": "FDS", "MUSCL_FLOW": "YES",
        "SLOPE_LIMITER_FLOW": "NONE", "TIME_DISCRE_FLOW": "EULER_IMPLICIT",
        "CONV_NUM_METHOD_TURB": "SCALAR_UPWIND", "MUSCL_TURB": "NO", "TIME_DISCRE_TURB": "EULER_IMPLICIT",
        "CFL_NUMBER": 5, "CFL_ADAPT": "YES", "CFL_ADAPT_PARAM": "( 0.5, 1.1, 2.0, 100.0 )",
        "LINEAR_SOLVER": "FGMRES", "LINEAR_SOLVER_PREC": "ILU", "LINEAR_SOLVER_ERROR": 1e-3,
        "LINEAR_SOLVER_ITER": 10, "MGLEVEL": 0,
        "MESH_FILENAME": "mesh.su2", "MESH_FORMAT": "SU2", "TABULAR_FORMAT": "CSV", "CONV_FILENAME": "history",
        "HISTORY_OUTPUT": "( ITER, RMS_RES, AERO_COEFF, AERO_COEFF_SURF )",
        "OUTPUT_FILES": "( RESTART, PARAVIEW, SURFACE_CSV )",
        "VOLUME_OUTPUT": "( COORDINATES, SOLUTION, PRIMITIVE )",
        "SCREEN_WRT_FREQ_INNER": 100,
    }
    if args.unsteady:
        # A round tube sheds about one vortex pair per five diameters of travel: 50 steps per cycle.
        settings |= {
            "TIME_DOMAIN": "YES", "TIME_MARCHING": "DUAL_TIME_STEPPING-2ND_ORDER",
            "TIME_STEP": shedding_size(shapes) / args.speed / 10, "TIME_ITER": args.steps, "MAX_TIME": 1e9,
            "INNER_ITER": 15, "CONV_FIELD": "RMS_PRESSURE", "CONV_RESIDUAL_MINVAL": -12,
            "HISTORY_WRT_FREQ_INNER": 0, "OUTPUT_WRT_FREQ": args.steps, "SCREEN_WRT_FREQ_TIME": 50,
            "SCREEN_OUTPUT": "( TIME_ITER, RMS_PRESSURE, DRAG, LIFT )",
        }
    else:
        settings |= {
            "ITER": args.steps, "CONV_FIELD": "DRAG", "CONV_CAUCHY_ELEMS": 200, "CONV_CAUCHY_EPS": 1e-6,
            "CONV_STARTITER": 500, "OUTPUT_WRT_FREQ": args.steps,
            "SCREEN_OUTPUT": "( INNER_ITER, RMS_PRESSURE, DRAG, LIFT )",
        }
    settings |= overrides(args)
    return "".join(f"{key}= {value}\n" for key, value in settings.items())


def overrides(args):
    return {key.strip(): value.strip() for key, _, value in (item.partition("=") for item in args.set)}


def read_history(folder):
    with open(folder / "history.csv", newline="") as file:
        rows = [[cell.strip().strip('"').strip() for cell in row] for row in csv.reader(file)]
    names = rows[0]
    return [dict(zip(names, map(float, row))) for row in rows[1:] if len(row) == len(names)]


def summarize(rows, shapes, args):
    """Average the last part of the run, and measure how much that average still moves."""
    count = len(rows)
    tail = rows[count // 2:] if args.unsteady else rows[-max(1, min(200, count // 5)):]
    half = len(tail) // 2 or 1

    def mean(name, part=tail):
        return sum(row[name] for row in part) / len(part)

    drag, size = mean("CD"), shapes[0]["size"]
    pressure = 0.5 * DENSITY * args.speed**2
    drift = abs(mean("CD", tail[half:] or tail) - mean("CD", tail[:half])) / max(abs(drag), 1e-12)
    result = {
        "reynolds": DENSITY * args.speed * size / VISCOSITY, "iterations": count,
        "CD": drag, "CL": mean("CL"), "drag_N_per_m": drag * size * pressure,
        "drag_area_mm2_per_mm": 1e3 * drag * size, "drift": drift,
        "log10_pressure_residual_drop": rows[0]["rms[P]"] - rows[-1]["rms[P]"],
        "drag_share": {f"body{i}": mean(f"CD(body{i})") for i in range(len(shapes))
                       if f"CD(body{i})" in rows[0]},
        "settled": drift < (0.03 if args.unsteady else 0.002),
    }
    if args.unsteady:
        lift = [row["CL"] for row in tail]
        average = sum(lift) / len(lift)
        swings = sum(1 for a, b in zip(lift, lift[1:]) if (a - average) * (b - average) < 0) / 2
        result["CL_amplitude"] = (max(lift) - min(lift)) / 2
        size = shedding_size(shapes)
        step = float(overrides(args).get("TIME_STEP", size / args.speed / 10))
        result["strouhal"] = swings / (len(lift) * step) * size / args.speed
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("shapes", nargs="+", type=parse_shape, metavar="SHAPE")
    parser.add_argument("--speed", type=float, required=True, help="m/s")
    parser.add_argument("--alpha", type=float, default=0.0)
    parser.add_argument("--model", choices=("SST", "SA"), default="SST")
    parser.add_argument("--unsteady", action="store_true", help="time-accurate; needed for blunt shapes")
    parser.add_argument("--steps", type=int, help="iterations (3000), or time steps if unsteady (1000)")
    parser.add_argument("--refine", type=float, default=1.0, help="mesh density multiplier")
    parser.add_argument("--farfield", type=float, default=50, help="outer radius in lengths of the largest shape")
    parser.add_argument("--ranks", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override an SU2 setting")
    parser.add_argument("--out", type=Path, required=True, help="new or empty folder for this case")
    parser.add_argument("--mesh-only", action="store_true")
    parser.add_argument("--timeout", type=float, default=1800)
    args = parser.parse_args()
    args.steps = args.steps or (1000 if args.unsteady else 3000)

    for shape in args.shapes:
        if shape["name"].lower() != "circle":
            outline(shape["name"])  # Stops here if the shape is not usable.
    # The installer's folder, in case it is not on PATH yet.
    os.environ["PATH"] += os.pathsep + str(Path.home() / ".local/bin")
    for tool in ("SU2_CFD", "mpirun"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} not found on PATH or in ~/.local/bin; see scripts/install_su2.sh in this skill")
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit(f"{args.out} is not empty")
    args.out.mkdir(parents=True, exist_ok=True)
    cells = mesh(args.shapes, args.out / "mesh.su2", args.speed, args.refine, args.farfield)
    (args.out / "case.cfg").write_text(config(args.shapes, args))
    print(f"{cells} cells in {args.out}", file=sys.stderr)
    if not cells:
        raise SystemExit("the mesh is empty: check that the shapes do not overlap or cross themselves")
    warnings = find_warnings(args.shapes, args.speed, args.unsteady)
    if args.mesh_only:
        return
    with open(args.out / "log.txt", "w") as log:
        try:
            code = subprocess.run(["mpirun", "-n", str(args.ranks), "SU2_CFD", "case.cfg"], cwd=args.out,
                                  stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout).returncode
        except subprocess.TimeoutExpired:
            raise SystemExit(f"stopped after {args.timeout:.0f} s; see {args.out / 'log.txt'}")
    if code:
        raise SystemExit(f"SU2 failed:\n{(args.out / 'log.txt').read_text()[-1500:]}")
    result = {"cells": cells, **summarize(read_history(args.out), args.shapes, args), "warnings": warnings}
    print(json.dumps(result, indent=2))
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if not result["settled"]:
        advice = "raise --steps" if args.unsteady else "raise --steps, or use --unsteady"
        print(f"drag is still changing: {advice}", file=sys.stderr)


if __name__ == "__main__":
    main()
