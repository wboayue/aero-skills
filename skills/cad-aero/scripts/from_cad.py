#!/usr/bin/env python3
"""Measure an aircraft's STL files and write the input of the aerosandbox skill's stability.py.

    from_cad.py aircraft.json --out analysis/            # writes analysis/plane.json and airfoil files
    from_cad.py aircraft.json --out analysis/ --compare old/plane.json

See examples/aircraft.json for the format. File paths are relative to it. Lengths are in millimeters in the
CAD model's axes; "axes" says which CAD direction is the aircraft's x (aft), y (right) and z (up).
"""
import argparse
import json
import math
import re
import struct
import sys
from pathlib import Path


def read_stl(path):
    if not path.is_file():
        raise SystemExit(f"no such file: {path}")
    data = path.read_bytes()
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        return [tuple(v[i:i + 3] for i in (3, 6, 9)) for v in struct.iter_unpack("<12fH", data[84:])]
    points = [tuple(map(float, m.split()[1:4]))
              for m in re.findall(r"vertex\s+\S+\s+\S+\s+\S+", data.decode("ascii", "replace"))]
    if not points or len(points) % 3:
        raise SystemExit(f"{path} is not a readable STL file")
    return [tuple(points[i:i + 3]) for i in range(0, len(points), 3)]


def axis_map(axes):
    """Function from CAD coordinates to aircraft axes, both in mm."""
    picks = []
    for text in axes:
        match = re.fullmatch(r"([+-]?)([xyz])", text)
        if not match:
            raise SystemExit(f'"axes" entries look like "x" or "-y", not "{text}"')
        picks.append(("xyz".index(match[2]), -1 if match[1] == "-" else 1))
    if len(picks) != 3 or len({index for index, _ in picks}) != 3:
        raise SystemExit('"axes" must use x, y and z once each')
    return lambda point: tuple(sign * point[index] for index, sign in picks)


def cut(triangles, axis, value):
    """Segments where the plane axis = value crosses the mesh, in the other two coordinates."""
    others = [i for i in range(3) if i != axis]
    segments = []
    for triangle in triangles:
        sides = [p[axis] >= value for p in triangle]
        if all(sides) or not any(sides):
            continue
        ends = []
        for i in range(3):
            a, b = triangle[i], triangle[(i + 1) % 3]
            if sides[i] != sides[(i + 1) % 3]:
                t = (value - a[axis]) / (b[axis] - a[axis])
                ends.append(tuple(a[k] + t * (b[k] - a[k]) for k in others))
        segments.append(tuple(ends))
    return segments


def envelope(segments, x):
    """Lowest and highest point at x, so spar holes, ribs and hollow interiors do not matter."""
    heights = []
    for (x1, y1), (x2, y2) in segments:
        if min(x1, x2) <= x <= max(x1, x2):
            heights += [y1, y2] if x1 == x2 else [y1 + (x - x1) / (x2 - x1) * (y2 - y1)]
    return (min(heights), max(heights)) if heights else None


def turn(points, center, angle):
    c, s = math.cos(angle), math.sin(angle)
    return [tuple((c * (x - center[0]) - s * (y - center[1]), s * (x - center[0]) + c * (y - center[1]))
                  for x, y in segment) for segment in points]


def section(segments, count=61):
    """Leading edge, chord, twist (nose up, degrees) and unit-chord airfoil of one cut."""
    points = [p for segment in segments for p in segment]
    angle, back = 0.0, None
    for _ in range(3):  # The blunt trailing edge is square to the chord, whose angle it helps find.
        c, s = math.cos(angle), math.sin(angle)
        along = [(c * x - s * y, s * x + c * y) for x, y in points]
        last = max(x for x, _ in along)
        size = last - min(x for x, _ in along)
        rear = [y for x, y in along if x > last - 0.002 * size]
        middle = (max(rear) + min(rear)) / 2
        back = c * last + s * middle, -s * last + c * middle
        front = max(points, key=lambda p: math.dist(p, back))
        angle = math.atan2(-(back[1] - front[1]), back[0] - front[0])
    chord = math.dist(front, back)
    flat = turn(segments, front, angle)
    low, high = [], []
    for i in range(count):
        x = (1 - math.cos(math.pi * i / (count - 1))) / 2
        found = envelope(flat, min(max(x, 0.0002), 0.9995) * chord)
        if found:
            low.append((x, found[0] / chord))
            high.append((x, found[1] / chord))
    low[0] = high[0] = (0.0, 0.0)
    return {"le": front, "chord": chord, "twist_deg": math.degrees(angle),
            "airfoil": high[::-1] + low[1:], "upper": high, "lower": low}


