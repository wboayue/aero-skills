#!/usr/bin/env python3
"""Static thrust, current, endurance, top speed and climb of an electric aircraft.

    power.py powertrain.json
    power.py powertrain.json --json          # for comparing variants

See examples/powertrain.json for the format. Every result is a range: "low" is pessimistic (derated motor, more
speed controller loss, more drag), "high" is optimistic. A "reading" from a wattmeter narrows the motor's part of it.
"""
import argparse
import json
import math
import re
from pathlib import Path

RHO, G, SOUND = 1.225, 9.80665, 340.0
# From bench tables of five T-Motor AT2321 and AT2814 motors, 19 motor, prop and voltage combinations. Real motors
# turned 2-18% slower than their nameplate Kv and resistance predict, and these values bracket nearly all of them.
KV_FACTOR, RESISTANCE_FACTOR = 0.94, 2.5
# Share of battery power that reaches the motor at part throttle. Fitted to the same tables with the motor values
# above, so it does not count the resistance twice.
ESC_EFFICIENCY = {"low": 0.90, "high": 1.0}
CASES = ("low", "high")


def between(points, x):
    """Linear interpolation in sorted rows [x, a, b, ...]. Past the ends it holds the end value."""
    if x <= points[0][0]:
        return points[0][1:]
    for left, right in zip(points, points[1:]):
        if x <= right[0]:
            f = (x - left[0]) / (right[0] - left[0])
            return [a + f * (b - a) for a, b in zip(left[1:], right[1:])]
    return points[-1][1:]


def merge(rows):
    """Sorted rows, averaging those that share an x."""
    groups = {}
    for row in rows:
        groups.setdefault(row[0], []).append(row[1:])
    return [[x, *(sum(column) / len(column) for column in zip(*groups[x]))] for x in sorted(groups)]


def read_uiuc(path):
    """A UIUC propeller database file: ("static", rows) or (rpm, rows). The RPM is the end of the file's name."""
    lines = [line.split() for line in path.read_text().splitlines() if line.strip()]
    header = lines[0][0].upper() if lines else ""
    if header not in ("RPM", "J"):
        raise SystemExit(f"{path}: not a UIUC static (RPM CT CP) or wind tunnel (J CT CP eta) file")
    rows = [[float(value) for value in line[:3]] for line in lines[1:]]
    if header == "RPM":
        return "static", rows
    rpm = re.search(r"_(\d+)$", path.stem)
    if not rpm:
        raise SystemExit(f"{path}: the name must end in the RPM, as in apce_11x5.5_kt0471_6002.txt")
    return float(rpm[1]), rows


