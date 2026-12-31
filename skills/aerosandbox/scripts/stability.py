#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["aerosandbox==4.6.2"]
# ///
"""Neutral point, static margin, trim and clean drag of an aircraft described in JSON.

    stability.py plane.json
    stability.py plane.json --margin 0.10                 # find the CG for a 10% static margin
    stability.py plane.json --cg 0.090 --mass 1.8 --json

See examples/flying_wing.json for the format. Meters and kilograms; x aft, y right, z up. The first
surface is the main wing: its area, chord and span are the reference values. A section's
"pitch_control" is the hinge position as a chord fraction, and reaches to the next section outboard.
"""
import argparse
import json
import math
from pathlib import Path

import aerosandbox as asb

RHO, G = 1.225, 9.80665


def wing(surface, deflection):
    sections = []
    for section in surface["sections"]:
        controls = []
        if "pitch_control" in section:
            controls = [asb.ControlSurface(name="pitch", symmetric=True, deflection_deg=deflection,
                                           hinge_point=section["pitch_control"])]
        sections.append(asb.WingXSec(xyz_le=section["le"], chord=section["chord"],
                                     twist_deg=section.get("twist_deg", 0), airfoil=asb.Airfoil(section["airfoil"]), control_surfaces=controls))
    return asb.Wing(name=surface["name"], symmetric=surface.get("symmetric", True), xsecs=sections)


def airplane(plane, cg, deflection=0.0, surfaces=True, bodies=True):
    wings = [wing(surface, deflection) for surface in plane["surfaces"]]
    fuselages = [asb.Fuselage(name=body["name"], xsecs=[
        asb.FuselageXSec(xyz_c=[s["x"], s.get("y", 0), s.get("z", 0)], width=s["width"], height=s["height"])
        for s in body["sections"]]) for body in plane.get("bodies", [])]
    main = wings[0]
    # Reference values stay the main wing's, so coefficients of separate parts can be added.
    return asb.Airplane(xyz_ref=[cg, 0, 0], wings=wings if surfaces else [], fuselages=fuselages if bodies else [],
                        s_ref=main.area(), c_ref=main.mean_aerodynamic_chord(), b_ref=main.span())


def lattice(plane, cg, speed, alpha=0.0, deflection=0.0, refine=1, derivatives=False):
    solver = asb.VortexLatticeMethod(
        airplane=airplane(plane, cg, deflection, bodies=False),
        op_point=asb.OperatingPoint(velocity=speed, alpha_deg=alpha),
        spanwise_resolution=8 * refine, chordwise_resolution=8 * refine)
    if derivatives:
        return solver.run_with_stability_derivatives(p=False, q=False, r=False)
    return solver.run()


def stability_slopes(plane, cg, speed):
    """Lift, pitch and yaw slopes per radian about the CG, and the lattice's own result."""
    total = lattice(plane, cg, speed, derivatives=True)
    slopes = {key: float(total[key]) for key in ("CLa", "Cma", "Cnb")}
    if plane.get("bodies"):
        # The lattice only sees lifting surfaces, so add the bodies from AeroBuildup.
        body = asb.AeroBuildup(airplane=airplane(plane, cg, surfaces=False),
                               op_point=asb.OperatingPoint(velocity=speed)
                               ).run_with_stability_derivatives(p=False, q=False, r=False)
        slopes = {key: value + float(body[key]) for key, value in slopes.items()}
    return slopes, total


def cg_for_margin(plane, margin):
    """CG x that gives a static margin, as a fraction of the main wing's mean chord."""
    cg, chord = plane["cg_x_m"], airplane(plane, 0).c_ref
    for _ in range(2):  # The neutral point barely depends on the CG, so this converges at once.
        slopes, _ = stability_slopes(plane, cg, max(plane["speeds_m_s"]))
        cg += (-slopes["Cma"] / slopes["CLa"] - margin) * chord
    return cg