def thickness(cut_section):
    return max(h[1] - l[1] for h, l in zip(cut_section["upper"], cut_section["lower"]))


def camber(cut_section):
    middle = [(h[1] + l[1]) / 2 for h, l in zip(cut_section["upper"], cut_section["lower"])]
    return max(middle, key=abs)


def simplify(stations, tolerance, keep):
    """Drop stations that straight lines between their neighbors already describe."""
    def values(s):
        return s["le"][0], s["le"][1], s["chord"], math.radians(s["twist_deg"]) * s["chord"]

    def split(first, last):
        a, b = stations[first], stations[last]
        worst, where = 0.0, None
        for i in range(first + 1, last):
            t = (stations[i]["at"] - a["at"]) / (b["at"] - a["at"])
            off = max(abs(v - (p + t * (q - p))) for v, p, q in zip(values(stations[i]), values(a), values(b)))
            if stations[i]["at"] in keep:
                off += 1e9
            if off > worst:
                worst, where = off, i
        if where is None or worst <= tolerance:
            return [first]
        return split(first, where) + split(where, last)

    return [stations[i] for i in split(0, len(stations) - 1) + [len(stations) - 1]]


def extend(end, inner, at):
    """Move an end station to the true end of the surface, along the line from its neighbor."""
    t = (at - inner["at"]) / (end["at"] - inner["at"])
    end["le"] = tuple(a + t * (b - a) for a, b in zip(inner["le"], end["le"]))
    for key in ("chord", "twist_deg"):
        end[key] = inner[key] + t * (end[key] - inner[key])
    end["at"] = at


def measure_surface(spec, triangles, warn):
    """Sections of a wing, tail or fin from root to tip, in mm and aircraft axes."""
    name, axis = spec["name"], "xyz".index(spec.get("span_axis", "y"))
    symmetric = spec.get("symmetric", axis == 1)
    values = [p[axis] for t in triangles for p in t]
    if axis == 1 and symmetric and max(values) <= 1e-6 * max(1, -min(values)):  # A left half.
        triangles = [tuple((x, -y, z) for x, y, z in t) for t in triangles]
        values = [-v for v in values]
    low, high = min(values), max(values)
    if axis == 1 and symmetric:
        if low > 0.02 * high:
            warn(f"{name}: starts {low:.1f} mm from the centerline; extend it to y = 0, or the wing has a gap")
        low = max(low, 0.0)
    span, ends = high - low, (low, high)
    inset = max(0.001 * span, 0.02)
    low, high = low + inset, high - inset
    controls = spec.get("pitch_control")
    forced = list(spec.get("stations_mm", []))
    if controls:
        forced += [controls["from_mm"], controls["to_mm"]]
        if not low - 2 * inset <= controls["from_mm"] < controls["to_mm"] <= high + 2 * inset:
            raise SystemExit(f"{name}: the pitch_control runs outside the surface ({low:.1f} to {high:.1f} mm)")
    forced = sorted({min(max(f, low), high) for f in forced})
    stations = []
    for at in sorted({low + (high - low) * i / 40 for i in range(41)} | set(forced)):
        segments = cut(triangles, axis, at)
        if not segments:
            warn(f"{name}: nothing at {at:.1f} mm along the span")
            continue
        stations.append({"at": at, **section(segments)})
    if len(stations) < 2:
        raise SystemExit(f"{name}: could not cut sections from the mesh")
    full = max(s["chord"] for s in stations)
    rounded_tip = False
    while len(stations) > 2 and stations[-1]["chord"] < 0.2 * full:
        rounded_tip = True
        stations.pop()
    kept = simplify(stations, max(0.5, 0.004 * full), set(forced))
    extend(kept[0], kept[1], ends[0])
    if not rounded_tip:
        extend(kept[-1], kept[-2], ends[1])
    if len(kept) > 12:
        warn(f"{name}: needed {len(kept)} sections; a smooth outline is expected, so check for holes or extra parts")

    backward = sum(1 for s in kept if s["upper"][3][1] - s["lower"][3][1] < s["upper"][-4][1] - s["lower"][-4][1])
    if backward > len(kept) / 2:
        warn(f"{name}: sections are thicker at the back than at the front; x must point aft, so check \"axes\"")
    if axis == 1:
        if sum(camber(s) for s in kept) / len(kept) < -0.003:
            warn(f"{name}: camber is negative; the airfoil may be upside down (normal only for some tails)")
        slope = math.degrees(math.atan2(abs(kept[-1]["le"][1] - kept[0]["le"][1]), kept[-1]["at"] - kept[0]["at"]))
        if slope > 15:
            warn(f"{name}: dihedral is {slope:.0f} deg, so sections cut along the flight direction look too thick")
    for s in kept:
        if not 0.02 < thickness(s) < 0.35:
            warn(f"{name}: section at {s['at']:.1f} mm is {thickness(s):.0%} thick; is the STL the outer skin?")
    return kept, symmetric, axis