class Prop:
    """Thrust and power coefficients against advance ratio J = speed / (rev/s x diameter), at several RPM."""

    def __init__(self, spec, folder):
        self.diameter = spec["diameter_in"] * 0.0254
        static, runs = list(spec.get("static", [])), [(run["rpm"], run["rows"]) for run in spec.get("runs", [])]
        for name in spec.get("files", []):
            if not (folder / name).is_file():
                raise SystemExit(f"no such prop file: {folder / name}")
            rpm, rows = read_uiuc(folder / name)
            if rpm == "static":
                static += rows
            else:
                runs.append((rpm, rows))
        if not static and not runs:
            raise SystemExit("the prop needs data: \"files\", or \"static\" and \"runs\" rows")
        self.static = merge(static)
        # Wind tunnel runs at nearly the same RPM cover different speeds, so join them.
        joined = []
        for rpm, rows in sorted(runs, key=lambda run: run[0]):
            if joined and rpm < 1.03 * joined[-1][0]:
                joined[-1][1].extend(rows)
            else:
                joined.append((rpm, list(rows)))
        self.runs = []
        for rpm, rows in joined:
            if self.static and min(row[0] for row in rows) > 0:
                rows.append([0.0, *between(self.static, rpm)])
            self.runs.append((rpm, merge(rows)))
        measured = [row[0] for row in self.static] + [rpm for rpm, _ in self.runs]
        self.rpm_range = min(measured), max(measured)

    def coefficients(self, rpm, speed):
        j = speed / (rpm / 60 * self.diameter)
        if j == 0 and self.static:
            return between(self.static, rpm)
        return between([[run_rpm, *self.at_ratio(rows, j)] for run_rpm, rows in self.runs], rpm)

    @staticmethod
    def at_ratio(rows, j):
        if j > rows[-1][0] and len(rows) > 1:  # Continue the last slope: thrust keeps falling and turns negative.
            (x0, *a), (x1, *b) = rows[-2:]
            thrust, power = (q + (q - p) * (j - x1) / (x1 - x0) for p, q in zip(a, b))
            return [thrust, max(power, 0.0)]
        return between(rows, j)

    def loads(self, rpm, speed):
        """Thrust in N and torque in N m."""
        thrust, power = self.coefficients(rpm, speed)
        n = rpm / 60
        return thrust * RHO * n**2 * self.diameter**4, power * RHO * n**2 * self.diameter**5 / (2 * math.pi)

    def outside(self, rpm, speed):
        """What lies outside the measured data, or None."""
        low, high = self.rpm_range
        if not 0.9 * low <= rpm <= 1.1 * high:
            return f"{rpm:.0f} RPM is outside the prop data ({low:.0f}-{high:.0f})"
        j = speed / (rpm / 60 * self.diameter)
        if speed and j > max(rows[-1][0] for _, rows in self.runs):
            return f"advance ratio {j:.2f} is past the prop data"
        return None


def torque_constant(kv):
    return 60 / (2 * math.pi * kv)


def motors(spec):
    """Kv, resistance and no-load current in each case."""
    kv, resistance, idle = spec["kv"], spec["resistance_ohm"], spec["no_load_a"]
    reading = spec.get("reading")
    if not reading:
        return {"low": (KV_FACTOR * kv, RESISTANCE_FACTOR * resistance, idle), "high": (kv, resistance, idle)}
    # One full-throttle reading cannot give both, so hold Kv and put the rest of the shortfall into the resistance.
    solved = (reading["volts"] - reading["rpm"] / (KV_FACTOR * kv)) / reading["amps"]
    if solved <= 0:
        raise SystemExit(f"the reading does not fit a {kv:g} Kv motor: {reading['rpm']:g} RPM is too fast for "
                         f"{reading['volts']:g} V. Check the Kv, the RPM's blade count, and that volts are under load")
    return dict.fromkeys(CASES, (KV_FACTOR * kv, solved, idle))


def solve_rising(function, low, high):
    """Where a rising function crosses zero."""
    for _ in range(60):
        middle = (low + high) / 2
        if function(middle) < 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def full_throttle(prop, motor, count, volts, pack_resistance, speed):
    """One motor at full throttle; the pack sags with the current of all of them."""
    kv, resistance, idle = motor
    total = resistance + count * pack_resistance

    def current(rpm):
        return (volts - rpm / kv) / total

    rpm = solve_rising(lambda r: prop.loads(r, speed)[1] - (current(r) - idle) * torque_constant(kv), 1.0, volts * kv)
    thrust, torque = prop.loads(rpm, speed)
    amps = current(rpm)
    return {"rpm": rpm, "amps": amps, "pack_amps": count * amps, "thrust_N": count * thrust,
            "pack_volts": volts - count * amps * pack_resistance, "torque_Nm": torque}


