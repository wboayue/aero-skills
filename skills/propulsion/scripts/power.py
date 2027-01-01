#!/usr/bin/env python3
"""Static thrust, current, endurance, top speed and climb of an electric aircraft.

    power.py powertrain.json
    power.py powertrain.json --compare props/*.json --sort range    # the same aircraft with other propellers
    power.py powertrain.json --json

See examples/powertrain.json for the format. Every result is a range: "low" is pessimistic (derated motor, more
speed controller loss, more drag), "high" is optimistic. A "reading" from a wattmeter narrows the motor's part of it.
"""
import argparse
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

RHO, G, SOUND = 1.225, 9.80665, 340.0
# From bench tables of five T-Motor AT2321 and AT2814 motors, 19 motor, prop and voltage combinations. Real motors
# turned 2-18% slower than their nameplate Kv and resistance predict, and these values bracket nearly all of them.
KV_FACTOR, RESISTANCE_FACTOR = 0.94, 2.5
# Share of battery power that reaches the motor at part throttle. Fitted to the same tables with the motor values
# above, so it does not count the resistance twice.
ESC_EFFICIENCY = {"low": 0.90, "high": 1.0}
CASES = ("low", "high")
LOUD_TIPS = 0.65  # Mach number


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
    try:
        rows = [[float(line[i]) for i in range(3)] for line in lines[1:]]
    except (IndexError, ValueError):
        raise SystemExit(f"{path}: every row needs three numbers")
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

    def coefficients(self, rpm, speed):
        j = speed / (rpm / 60 * self.diameter)
        if j == 0 and self.static:
            return between(self.static, rpm)
        return between([[run_rpm, *self.at_ratio(rows, j)] for run_rpm, rows in self.runs], rpm)

    @staticmethod
    def at_ratio(rows, j):
        last = rows[-1]
        if j > last[0] and len(rows) > 1:
            # Continue the last slope: thrust keeps falling and turns negative. Points closer than 0.05 apart, as from
            # repeated runs, would give a wild slope.
            first = next((row for row in reversed(rows) if row[0] <= last[0] - 0.05), rows[0])
            thrust, power = ((q - p) / (last[0] - first[0]) for p, q in zip(first[1:], last[1:]))
            past = j - last[0]
            return [last[1] + min(thrust, 0.0) * past, max(last[2] + power * past, 0.0)]
        return between(rows, j)

    def loads(self, rpm, speed):
        """Thrust in N and torque in N m."""
        thrust, power = self.coefficients(rpm, speed)
        n = rpm / 60
        return thrust * RHO * n**2 * self.diameter**4, power * RHO * n**2 * self.diameter**5 / (2 * math.pi)

    def outside(self, rpm, speed):
        """How far outside the measured data this is, as (ratio, text), or None. Up to 10% in RPM is let through."""
        measured = [row[0] for row in self.static] if speed == 0 and self.static else [run for run, _ in self.runs]
        low, high = min(measured), max(measured)
        if not 0.9 * low <= rpm <= 1.1 * high:
            kind = "static" if speed == 0 else "wind tunnel"
            return max(rpm / high, low / rpm), f"{rpm:.0f} RPM is outside the {kind} prop data ({low:.0f}-{high:.0f})"
        if speed:
            j = speed / (rpm / 60 * self.diameter)
            # Only the runs on either side of this RPM are used.
            below = [rows for run, rows in self.runs if run <= rpm][-1:]
            above = [rows for run, rows in self.runs if run >= rpm][:1]
            end = min(rows[-1][0] for rows in below + above)
            if j > end:
                return j / end, f"advance ratio {j:.2f} is past the prop data near {rpm:.0f} RPM, which ends at {end:.2f}"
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
    volts, amps, rpm = (reading[key] for key in ("volts", "amps", "rpm"))
    solved_kv, solved = KV_FACTOR * kv, (volts - rpm / (KV_FACTOR * kv)) / amps
    if solved < resistance:  # Better than that: the motor is near its nameplate, so hold the resistance instead.
        solved_kv, solved = rpm / max(volts - amps * resistance, 1e-9), resistance
        if solved_kv > 1.1 * kv:
            raise SystemExit(f"the reading does not fit a {kv:g} Kv motor: {rpm:g} RPM is too fast for {volts:g} V. "
                             "Check the Kv, the RPM's blade count, and that volts are under load")
    return dict.fromkeys(CASES, (solved_kv, solved, idle))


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
        fitted = a * speed**2 + (d0 - a * v0**2) * v0**2 / speed**2
        return max(fitted, d1) if speed > points[-1][0] else fitted  # Past the points it never falls.
    return drag


