#!/usr/bin/env python3
"""Loads, spar and skin stress, bending, joint pressure and divergence speed of a wing.

    wing_loads.py structure.json
    wing_loads.py structure.json --json

See examples/structure.json for the format; its "plane" is the aerosandbox or cad-aero skill's plane.json. The wing
is a cantilever from the centerline. Spars carry all the bending where there is one; elsewhere the skin does.
"""
import argparse
import json
import math
import re
from pathlib import Path

RHO, G = 1.225, 9.80665
COUNT = 400  # Stations along the half span.

# Stiffness and strength in MPa: starting values for a first estimate, meant to be replaced by a datasheet or a test.
# "strength" of the printed materials is across the layers, as in a panel printed standing on its rib.
MATERIALS = {
    "carbon_pultruded": {"E": 120e3, "G": 4e3, "strength": 600},
    "carbon_wrapped": {"E": 60e3, "G": 8e3, "strength": 300},
    "aluminum_6061_t6": {"E": 69e3, "G": 26e3, "strength": 240},
    "spruce": {"E": 10e3, "G": 0.6e3, "strength": 30},
    "pla": {"E": 2500, "G": 900, "strength": 15, "bearing": 30},
    "petg": {"E": 1800, "G": 650, "strength": 15, "bearing": 25},
    "lw_pla": {"E": 900, "G": 320, "strength": 3, "bearing": 5},
}


def material(name, custom):
    table = {**MATERIALS, **custom}
    if name not in table:
        raise SystemExit(f"no material '{name}'; use one of {', '.join(sorted(table))} or add it under \"materials\"")
    return table[name]


# --- geometry ---------------------------------------------------------------------------------------

def airfoil(name, folder):
    """Unit-chord (upper, lower) lists from nose to tail."""
    if name.endswith(".dat"):
        rows = []
        for line in (folder / name).read_text().splitlines():
            try:
                x, y = map(float, line.split()[:2])
            except ValueError:
                continue
            rows.append((x, y))
        nose = min(range(len(rows)), key=lambda i: rows[i][0])
        return rows[nose::-1], rows[nose:]
    match = re.fullmatch(r"(?i)naca ?(\d)(\d)(\d\d)", name)
    if not match:
        raise SystemExit(f"airfoil '{name}': only NACA 4-digit names are built in; give a .dat file")
    m, p, t = int(match[1]) / 100, int(match[2]) / 10, int(match[3]) / 100
    upper, lower = [], []
    for i in range(61):
        x = (1 - math.cos(math.pi * i / 60)) / 2
        half = 5 * t * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
        mean = 0 if not m else m / p**2 * (2 * p * x - x * x) if x < p else \
            m / (1 - p)**2 * (1 - 2 * p + 2 * p * x - x * x)
        upper.append((x, mean + half))
        lower.append((x, mean - half))
    return upper, lower


def height(line, x):
    for (x1, y1), (x2, y2) in zip(line, line[1:]):
        if x1 <= x <= x2:
            return y1 if x1 == x2 else y1 + (x - x1) / (x2 - x1) * (y2 - y1)
    return line[-1][1]


def shell(foil):
    """Of a unit-chord shell of unit thickness: bending I, farthest fiber, enclosed area and perimeter."""
    outline = foil[0][::-1] + foil[1][1:]
    pairs = list(zip(outline, outline[1:] + outline[:1]))
    lengths = [math.dist(a, b) for a, b in pairs]
    total = sum(lengths)
    middle = sum(n * (a[1] + b[1]) / 2 for n, (a, b) in zip(lengths, pairs)) / total
    inertia = sum(n * ((a[1] - middle)**2 + (a[1] - middle) * (b[1] - middle) + (b[1] - middle)**2) / 3
                  for n, (a, b) in zip(lengths, pairs))
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2
    return {"I": inertia, "fiber": max(abs(y - middle) for _, y in outline), "area": area, "perimeter": total}