def analyze(plane, cg, mass):
    speeds = plane["speeds_m_s"]
    fast = max(speeds)
    reference = airplane(plane, cg)
    slopes, total = stability_slopes(plane, cg, fast)
    fine = lattice(plane, cg, fast, refine=2, derivatives=True)
    margin = -slopes["Cma"] / slopes["CLa"]
    result = {
        "mass_kg": mass, "cg_x_m": cg, "wing_area_m2": reference.s_ref, "mean_chord_m": reference.c_ref,
        "neutral_point_x_m": cg + margin * reference.c_ref, "static_margin": margin, **slopes,
        "neutral_point_change_on_refining_m": float(fine["x_np"] - total["x_np"]), "trim": []}

    base = lattice(plane, cg, fast)
    step = 2.0
    moved = lattice(plane, cg, fast, deflection=step)
    lift_slope, moment_slope = ((float(moved[key]) - float(base[key])) / step for key in ("CL", "Cm"))
    result["pitch_control"] = {"CL_per_deg": lift_slope, "Cm_per_deg": moment_slope}
    a, c = (math.radians(slopes[key]) for key in ("CLa", "Cma"))
    for speed in speeds:
        lift = mass * G / (0.5 * RHO * speed**2 * reference.s_ref)
        point = {"speed_m_s": speed, "CL": lift}
        if abs(moment_slope) > 1e-6:
            # Solve lift = weight and moment = 0 for angle of attack and deflection.
            need, moment = lift - float(base["CL"]), -float(base["Cm"])
            determinant = a * moment_slope - lift_slope * c
            alpha = (need * moment_slope - lift_slope * moment) / determinant
            deflection = (a * moment - c * need) / determinant
            drags = [float(asb.AeroBuildup(
                airplane=airplane(plane, cg, deflection),
                op_point=asb.OperatingPoint(velocity=speed, alpha_deg=alpha),
                xtr_upper=trip, xtr_lower=trip).run()["D"]) for trip in (1.0, 0.05)]
            point |= {"alpha_deg": alpha, "deflection_deg": deflection, "clean_drag_N": drags}
        result["trim"].append(point)
    return result


def report(result):
    print(f"Mass {result['mass_kg']:.3f} kg, CG x = {result['cg_x_m']:.4f} m, wing {result['wing_area_m2']:.4f} m2, "
          f"mean chord {result['mean_chord_m']:.4f} m")
    print(f"Neutral point x = {result['neutral_point_x_m']:.4f} m, static margin {result['static_margin']:.1%}")
    print(f"Lift slope {result['CLa']:.2f} /rad, yaw stiffness Cnb {result['Cnb']:+.3f} /rad")
    print("\n  m/s      CL   alpha  deflection   clean drag (N), free and forced transition")
    for p in result["trim"]:
        line = f"{p['speed_m_s']:5.1f} {p['CL']:7.3f}"
        if "alpha_deg" in p:
            line += f" {p['alpha_deg']:7.2f} {p['deflection_deg']:11.2f}   " + " - ".join(
                f"{d:.2f}" for d in p["clean_drag_N"])
        print(line)
    if result["static_margin"] <= 0:
        print("WARNING: unstable in pitch; the CG is behind the neutral point")
    if result["Cnb"] <= 0:
        print("WARNING: unstable in yaw")
    if abs(result["neutral_point_change_on_refining_m"]) > 0.005 * result["mean_chord_m"]:
        print("WARNING: the neutral point moves with lattice resolution; do not trust the margin")
    if not any("alpha_deg" in p for p in result["trim"]):
        print("No pitch_control in the file, so trim and drag were skipped")
    print("\nLinear trim, so it drifts near stall. Positive deflection is trailing edge down. Drag leaves out"
          "\nmasts, gear, gaps and cooling. Not modeled: prop wash, stall, flutter, strength.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plane", type=Path)
    balance = parser.add_mutually_exclusive_group()
    balance.add_argument("--cg", type=float, help="CG x in m, instead of the file's")
    balance.add_argument("--margin", type=float, help="find the CG for this static margin, such as 0.10")
    parser.add_argument("--mass", type=float, help="mass in kg, instead of the file's")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    plane = json.loads(args.plane.read_text())
    cg = plane["cg_x_m"] if args.cg is None else args.cg
    if args.margin is not None:
        if not -1 < args.margin < 1:
            parser.error("--margin is a fraction of the mean chord: use 0.10 for 10%")
        cg = cg_for_margin(plane, args.margin)
    result = analyze(plane, cg, plane["mass_kg"] if args.mass is None else args.mass)
    print(json.dumps(result, indent=2)) if args.json else report(result)


if __name__ == "__main__":
    main()