def airframe(spec, folder):
    """Mass, drag points for each case with the extra drag area added, and warnings."""
    mass, rows, warnings = spec.get("mass_kg"), spec.get("drag", []), []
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
        missing = [f"{p['speed_m_s']:g}" for p in result["trim"] if not p.get("clean_drag_N")]
        if missing:
            warnings.append(f"the stability file has no drag at {', '.join(missing)} m/s, so those speeds were left out")
    if mass is None:
        raise SystemExit("the file needs mass_kg, or a \"stability\" file")
    if not rows:
        return mass, None, warnings + ["no drag, so flight was skipped"]
    speeds = {row[0] for row in rows}
    if len(speeds) < max(2, len(rows)) or min(speeds) <= 0:
        raise SystemExit("drag is needed at two or more different speeds above zero, one row each")
    extra = spec.get("extra_drag_area_m2")
    if extra is None:
        extra = [0, 0]
        warnings.append("clean drag only: add extra_drag_area_m2 for gear, mounts, gaps and cooling")
    elif not isinstance(extra, list) or len(extra) != 2:
        raise SystemExit("extra_drag_area_m2 must be [low, high]")
    pressure = 0.5 * RHO
    return mass, {"low": [[v, high + extra[1] * pressure * v**2] for v, _, high in rows],
                  "high": [[v, low + extra[0] * pressure * v**2] for v, low, _ in rows]}, warnings


@dataclass
class Powertrain:
    """The motors, prop and battery, in both cases."""
    prop: Prop
    motor: dict
    count: int
    full_volts: float
    average_volts: float
    pack_resistance: float
    usable_ah: float
    other_watts: float

    def most(self, case, speed, fresh=False):
        """Full throttle, on a fresh or an average battery."""
        volts = self.full_volts if fresh else self.average_volts
        return full_throttle(self.prop, self.motor[case], self.count, volts, self.pack_resistance, speed)

    def level(self, case, speed, drag):
        """Steady flight on an average battery, or None."""
        point = cruise(self.prop, self.motor[case], self.count, self.average_volts, self.pack_resistance, speed, drag,
                       ESC_EFFICIENCY[case], self.other_watts)
        return point and point | {"endurance_min": 60 * self.usable_ah / point["pack_amps"]}


def best_speeds(power, case, drag, slowest, fastest):
    """Best endurance and range between the drag points, and the top speed, which may lie past them."""
    points = []
    for i in range(int((fastest - slowest) / 0.25) + 1):
        speed = slowest + 0.25 * i
        point = power.level(case, speed, drag(speed))
        if point:
            points.append((speed, point["endurance_min"]))
    best = {}
    if points:
        speed, minutes = max(points, key=lambda p: p[1])
        best["endurance"] = {"speed_m_s": speed, "minutes": minutes}
        speed, minutes = max(points, key=lambda p: p[0] * p[1])
        best["range"] = {"speed_m_s": speed, "km": minutes * 60 * speed / 1000}
    top, speed = None, slowest
    while speed < 3 * fastest:
        if power.most(case, speed)["thrust_N"] >= drag(speed):
            top = speed
        elif top is not None:
            break
        speed += 0.25
    return best | {"top_speed_m_s": top}