def cruise(prop, motor, count, volts, pack_resistance, speed, drag, efficiency, other_watts):
    """Throttle and battery load where thrust equals drag, or None if there is not enough thrust."""
    kv, resistance, idle = motor
    need = drag / count
    top = volts * kv
    if prop.loads(top, speed)[0] < need:
        return None
    rpm = solve_rising(lambda r: prop.loads(r, speed)[0] - need, 1.0, top)
    torque = max(prop.loads(rpm, speed)[1], 0.0)
    amps = torque / torque_constant(kv) + idle
    motor_volts = rpm / kv + amps * resistance
    watts = count * motor_volts * amps / efficiency + other_watts
    # Battery current from volts x I - R x I^2 = watts.
    root = volts**2 - 4 * pack_resistance * watts
    if root < 0:
        return None
    pack_amps = 2 * watts / (volts + math.sqrt(root))
    duty = motor_volts / (volts - pack_amps * pack_resistance)
    if duty > 1:
        return None
    return {"rpm": rpm, "duty": duty, "motor_amps": amps, "pack_amps": pack_amps, "pack_watts": watts,
            "prop_efficiency": need * speed / max(torque * rpm * 2 * math.pi / 60, 1e-9)}


def drag_curve(points):
    """Drag in N at any speed, from [[speed, drag], ...]. Each interval is fitted as a v^2 + b / v^2."""
    points = sorted(points)

    def drag(speed):
        i = next((i for i in range(1, len(points)) if speed <= points[i][0]), len(points) - 1)
        (v0, d0), (v1, d1) = points[i - 1:i + 1]
        a = (d1 * v1**2 - d0 * v0**2) / (v1**4 - v0**4)
        return a * speed**2 + (d0 - a * v0**2) * v0**2 / speed**2
    return drag


def airframe(spec, folder):
    """Mass and, for each case, drag points with the extra drag area added."""
    mass, rows = spec.get("mass_kg"), spec.get("drag", [])
    if "stability" in spec:
        path = folder / spec["stability"]
        if not path.is_file():
            raise SystemExit(f"no such file: {path}. Make it with the aerosandbox skill's stability.py --json")
        result = json.loads(path.read_text())
        if mass is not None and abs(mass / result["mass_kg"] - 1) > 0.02:
            raise SystemExit(f"mass_kg is {mass:g} but the drag was calculated at {result['mass_kg']:g}: rerun "
                             "stability.py with --mass")
        mass = result["mass_kg"]
        rows = [[p["speed_m_s"], *p["clean_drag_N"]] for p in result["trim"] if p.get("clean_drag_N")]
    if mass is None:
        raise SystemExit("the file needs mass_kg, or a \"stability\" file")
    if rows and len({row[0] for row in rows}) < 2:
        raise SystemExit("drag is needed at two or more speeds")
    least, most = spec.get("extra_drag_area_m2", [0, 0])
    pressure = 0.5 * RHO
    return mass, {"low": [[v, high + most * pressure * v**2] for v, _, high in rows],
                  "high": [[v, low + least * pressure * v**2] for v, low, _ in rows]} if rows else None