def half_wing(plane, folder):
    """Chord, quarter-chord x and airfoil at COUNT + 1 stations, in mm."""
    sections = plane["surfaces"][0]["sections"]
    if not plane["surfaces"][0].get("symmetric", True):
        raise SystemExit("the first surface must be the symmetric main wing")
    places = [1000 * s["le"][1] for s in sections]
    foils = [airfoil(s["airfoil"], folder) for s in sections]
    shells = [shell(foil) for foil in foils]
    stations = []
    for i in range(COUNT + 1):
        y = places[0] + (places[-1] - places[0]) * i / COUNT
        k = next((n for n in range(len(places) - 1) if y <= places[n + 1] + 1e-9), len(places) - 2)
        t = (y - places[k]) / (places[k + 1] - places[k])

        def mix(a, b):
            return a + t * (b - a)

        stations.append({
            "y": y, "chord": 1000 * mix(sections[k]["chord"], sections[k + 1]["chord"]),
            "shell": {key: mix(shells[k][key], shells[k + 1][key]) for key in shells[k]},
            "depth": lambda x, k=k, t=t: tuple(
                height(foils[k][side], x) * (1 - t) + height(foils[k + 1][side], x) * t for side in (0, 1))})
    return stations


# --- loads ------------------------------------------------------------------------------------------

def integrate(values, step, backward=False):
    """Running trapezoid integral from the first station, or from the last one back."""
    values = values[::-1] if backward else values
    out = [0.0]
    for a, b in zip(values, values[1:]):
        out.append(out[-1] + (a + b) / 2 * step)
    return out[::-1] if backward else out


def load_factors(spec, mass, area, chord, span):
    """Flight load factors at the top speed, and the one to design for."""
    speed, lift_max = spec["max_speed_m_s"], spec.get("cl_max", 1.2)
    pressure, loading = 0.5 * RHO * speed**2, mass * G / area
    aspect = span**2 / area
    slope = 2 * math.pi * aspect / (aspect + 2)
    limit = pressure * lift_max / loading
    # Gust formula of 14 CFR 23.341, in SI units.
    ratio = 2 * loading / (RHO * G * chord * slope)
    gust = 1 + 0.88 * ratio / (5.3 + ratio) * RHO * spec.get("gust_m_s", 5) * speed * slope / (2 * loading)
    pull = spec.get("maneuver_g") or limit
    return {"stall_limit_g": limit, "gust_g": gust, "maneuver_g": pull, "design_g": min(max(pull, gust), limit),
            "lift_slope": slope}


def loads(stations, mass, g, wing_mass, points):
    """Shear (N) and bending moment (N mm) along the half wing."""
    step = stations[1]["y"] - stations[0]["y"]
    reach, chords = stations[-1]["y"], [s["chord"] for s in stations]
    area = integrate(chords, step)[-1]
    # Schrenk: the lift follows the mean of the chord and an ellipse of the same area.
    ellipse = [4 * area / (math.pi * reach) * math.sqrt(max(0, 1 - (s["y"] / reach)**2)) for s in stations]
    lift = [(c + e) / 2 for c, e in zip(chords, ellipse)]
    scale = mass * G * g / 2 / integrate(lift, step)[-1]
    weight = wing_mass * G * g / 2 / area
    net = [scale * n - weight * c for n, c in zip(lift, chords)]
    shear = integrate(net, step, backward=True)
    for point in points:
        shear = [v - (point["g"] / 1000 * G * g if s["y"] <= point["y_mm"] else 0) for v, s in zip(shear, stations)]
    return shear, integrate(shear, step, backward=True)


# --- structure --------------------------------------------------------------------------------------

def spar_section(spar):
    """Bending I (mm4), farthest fiber (mm), height (mm) and polar J (mm4)."""
    if "od_mm" in spar:
        outer, inner = spar["od_mm"], spar.get("id_mm", 0)
        inertia = math.pi * (outer**4 - inner**4) / 64
        return inertia, outer / 2, outer, 2 * inertia
    if "cap_mm" in spar:  # Two flat strips held apart by a web.
        tall, (width, thick) = spar["height_mm"], spar["cap_mm"]
        return width * (tall**3 - (tall - 2 * thick)**3) / 12, tall / 2, tall, 0.0
    return spar["width_mm"] * spar["height_mm"]**3 / 12, spar["height_mm"] / 2, spar["height_mm"], 0.0


def divergence_speed(stations, stiffness, axis, slope):
    """Speed in m/s at which the wing twists without limit; None if the axis is at or ahead of the quarter chord."""
    arm = axis - 0.25
    if arm <= 0 or min(stiffness[:-1]) <= 0:
        return None
    step = (stations[1]["y"] - stations[0]["y"]) / 1000
    drive = [slope * arm * (s["chord"] / 1000)**2 for s in stations]
    twist, pressure = [s["y"] / stations[-1]["y"] for s in stations], 0.0
    for _ in range(60):  # Power iteration on (GJ twist')' = -q drive twist.
        torque = integrate([d * t for d, t in zip(drive, twist)], step, backward=True)
        bent = integrate([t / (k * 1e-6) for t, k in zip(torque, stiffness)], step)  # N mm2 to N m2.
        pressure = 1 / max(bent)
        twist = [b * pressure for b in bent]
    return math.sqrt(2 * pressure / RHO)