def flight(power, drags, mass, flags):
    """The table of speeds, the best speeds, and warnings."""
    curve, warnings, table = {case: drag_curve(drags[case]) for case in CASES}, [], []
    speeds = sorted(v for v, _ in drags["low"])
    for speed in speeds:
        row = {"speed_m_s": speed}
        for case in CASES:
            drag, point = curve[case](speed), power.level(case, speed, curve[case](speed))
            climb = (power.most(case, speed)["thrust_N"] - drag) * speed / (mass * G)
            row[case] = {"drag_N": drag, "climb_m_s": climb, "level": point}
            if point:
                flags.add("level flight", f"level flight at {speed:g} m/s", point["rpm"], speed)
            else:
                warnings.append(f"{speed:g} m/s: cannot hold level flight in the {case} case")
        table.append(row)
    best = {case: best_speeds(power, case, curve[case], speeds[0], speeds[-1]) for case in CASES}
    for case in CASES:
        for key in ("endurance", "range"):
            if key in best[case]:
                speed = best[case][key]["speed_m_s"]
                flags.add("cruise", f"best {key}", power.level(case, speed, curve[case](speed))["rpm"], speed)
        top = best[case]["top_speed_m_s"]
        if top:
            flags.add("top speed", "top speed", power.most(case, top)["rpm"], top)
            if top > 1.1 * speeds[-1]:
                warnings.append(f"top speed ({case}) is past the fastest drag point, {speeds[-1]:g} m/s: add faster "
                                "speeds and rerun")
    return {"flight": table, "best": best}, warnings


class DataFlags:
    """The worst departure from the prop data in each part of the results, and which kinds of result it affects."""

    def __init__(self, prop):
        self.prop, self.worst, self.kinds = prop, {}, set()

    def add(self, kind, where, rpm, speed):
        found = self.prop.outside(rpm, speed)
        if found:
            self.kinds.add(kind)
        if found and found[0] > self.worst.get(where, (0,))[0]:
            self.worst[where] = found

    def warnings(self):
        return [f"{where}: {text}" for where, (_, text) in self.worst.items()]


def load_prop(spec, folder):
    """A propeller's description and the folder its files are relative to. It may be the name of a JSON file."""
    if not isinstance(spec, str):
        return spec, folder
    path = folder / spec
    if not path.is_file():
        raise SystemExit(f"no such prop file: {path}")
    return json.loads(path.read_text()), path.resolve().parent


def check_reading(reading, prop, motor):
    """Compare the torque the reading implies with the prop data: the ratio, and warnings."""
    kv, _, idle = motor
    ratio = (reading["amps"] - idle) * torque_constant(kv) / prop.loads(reading["rpm"], 0)[1]
    warnings = ["the range leaves out the prop data's own error: allow another 20%"]
    found = prop.outside(reading["rpm"], 0)
    if found:
        warnings.append(f"the reading cannot check the prop data: {found[1]}")
    elif abs(ratio - 1) > 0.15:
        warnings.append(f"the reading's torque is {ratio:.2f} times what the prop data gives: different prop, "
                        "bad data, or a wrong Kv")
    return ratio, warnings


def check_limits(spec, prop, highest, tip_mach):
    """What is over its limit at full throttle on a fresh battery, what has no limit, and warnings."""
    motor, esc, battery = spec["motor"], spec.get("esc", {}), spec["battery"]
    amps = max(row["amps"] for row in highest)
    checks = [("motor current", amps, motor.get("max_a"), "A"),
              ("speed controller current", amps, esc.get("max_a"), "A"),
              ("battery current", max(row["pack_amps"] for row in highest),
               battery.get("max_c", 0) * battery["capacity_ah"], "A"),
              ("prop speed", max(row["rpm"] for row in highest), prop.get("max_rpm"), "RPM")]
    over, unchecked, warnings = [], [], []
    for name, reached, maximum, unit in checks:
        if not maximum:
            unchecked.append(name)
            warnings.append(f"no limit given for {name}, so it was not checked")
        elif reached > maximum:
            over.append(name)
            warnings.append(f"{name} reaches {reached:.0f} {unit}, over its {maximum:.0f} {unit} limit")
    if tip_mach > LOUD_TIPS:
        warnings.append(f"prop tips reach Mach {tip_mach:.2f}: noisy, and the prop data may no longer apply")
    return over, unchecked, warnings