def analyze(spec, folder):
    warnings = []
    motor_spec, battery = spec["motor"], spec["battery"]
    prop, motor = Prop(spec["prop"], folder), motors(motor_spec)
    count = motor_spec.get("count", 1)
    mass, drags = airframe(spec, folder)
    cells, capacity = battery["cells"], battery["capacity_ah"]
    full, average = cells * battery.get("full_cell_v", 4.2), cells * battery.get("average_cell_v", 3.7)
    sag = battery.get("resistance_ohm")
    if sag is None:
        sag = cells * 0.012 / capacity
        warnings.append(f"battery resistance assumed {1000 * sag:.0f} mOhm for the pack; measure it with a charger")
    usable, other = battery.get("usable", 0.8), spec.get("other_watts", 0)

    flagged = {}

    def note(rpm, speed, where):
        found = prop.outside(rpm, speed)
        if found:
            flagged.setdefault(where, found)

    result = {"mass_kg": mass, "pack_resistance_ohm": sag, "motor": {
        case: dict(zip(("kv", "resistance_ohm", "no_load_a"), motor[case])) for case in CASES}}
    reading = motor_spec.get("reading")
    if reading:
        # The reading also shows the real torque, so it can check the prop data.
        kv, _, idle = motor["low"]
        ratio = (reading["amps"] - idle) * torque_constant(kv) / prop.loads(reading["rpm"], 0)[1]
        result["reading_torque_over_prop_data"] = ratio
        if abs(ratio - 1) > 0.15:
            warnings.append(f"the reading's torque is {ratio:.2f} times what the prop data gives: different prop, "
                            "bad data, or a wrong Kv")
    else:
        warnings.append("no wattmeter reading, so the motor is a wide guess between its nameplate and a derated one")

    result["static"] = {case: full_throttle(prop, motor[case], count, full, sag, 0) for case in CASES}
    for case, row in result["static"].items():
        row["thrust_to_weight"] = row["thrust_N"] / (mass * G)
        note(row["rpm"], 0, "static thrust")
    highest = [result["static"][case] | {"speed": 0} for case in CASES]

    can_fly = drags and prop.runs
    if drags and not prop.runs:
        warnings.append("only static prop data, so flight was skipped: thrust falls with speed")
    elif not drags:
        warnings.append("no drag, so flight was skipped")
    if can_fly:
        if "extra_drag_area_m2" not in spec:
            warnings.append("clean drag only: add extra_drag_area_m2 for gear, mounts, gaps and cooling")
        curve = {case: drag_curve(drags[case]) for case in CASES}
        speeds = sorted(v for v, _ in drags["low"])

        def fly(case, speed):
            return cruise(prop, motor[case], count, average, sag, speed, curve[case](speed), ESC_EFFICIENCY[case], other)

        def minutes(point):
            return 60 * usable * capacity / point["pack_amps"]

        def spare(case, speed):
            at_full = full_throttle(prop, motor[case], count, average, sag, speed)
            return at_full["thrust_N"] - curve[case](speed), at_full

        result["flight"] = []
        for speed in speeds:
            row = {"speed_m_s": speed}
            for case in CASES:
                extra, _ = spare(case, speed)
                point = fly(case, speed)
                row[case] = {"drag_N": curve[case](speed), "climb_m_s": extra * speed / (mass * G), "level": point}
                if point:
                    point["endurance_min"] = minutes(point)
                    note(point["rpm"], speed, f"level flight at {speed:g} m/s")
                else:
                    warnings.append(f"{speed:g} m/s: cannot hold level flight in the {case} case")
                fresh = full_throttle(prop, motor[case], count, full, sag, speed)
                highest.append(fresh | {"speed": speed})
            result["flight"].append(row)

        for case in CASES:
            steps = int((speeds[-1] - speeds[0]) / 0.25)
            points = [(v, fly(case, v)) for v in [speeds[0] + 0.25 * i for i in range(steps + 1)]]
            points = [(v, p) for v, p in points if p]
            best = {}
            if points:
                v, p = min(points, key=lambda item: item[1]["pack_amps"])
                best["endurance"] = {"speed_m_s": v, "minutes": minutes(p)}
                v, p = min(points, key=lambda item: item[1]["pack_amps"] / item[0])
                best["range"] = {"speed_m_s": v, "km": minutes(p) * 60 * v / 1000}
            # The fastest speed with thrust to spare, looking past the fastest drag point.
            fastest, v = None, speeds[0]
            while v < 3 * speeds[-1]:
                if spare(case, v)[0] >= 0:
                    fastest = v
                elif fastest is not None:
                    break
                v += 0.25
            best["top_speed_m_s"] = fastest
            if fastest:
                note(spare(case, fastest)[1]["rpm"], fastest, f"top speed ({case})")
                if fastest > 1.1 * speeds[-1]:
                    warnings.append(f"top speed ({case}) is past the fastest drag point, {speeds[-1]:g} m/s: add faster "
                                    "speeds and rerun")
            result.setdefault("best", {})[case] = best

    for where, found in flagged.items():
        warnings.append(f"{where}: {found}")

    def limit(name, value, maximum, unit):
        if maximum and value > maximum:
            warnings.append(f"{name} reaches {value:.0f} {unit}, over its {maximum:.0f} {unit} limit")

    amps = max(row["amps"] for row in highest)
    limit("motor current", amps, motor_spec.get("max_a"), "A")
    limit("speed controller current", amps, spec.get("esc", {}).get("max_a"), "A")
    limit("battery current", max(row["pack_amps"] for row in highest), battery.get("max_c", 0) * capacity, "A")
    limit("prop speed", max(row["rpm"] for row in highest), spec["prop"].get("max_rpm"), "RPM")
    tip = max(math.hypot(row["rpm"] / 60 * math.pi * prop.diameter, row["speed"]) for row in highest) / SOUND
    result["highest_tip_mach"] = tip
    if tip > 0.65:
        warnings.append(f"prop tips reach Mach {tip:.2f}: noisy, and the prop data may no longer apply")
    for name, holder in (("motor", motor_spec), ("speed controller", spec.get("esc", {}))):
        if not holder.get("max_a"):
            warnings.append(f"no max_a for the {name}, so its current was not checked")
    if not battery.get("max_c"):
        warnings.append("no max_c for the battery, so its current was not checked")
    return result | {"warnings": warnings}


