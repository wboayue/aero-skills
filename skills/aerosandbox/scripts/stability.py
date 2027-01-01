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
An "airfoil" is a NACA or UIUC name, or a .dat file next to the JSON. Optional: "twist_deg" on a section,
"symmetric": false on a surface that is not mirrored, and "pitch_travel_deg" for the aircraft.
"""
import argparse
import json
import math
from pathlib import Path

import aerosandbox as asb

RHO, G = 1.225, 9.80665


def section_airfoil(name):
    return asb.Airfoil(name=Path(name).stem, coordinates=name) if name.endswith(".dat") else asb.Airfoil(name)


def wing(surface, deflection):
    sections = []
    for section in surface["sections"]:
        controls = []
        if "pitch_control" in section:
            controls = [asb.ControlSurface(name="pitch", symmetric=True, deflection_deg=deflection,
                                           hinge_point=section["pitch_control"])]
        sections.append(asb.WingXSec(xyz_le=section["le"], chord=section["chord"],
                                     twist_deg=section.get("twist_deg", 0), airfoil=section_airfoil(section["airfoil"]),
                                     control_surfaces=controls))
    # Mirroring a surface on the centerline would put two copies in one place, which has no solution.
    centered = all(abs(section["le"][1]) < 1e-9 for section in surface["sections"])
    return asb.Wing(name=surface["name"], symmetric=surface.get("symmetric", True) and not centered, xsecs=sections)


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


def clean_drag(plane, cg, speed, lift, alpha, deflection, trip):
    """AeroBuildup drag in N at the required lift, which it reaches at a different angle than the lattice."""
    def solve(angle):
        result = asb.AeroBuildup(airplane=airplane(plane, cg, deflection),
                                 op_point=asb.OperatingPoint(velocity=speed, alpha_deg=angle),
                                 xtr_upper=trip, xtr_lower=trip).run()
        return float(result["CL"]) - lift, float(result["D"])

    low, (low_error, _) = alpha - 1, solve(alpha - 1)
    error, drag = solve(alpha)
    for _ in range(8):
        if abs(error) < 0.002:
            return drag
        if error == low_error:
            break
        step = -error * (alpha - low) / (error - low_error)
        low, low_error, alpha = alpha, error, alpha + max(-4.0, min(4.0, step))
        error, drag = solve(alpha)
    return None  # Past stall, or no such lift.


def find_warnings(plane, result):
    found = []
    if result["static_margin"] <= 0:
        found.append("unstable in pitch; the CG is behind the neutral point")
    if result["Cnb"] <= 0:
        found.append("unstable in yaw")
    if abs(result["neutral_point_change_on_refining_m"]) > 0.005 * result["mean_chord_m"]:
        found.append("the neutral point moves with lattice resolution; do not trust the margin")
    for surface in plane["surfaces"]:
        if "pitch_control" in surface["sections"][-1]:
            found.append(f"{surface['name']}: pitch_control on the last section does nothing; put it on the inboard end")
    travel = plane.get("pitch_travel_deg")
    limit = 0.6 * travel if travel else 15
    for p in result["trim"]:
        at = f"{p['speed_m_s']:g} m/s: "
        if p["CL"] > 1.0:
            found.append(f"{at}needs CL {p['CL']:.2f}, probably at or past stall")
        if "alpha_deg" not in p:
            continue
        if abs(p["alpha_deg"]) > 10:
            found.append(f"{at}trim alpha {p['alpha_deg']:.1f} deg is outside the linear range; check stall")
        if abs(p["deflection_deg"]) > limit:
            why = f"60% of the {travel:g} deg travel" if travel else "15 deg"
            found.append(f"{at}trim deflection {p['deflection_deg']:.1f} deg is more than {why}")
        if p["clean_drag_N"] is None:
            found.append(f"{at}AeroBuildup cannot reach the required lift, so there is no drag value")
    return found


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
            drags = [clean_drag(plane, cg, speed, lift, alpha, deflection, trip) for trip in (1.0, 0.05)]
            drags = None if None in drags else sorted(drags)
            point |= {"alpha_deg": alpha, "deflection_deg": deflection, "clean_drag_N": drags}
        result["trim"].append(point)
    result["warnings"] = find_warnings(plane, result)
    return result


def report(result):
    print(f"Mass {result['mass_kg']:.3f} kg, CG x = {result['cg_x_m']:.4f} m, wing {result['wing_area_m2']:.4f} m2, "
          f"mean chord {result['mean_chord_m']:.4f} m")
    print(f"Neutral point x = {result['neutral_point_x_m']:.4f} m, static margin {result['static_margin']:.1%}")
    print(f"Lift slope {result['CLa']:.2f} /rad, yaw stiffness Cnb {result['Cnb']:+.3f} /rad")
    print("\n  m/s      CL   alpha  deflection   clean drag (N), low - high")
    for p in result["trim"]:
        line = f"{p['speed_m_s']:5.1f} {p['CL']:7.3f}"
        if "alpha_deg" in p:
            line += f" {p['alpha_deg']:7.2f} {p['deflection_deg']:11.2f}   " + " - ".join(
                f"{d:.2f}" for d in p["clean_drag_N"] or [math.nan])
        print(line)
    for warning in result["warnings"]:
        print("WARNING: " + warning)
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
    for section in (section for surface in plane["surfaces"] for section in surface["sections"]):
        if section["airfoil"].endswith(".dat"):
            section["airfoil"] = str(args.plane.resolve().parent / section["airfoil"])
            if not Path(section["airfoil"]).is_file():
                raise SystemExit(f"no such airfoil file: {section['airfoil']}")
    cg = plane["cg_x_m"] if args.cg is None else args.cg
    if args.margin is not None:
        if not -1 < args.margin < 1:
            parser.error("--margin is a fraction of the mean chord: use 0.10 for 10%")
        cg = cg_for_margin(plane, args.margin)
    result = analyze(plane, cg, plane["mass_kg"] if args.mass is None else args.mass)
    print(json.dumps(result, indent=2)) if args.json else report(result)


if __name__ == "__main__":
    main()