def analyze(spec, folder):
    plane_path = folder / spec["plane"]
    plane = json.loads(plane_path.read_text())
    stations = half_wing(plane, plane_path.parent)
    custom, warnings = spec.get("materials", {}), []
    mass, safety = spec.get("mass_kg", plane["mass_kg"]), spec.get("safety_factor", 1.5)
    step = stations[1]["y"] - stations[0]["y"]
    chords = [s["chord"] for s in stations]
    half_area = integrate(chords, step)[-1]
    chord = integrate([c * c for c in chords], step)[-1] / half_area
    area, span = 2 * half_area * 1e-6, 2 * stations[-1]["y"] / 1000
    factors = load_factors(spec, mass, area, chord / 1000, span)
    shear, moment = loads(stations, mass, factors["design_g"], spec.get("wing_mass_kg", 0), spec.get("wing_points", []))

    skin = spec.get("skin")
    skin_material = material(skin["material"], custom) if skin else None
    spars = [(spar, material(spar["material"], custom), *spar_section(spar)) for spar in spec.get("spars", [])]
    worst = {spar["name"]: None for spar, *_ in spars}
    bare, strained, curvature, twist_stiffness = None, None, [], []
    for s, m in zip(stations, moment):
        here = [item for item in spars if item[0].get("from_mm", 0) - 1e-6 <= s["y"] <= item[0]["to_mm"] + 1e-6]
        spar_ei = sum(mat["E"] * inertia for _, mat, inertia, *_ in here)
        skin_i = skin["thickness_mm"] * s["chord"]**3 * s["shell"]["I"] if skin else 0
        skin_ei = skin_material["E"] * skin_i if skin else 0
        for spar, mat, inertia, fiber, tall, _ in here:
            stress = m * mat["E"] * fiber / spar_ei
            if worst[spar["name"]] is None or stress > worst[spar["name"]]["stress_MPa"]:
                worst[spar["name"]] = {"y_mm": s["y"], "stress_MPa": stress, "strength_MPa": mat["strength"],
                                       "margin": mat["strength"] / (safety * max(stress, 1e-9)) - 1}
        if skin:
            fiber = s["shell"]["fiber"] * s["chord"]
            # Where a spar is bonded in, the skin has to stretch with it, whatever the spar could carry.
            stress = m * skin_material["E"] * fiber / (spar_ei + skin_ei)
            row = {"y_mm": s["y"], "stress_MPa": stress, "strength_MPa": skin_material["strength"],
                   "margin": skin_material["strength"] / (safety * max(stress, 1e-9)) - 1}
            if not here:
                # Compressed curved panel: 0.25 E t / R, a low value that allows for imperfect skins.
                depth = s["shell"]["area"] * 1.45  # Thickness ratio of a typical section from its area.
                radius = s["chord"] / (4 * depth)
                row["strength_MPa"] = min(row["strength_MPa"],
                                          0.25 * skin_material["E"] * skin["thickness_mm"] / radius)
                row["margin"] = row["strength_MPa"] / (safety * max(stress, 1e-9)) - 1
            if here and (strained is None or stress > strained["stress_MPa"]):
                strained = row
            if not here and (bare is None or row["margin"] < bare["margin"]):
                bare = row
        stiffness = spar_ei or skin_ei
        if not stiffness:
            raise SystemExit(f"nothing carries the bending at y = {s['y']:.0f} mm: add a spar there or a skin")
        curvature.append(m / stiffness)
        tube = sum(mat["G"] * polar for _, mat, _, _, _, polar in here)
        closed = skin_material["G"] * 4 * (s["shell"]["area"] * s["chord"]**2)**2 * skin["thickness_mm"] \
            / (s["shell"]["perimeter"] * s["chord"]) if skin else 0
        twist_stiffness.append(tube + closed)
    tip = integrate(integrate(curvature, step), step)[-1]

    for spar, _, _, _, tall, _ in spars:
        end = min(spar["to_mm"], stations[-1]["y"])
        for y in (spar.get("from_mm", 0), end):
            s = min(stations, key=lambda s: abs(s["y"] - y))
            top, bottom = s["depth"](spar.get("x_chord", 0.3))
            room = (top - bottom) * s["chord"] - 2 * (skin["thickness_mm"] if skin else 0)
            if tall > room:
                warnings.append(f"{spar['name']}: {tall:g} mm tall but only {room:.1f} mm of room inside the wing "
                                f"at y = {y:.0f} mm")
    joints = []
    for joint in spec.get("joints", []):
        i = min(range(len(stations)), key=lambda i: abs(stations[i]["y"] - joint["y_mm"]))
        length, holder = joint["length_mm"], material(joint["socket"], custom)
        if "bearing" not in holder:
            raise SystemExit(f"material '{joint['socket']}' needs a \"bearing\" strength to be used as a socket")
        # A stiff rod in a socket: pressure varies linearly along the insertion and balances M and V.
        pressure = (6 * moment[i] / length**2 + 4 * abs(shear[i]) / length) / joint["diameter_mm"]
        joints.append({"name": joint["name"], "y_mm": stations[i]["y"], "moment_Nm": moment[i] / 1000,
                       "pressure_MPa": pressure, "strength_MPa": holder["bearing"],
                       "margin": holder["bearing"] / (safety * max(pressure, 1e-9)) - 1})

    divergence = divergence_speed(stations, twist_stiffness, spec.get("elastic_axis", 0.4), factors["lift_slope"]) \
        if max(twist_stiffness) > 0 else None
    checks = [(name, row) for name, row in worst.items() if row] + [(j["name"], j) for j in joints]
    if bare:
        checks.append(("skin where there is no spar", bare))
    if strained:
        checks.append(("skin over the spar", strained))
    for name, row in checks:
        if row["margin"] < 0:
            warnings.append(f"{name}: fails at y = {row['y_mm']:.0f} mm, margin {row['margin']:+.0%}")
    if spec.get("maneuver_g") and factors["maneuver_g"] < factors["stall_limit_g"]:
        warnings.append(f"full up elevator at top speed can pull {factors['stall_limit_g']:.1f} g, more than the "
                        f"{factors['design_g']:.1f} g designed for: the pilot or the elevator throw must prevent it")
    if tip > 0.1 * stations[-1]["y"]:
        warnings.append(f"the tip bends up {tip:.0f} mm, {tip / stations[-1]['y']:.0%} of the half span")
    if divergence and divergence < 2 * spec["max_speed_m_s"]:
        warnings.append(f"divergence speed {divergence:.0f} m/s is less than twice the top speed: the wing needs more "
                        "torsional stiffness, and flutter is a real risk")
    if skin is None:
        warnings.append("no skin given, so torsional stiffness counts only the spar tubes")
    return {"mass_kg": mass, "safety_factor": safety, **factors, "root_shear_N": shear[0],
            "root_moment_Nm": moment[0] / 1000, "tip_deflection_mm": tip, "divergence_speed_m_s": divergence,
            "checks": [{"name": name, **{k: v for k, v in row.items() if k != "name"}} for name, row in checks],
            "warnings": warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("structure", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = analyze(json.loads(args.structure.read_text()), args.structure.resolve().parent)
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print(f"Design load {result['design_g']:.1f} g (stall limit {result['stall_limit_g']:.1f}, maneuver "
          f"{result['maneuver_g']:.1f}, gust {result['gust_g']:.1f}) at {result['mass_kg']:.3f} kg, "
          f"safety factor {result['safety_factor']:g}")
    print(f"Root shear {result['root_shear_N']:.1f} N, root moment {result['root_moment_Nm']:.2f} N m, "
          f"tip deflection {result['tip_deflection_mm']:.1f} mm")
    print(f"\n{'check':<30}{'y mm':>7}{'load MPa':>10}{'strength':>10}{'margin':>9}")
    for row in result["checks"]:
        print(f"{row['name']:<30}{row['y_mm']:7.0f}{row.get('stress_MPa', row.get('pressure_MPa')):10.1f}"
              f"{row['strength_MPa']:10.1f}{row['margin']:+9.0%}")
    speed = result["divergence_speed_m_s"]
    print(f"\nDivergence speed {'not reached' if speed is None else f'{speed:.0f} m/s'}. Flutter is not calculated.")
    for warning in result["warnings"]:
        print("WARNING: " + warning)


if __name__ == "__main__":
    main()