def analyze(spec, folder, reading_prop=True):
    """All results for one aircraft. `reading_prop` is False if the wattmeter reading used another propeller."""
    battery, reading = spec["battery"], spec["motor"].get("reading")
    prop_spec, prop_folder = load_prop(spec["prop"], folder)
    prop, motor = Prop(prop_spec, prop_folder), motors(spec["motor"])
    mass, drags, warnings = airframe(spec, folder)
    cells, capacity = battery["cells"], battery["capacity_ah"]
    sag = battery.get("resistance_ohm")
    if sag is None:
        sag = cells * 0.012 / capacity
        warnings.append(f"battery resistance assumed {1000 * sag:.0f} mOhm for the pack; measure it with a charger")
    power = Powertrain(prop, motor, spec["motor"].get("count", 1), cells * battery.get("full_cell_v", 4.2),
                       cells * battery.get("average_cell_v", 3.7), sag, battery.get("usable", 0.8) * capacity,
                       spec.get("other_watts", 0))
    result = {"prop": prop_spec.get("name"), "mass_kg": mass, "pack_resistance_ohm": sag, "motor": {
        case: dict(zip(("kv", "resistance_ohm", "no_load_a"), motor[case])) for case in CASES}}
    if reading and not reading_prop:
        warnings.append("the range leaves out the prop data's own error: allow another 20%")
    elif reading:
        result["reading_torque_over_prop_data"], found = check_reading(reading, prop, motor["low"])
        warnings += found
    else:
        warnings.append("no wattmeter reading, so the motor is a wide guess between its nameplate and a derated one")

    flags = DataFlags(prop)
    result["static"] = {case: power.most(case, 0, fresh=True) for case in CASES}
    for row in result["static"].values():
        row["thrust_to_weight"] = row["thrust_N"] / (mass * G)
    highest = [(0, row) for row in result["static"].values()]
    if drags and prop.runs:
        found, more = flight(power, drags, mass, flags)
        result |= found
        warnings += more
        highest += [(row["speed_m_s"], power.most(case, row["speed_m_s"], fresh=True))
                    for row in result["flight"] for case in CASES]
    elif drags:
        warnings.append("only static prop data, so flight was skipped: thrust falls with speed")
    for speed, row in highest:
        kind, where = ("climb and current", "full throttle in flight") if speed else ("static thrust", "static thrust")
        flags.add(kind, f"{where}, current may be underestimated", row["rpm"], speed)
    warnings += flags.warnings()
    result["highest_tip_mach"] = max(
        math.hypot(row["rpm"] / 60 * math.pi * prop.diameter, speed) for speed, row in highest) / SOUND
    result["highest_amps"] = max(row["amps"] for _, row in highest)
    result["past_prop_data"] = sorted(flags.kinds)
    result["over_limit"], result["unchecked"], found = check_limits(
        spec, prop_spec, [row for _, row in highest], result["highest_tip_mach"])
    return result | {"warnings": warnings + found}


# What --sort can rank by: where to find it in one case's results.
SORTS = {"endurance": lambda r, case: r["best"][case].get("endurance", {}).get("minutes"),
         "range": lambda r, case: r["best"][case].get("range", {}).get("km"),
         "speed": lambda r, case: r["best"][case]["top_speed_m_s"],
         "climb": lambda r, case: r["flight"][0][case]["climb_m_s"],
         "thrust": lambda r, case: r["static"][case]["thrust_N"]}


def ranked_value(result, sort, case):
    """The number --sort ranks by, or None if there is no such result."""
    return SORTS[sort](result, case) if sort == "thrust" or "best" in result else None