def report(result):
    def pair(low, high, digits=1):
        return " - ".join("none" if x is None else f"{x:.{digits}f}" for x in (low, high))

    low, high = (result["static"][case] for case in CASES)
    print(f"Mass {result['mass_kg']:.3f} kg. Ranges run from the pessimistic case to the optimistic one.\n")
    print("Full throttle, standing still, fresh battery")
    print(f"  thrust {pair(low['thrust_N'], high['thrust_N'])} N, "
          f"{pair(low['thrust_to_weight'], high['thrust_to_weight'], 2)} of weight")
    print(f"  {pair(low['rpm'], high['rpm'], 0)} RPM, {pair(low['amps'], high['amps'])} A per motor, "
          f"{pair(low['pack_volts'], high['pack_volts'])} V under load")
    if "flight" in result:
        print("\nLevel flight, average battery voltage")
        print(f"{'m/s':>6}{'drag N':>14}{'duty':>14}{'battery W':>16}{'minutes':>14}{'climb m/s':>14}")
        for row in result["flight"]:
            def level(key):
                return [row[case]["level"][key] if row[case]["level"] else None for case in CASES]
            print(f"{row['speed_m_s']:6.1f}{pair(row['low']['drag_N'], row['high']['drag_N'], 2):>14}"
                  f"{pair(*level('duty'), 2):>14}{pair(*level('pack_watts'), 0):>16}"
                  f"{pair(*level('endurance_min'), 0):>14}"
                  f"{pair(row['low']['climb_m_s'], row['high']['climb_m_s']):>14}")
        best = [result["best"][case] for case in CASES]
        print(f"\nTop speed {pair(*(b['top_speed_m_s'] for b in best))} m/s")
        for key, unit in (("endurance", "minutes"), ("range", "km")):
            if all(key in b for b in best):
                print(f"Best {key} {pair(*(b[key][unit] for b in best))} {unit}, "
                      f"at {pair(*(b[key]['speed_m_s'] for b in best))} m/s")
    print()
    for warning in result["warnings"]:
        print("WARNING: " + warning)
    print("\nStill air, steady flight. Not modeled: takeoff, climbs and maneuvers in the endurance, prop wash drag,"
          "\nmotor heating, cold batteries. Duty is the share of battery voltage, not the throttle stick.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("powertrain", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = analyze(json.loads(args.powertrain.read_text()), args.powertrain.resolve().parent)
    print(json.dumps(result, indent=2)) if args.json else report(result)


if __name__ == "__main__":
    main()