def measure_body(triangles, count=12):
    xs = [p[0] for t in triangles for p in t]
    low, high = min(xs), max(xs)
    result = []
    for i in range(count):
        x = low + (high - low) * (0.002 + 0.996 * (1 - math.cos(math.pi * i / (count - 1))) / 2)
        points = [p for segment in cut(triangles, 0, x) for p in segment]
        if points:
            (y1, y2), (z1, z2) = ((min(c), max(c)) for c in zip(*points))
            result.append({"x": x, "y": (y1 + y2) / 2, "z": (z1 + z2) / 2, "width": y2 - y1, "height": z2 - z1})
    return result


def total_mass(spec, folder, to_aircraft, warn):
    """[(name, grams, x in mm)] from listed parts and the print-airframe skill's JSON output."""
    rows = []
    for item in spec.get("masses", []):
        if "printed" in item:
            printed = json.loads((folder / item["printed"]).read_text())
            copies = 2 if item.get("mirrored") else 1
            for part in printed["parts"]:
                rows.append((part["part"] + (" x2" if copies == 2 else ""), part["mass_g"] * copies,
                             to_aircraft(part["cg_mm"])[0]))
                for warning in part["warnings"]:
                    warn(f"{part['part']}: {warning}")
        else:
            rows.append((item["name"], item["g"], item["x_mm"]))
    return rows


def rounded(values, digits=5):
    return [round(v, digits) for v in values]


def build(spec, folder, out, warn):
    to_aircraft = axis_map(spec.get("axes", ["x", "y", "z"]))

    def load(name):
        return [tuple(to_aircraft(p) for p in t) for t in read_stl(folder / name)]

    plane = {"name": spec["name"], "surfaces": [], "bodies": [], "speeds_m_s": spec["speeds_m_s"]}
    for surface in spec["surfaces"]:
        kept, symmetric, axis = measure_surface(surface, load(surface["stl"]), warn)
        control, sections = surface.get("pitch_control"), []
        for number, s in enumerate(kept):
            file = re.sub(r"[^a-z0-9]+", "-", surface["name"].lower()).strip("-") + f"-{number}.dat"
            (out / file).write_text(f"{surface['name']} {number}\n" + "".join(
                f"{x:.6f} {y:.6f}\n" for x, y in s["airfoil"]))
            x, other = s["le"]
            le = (x, s["at"], other) if axis == 1 else (x, other, s["at"])
            row = {"le": rounded(v / 1000 for v in le), "chord": round(s["chord"] / 1000, 5), "airfoil": file}
            if axis == 1:
                row["twist_deg"] = round(s["twist_deg"], 2)
            if control and control["from_mm"] - 0.5 <= s["at"] + 1e-6 < control["to_mm"] - 0.5 and number < len(kept) - 1:
                row["pitch_control"] = control["hinge"]
            sections.append(row)
        plane["surfaces"].append({"name": surface["name"], "symmetric": symmetric, "sections": sections})
    for body in spec.get("bodies", []):
        plane["bodies"].append({"name": body["name"], "sections": [
            {key: round(value / 1000, 5) for key, value in s.items()} for s in measure_body(load(body["stl"]))]})
    if "pitch_travel_deg" in spec:
        plane["pitch_travel_deg"] = spec["pitch_travel_deg"]
    rows = total_mass(spec, folder, to_aircraft, warn)
    if rows:
        grams = sum(g for _, g, _ in rows)
        plane["mass_kg"] = round(grams / 1000, 5)
        plane["cg_x_m"] = round(sum(g * x for _, g, x in rows) / grams / 1000, 5)
    else:
        raise SystemExit('"masses" is empty: list the parts, or one entry with the target mass and CG')
    return plane, rows