def compare(spec, folder, paths, sort):
    """The same aircraft with each propeller, best first by the pessimistic case, then the optimistic one."""
    rows = []
    for path in paths:
        try:
            result = analyze(spec | {"prop": str(path.resolve())}, folder, reading_prop=False)
        except SystemExit as error:
            raise SystemExit(f"{path}: {error}")
        rows.append(result | {"prop": result["prop"] or path.stem, "file": str(path)})

    def order(row):
        found = [ranked_value(row, sort, case) for case in CASES]
        return [math.inf if x is None else -x for x in found]  # No result comes last, even after a negative one.
    return sorted(rows, key=order)


def notes(row, rows):
    """What to know before choosing this propeller."""
    found = [f"over limit: {', '.join(row['over_limit'])}"] if row["over_limit"] else []
    # A limit missing for every propeller is a shared warning instead.
    unchecked = [name for name in row["unchecked"] if any(name not in other["unchecked"] for other in rows)]
    found += [f"no limit given: {', '.join(unchecked)}"] if unchecked else []
    found += [f"tips at Mach {row['highest_tip_mach']:.2f}"] if row["highest_tip_mach"] > LOUD_TIPS else []
    shown = [kind for kind in row["past_prop_data"] if kind != "level flight"]  # The table has no column for it.
    return "; ".join(found + ([f"extrapolated: {', '.join(shown)}"] if shown else []))


def report_comparison(rows, sort):
    def column(row, key, digits=1):
        return pair(*(ranked_value(row, key, case) for case in CASES), digits)

    print(f"Best {sort} first. Each range is the pessimistic case, then the optimistic one.\n")
    wide = max(len(row["prop"]) for row in rows) + 2
    print(f"{'prop':<{wide}}{'minutes':>12}{'km':>12}{'top m/s':>14}{'climb m/s':>13}{'static N':>14}{'max A':>7}"
          "  notes")
    for row in rows:
        print(f"{row['prop']:<{wide}}{column(row, 'endurance', 0):>12}{column(row, 'range', 0):>12}"
              f"{column(row, 'speed'):>14}{column(row, 'climb'):>13}{column(row, 'thrust'):>14}"
              f"{row['highest_amps']:7.0f}  {notes(row, rows)}")
    slowest = next((row["flight"][0]["speed_m_s"] for row in rows if "flight" in row), None)
    if slowest:
        print(f"\nClimb is at {slowest:g} m/s, the slowest drag point.")
    shared = [text for text in rows[0]["warnings"] if all(text in row["warnings"] for row in rows)]
    for text in shared:
        print("WARNING: " + text)
    print("Treat gaps under 10% as ties, or under 20% if the data comes from different sources. Run the best ones alone"
          "\nto see all their warnings. The mass is kept the same for every prop.")


def pair(low, high, digits=1):
    low, high = ("none" if x is None else f"{x:.{digits}f}" for x in (low, high))
    return low if low == high else f"{low} - {high}"


def report(result):
    low, high = (result["static"][case] for case in CASES)
    print(f"Mass {result['mass_kg']:.3f} kg. Each range is the pessimistic case, then the optimistic one.\n")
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
    parser.add_argument("--compare", type=Path, nargs="+", metavar="PROP", 
                        help="prop files, such as those from props.py")
    parser.add_argument("--sort", choices=list(SORTS), help="what --compare ranks by; endurance if not given")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.sort and not args.compare:
        parser.error("--sort needs --compare")
    spec, folder = json.loads(args.powertrain.read_text()), args.powertrain.resolve().parent
    if args.compare:
        sort = args.sort or "endurance"
        rows = compare(spec, folder, args.compare, sort)
        print(json.dumps(rows, indent=2)) if args.json else report_comparison(rows, sort)
        return
    result = analyze(spec, folder)
    print(json.dumps(result, indent=2)) if args.json else report(result)


if __name__ == "__main__":
    main()