def wing_numbers(plane):
    """Area, span, mean chord and its leading edge for the main wing, in m."""
    main = plane["surfaces"][0]
    sides = 2 if main.get("symmetric", True) else 1
    area = chord2 = edge = 0.0
    for a, b in zip(main["sections"], main["sections"][1:]):
        width = math.dist(a["le"][1:], b["le"][1:])
        p, q, x, w = a["chord"], b["chord"], a["le"][0], b["le"][0]
        area += width * (p + q) / 2
        chord2 += width * (p * p + p * q + q * q) / 3
        edge += width * (x * (2 * p + q) + w * (p + 2 * q)) / 6
    span = sides * max(abs(s["le"][1]) for s in main["sections"])
    return {"wing area m2": sides * area, "span m": span, "mean chord m": chord2 / area,
            "mean chord leading edge x m": edge / area}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("aircraft", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="folder for plane.json and airfoil files")
    parser.add_argument("--compare", type=Path, help="an earlier plane.json, to see what moved")
    args = parser.parse_args()
    spec = json.loads(args.aircraft.read_text())
    old = json.loads(args.compare.read_text()) if args.compare else None
    args.out.mkdir(parents=True, exist_ok=True)
    warnings = []
    plane, rows = build(spec, args.aircraft.resolve().parent, args.out, warnings.append)
    (args.out / "plane.json").write_text(json.dumps(plane, indent=2) + "\n")

    for surface in plane["surfaces"]:
        print(f"{surface['name']}\n{'le x':>9}{'le y':>9}{'le z':>9}{'chord':>9}{'twist':>8}{'thick':>8}   m, degrees")
        for s in surface["sections"]:
            points = [tuple(map(float, line.split())) for line in (args.out / s["airfoil"]).read_text().splitlines()[1:]]
            half = len(points) // 2
            thick = max(a[1] - b[1] for a, b in zip(points[half::-1], points[half:]))
            print("".join(f"{v:9.4f}" for v in s["le"]) + f"{s['chord']:9.4f}{s.get('twist_deg', 0):8.2f}{thick:8.1%}"
                  + (f"   control, hinge at {s['pitch_control']:g}" if "pitch_control" in s else ""))
    print(f"\n{'mass':<28}{'g':>9}{'x mm':>9}")
    for name, grams, x in sorted(rows, key=lambda row: -row[1]):
        print(f"{name:<28}{grams:9.1f}{x:9.1f}")
    print(f"{'total':<28}{plane['mass_kg'] * 1000:9.1f}{plane['cg_x_m'] * 1000:9.1f}\n")
    numbers = {**wing_numbers(plane), "mass kg": plane["mass_kg"], "CG x m": plane["cg_x_m"]}
    before = {**wing_numbers(old), "mass kg": old["mass_kg"], "CG x m": old["cg_x_m"]} if old else {}
    for key, value in numbers.items():
        print(f"{key:<30}{value:9.4f}" + (f"   was {before[key]:.4f} ({value - before[key]:+.4f})" if old else ""))
    print(f"\nwrote {args.out / 'plane.json'}")
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)


if __name__ == "__main__":
    main()
