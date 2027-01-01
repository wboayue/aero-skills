"""Check power.py against hand calculations and against bench readings published by T-Motor."""
import copy
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "skills/propulsion/scripts"))
import power as p  # noqa: E402
import props  # noqa: E402
from checks import check, failures  # noqa: E402

EXACT = 0.001

# A prop with linear thrust and constant power coefficient.
rows = [[0.0, 0.10, 0.04], [0.8, 0.0, 0.04]]
spec = {"diameter_in": 10, "static": [[1000, 0.10, 0.04], [9000, 0.10, 0.04]],
        "runs": [{"rpm": 3000, "rows": rows}, {"rpm": 9000, "rows": rows}]}
prop = p.Prop(spec, Path("."))
thrust, torque = prop.loads(6000, 10.16)  # 100 rev/s, J = 0.4
check("thrust", thrust, 0.05 * p.RHO * 100**2 * 0.254**4, EXACT)
check("torque", torque, 0.04 * p.RHO * 100**2 * 0.254**5 / (2 * math.pi), EXACT)
check("thrust past the data turns negative", prop.coefficients(6000, 25.4)[0], -0.025, EXACT)

# Full throttle: k w^2 = (V - w Kt) Kt / R - I0 Kt is a quadratic in the shaft speed w.
motor, volts, pack = (900, 0.08, 1.2), 12.0, 0.02
kt, resistance = p.torque_constant(900), 0.08 + 2 * 0.02
k = 0.04 * p.RHO * 0.254**5 / (2 * math.pi) / (2 * math.pi)**2
b, c = kt**2 / resistance, 1.2 * kt - volts * kt / resistance
speed = (-b + math.sqrt(b * b - 4 * k * c)) / (2 * k)
row = p.full_throttle(prop, motor, 2, volts, pack, 0)
check("two motors, RPM at full throttle", row["rpm"], speed * 30 / math.pi, EXACT)
check("pack voltage", row["pack_volts"], volts - 2 * (volts - speed * kt) / resistance * pack, EXACT)

level = p.cruise(prop, motor, 1, volts, pack, 12, 2.0, 0.9, 5)
check("thrust equals drag", prop.loads(level["rpm"], 12)[0], 2.0, EXACT)
check("battery power", level["pack_amps"] * (volts - level["pack_amps"] * pack), level["pack_watts"], EXACT)
check("too much drag is refused", float(p.cruise(prop, motor, 1, volts, pack, 12, 50, 0.9, 5) is None), 1, EXACT)
drag = p.drag_curve([[v, 0.002 * v**2 + 90 / v**2] for v in (10, 16, 25)])
check("drag between points", drag(13), 0.002 * 13**2 + 90 / 13**2, EXACT)
check("drag past the points", drag(30), 0.002 * 30**2 + 90 / 30**2, EXACT)

with tempfile.TemporaryDirectory() as folder:
    folder = Path(folder)
    (folder / "x_static_1.txt").write_text("RPM CT CP\n1000 0.10 0.04\n9000 0.10 0.04\n")
    (folder / "x_2_3000.txt").write_text("J CT CP eta\n0.2 0.075 0.04 0.4\n0.8 0.0 0.04 0.0\n")
    files = p.Prop({"diameter_in": 10, "files": ["x_static_1.txt", "x_2_3000.txt"]}, folder)
    check("UIUC files", files.coefficients(3000, 0.1 * 50 * 0.254)[0], 0.0875, EXACT)

# T-Motor AT2814 KV900 at full throttle: volts, amps, RPM, torque in N m (store.tmotor.com/goods.php?id=791).
# A reading with the APC 10x5.5 must predict the others, given each prop's measured torque.
name = {"kv": 900, "resistance_ohm": 0.082, "no_load_a": 1.2}
solved = p.motors(name | {"reading": {"volts": 14.79, "amps": 29.81, "rpm": 10453}})["low"]
for size, diameter, volts, amps, rpm, torque in (("11x5.5", 11, 14.72, 34.23, 9927, 0.370),
                                                 ("12x6", 12, 11.05, 27.02, 7601, 0.291),
                                                 ("13x6.5", 13, 10.96, 32.64, 7047, 0.357)):
    power = torque * 2 * math.pi / (p.RHO * (rpm / 60)**2 * (diameter * 0.0254)**5)
    bench = p.Prop({"diameter_in": diameter, "static": [[rpm, 0.1, power]]}, Path("."))
    row = p.full_throttle(bench, solved, 1, volts, 0, 0)
    check(f"bench RPM, {size}", row["rpm"], rpm, 0.05)
    check(f"bench amps, {size}", row["amps"], amps, 0.11)

# A motor that matches its nameplate is a valid reading.
nameplate = p.motors({"kv": 900, "resistance_ohm": 0.03, "no_load_a": 1,
                      "reading": {"volts": 11.8, "amps": 20, "rpm": 10080}})["low"]
check("nameplate reading, Kv", nameplate[0], 900, EXACT)
check("nameplate reading, resistance", nameplate[1], 0.03, EXACT)
check("repeated points do not blow up the slope", p.Prop.at_ratio([[0.6, 0.035, 0.027], [0.78, 0, 0.012],
                                                                  [0.781, 0.003, 0.0125]], 1.0)[0] <= 0.003, 1)
falling = p.drag_curve([[12, 1.36], [14, 0.9]])
check("drag past the points never falls", falling(28), 0.9, EXACT)

# The example, changed one way at a time, and the warning or refusal that must follow.
EXAMPLE = Path(__file__).parents[2] / "skills/propulsion/examples/powertrain.json"
READING = {"volts": 12.0, "amps": 17, "rpm": 8400}
CASES = [
    ("unchanged", {}, "no wattmeter reading"),
    ("reading", {"motor.reading": READING}, "allow another 20%"),
    ("reading off the prop data", {"motor.reading": READING | {"amps": 30}}, "times what the prop data gives"),
    ("reading past the prop data", {"motor.reading": READING, "prop.static": [[3000, 0.1, 0.04], [5000, 0.1, 0.04]]},
     "cannot check the prop data"),
    ("impossible reading", {"motor.reading": READING | {"rpm": 15000}}, "does not fit"),
    ("flight past the wind tunnel RPM", {"prop.runs": [{"rpm": 3000, "rows": rows}]}, "outside the wind tunnel"),
    ("a run that ends early", {"prop.runs": [{"rpm": 5000, "rows": rows}, {"rpm": 9000, "rows": [
        [0.2, 0.096, 0.043], [0.4, 0.07, 0.039]]}]}, "which ends at 0.40"),
    ("worst case is reported", {"prop.static": [[3000, 0.1, 0.04], [5000, 0.1, 0.04]]}, "9484 RPM is outside the static"),
    ("weak motor", {"motor.max_a": 10}, "motor current reaches"),
    ("weak battery", {"battery.max_c": 2}, "battery current reaches"),
    ("no speed controller limit", {"esc": {}}, "no limit given for speed controller current"),
    ("static data only", {"prop.runs": []}, "only static prop data"),
    ("no drag", {"drag": []}, "no drag"),
    ("one speed twice", {"drag": [[12, 1, 1], [12, 1, 1], [18, 1, 1]]}, "two or more different speeds"),
    ("zero speed", {"drag": [[0, 1, 1], [18, 1, 1]]}, "above zero"),
    ("drag area not a range", {"extra_drag_area_m2": 0.002}, "must be [low, high]"),
]
for name, changes, expected in CASES:
    changed = copy.deepcopy(json.loads(EXAMPLE.read_text()))
    for key, value in changes.items():
        *parents, last = key.split(".")
        target = changed
        for parent in parents:
            target = target[parent]
        target[last] = value
    try:
        said = p.analyze(changed, EXAMPLE.parent)["warnings"]
    except SystemExit as refusal:
        said = [str(refusal)]
    check(f"{name}: says '{expected}'", any(expected in line for line in said), 1)

# The UIUC pages, cut down to one of each kind of entry.
PAGE = """<h3><span>APC</span><img></h3> <font color='#047'><b>Thin Electric</b></font>
<font color='#047'><b>10 X 7</b></font>&nbsp;<b>[1]</b> <a href="plots/apce_10x7_ct.png">CT</a>
<a href="data/apce_10x7_geom.txt">Geometry</a> <a href="data/apce_10x7_static_pg0811.txt">Static</a>
<a href="data/apce_10x7_pg0812_4007.txt">4007</a> <a href="data/apce_10x7_pg0815_6020.txt">6020</a>
<font color='#047'><b>29 Free Flight</b></font> <font color='#047'><b>9 X 4</b></font>
<a href="data/apc29ff_9x4_0001rd_4004.txt">4004</a>
<h3><span>Vapor</span></h3> <font color="#047"><b>140 mm X 45 mm</b></font> <a href="data/vp_140x45_0591rd_4991.txt">4991</a>
<h3><span>NR640</span></h3> <font color="#047"><b>15 deg</b></font> <a href="data/nr640_9_15deg_0778rd_3023.txt">3023</a>"""
found = {prop["name"]: prop for prop in props.parse(PAGE, 1)}
check("database: propellers with a size", len(found), 3, EXACT)
check("database: a series may start with a number", found["apc29ff_9x4"]["title"] == "APC 29 Free Flight 9 X 4", 1)
check("database: data files without geometry", len(found["apce_10x7"]["files"]), 3, EXACT)
check("database: diameter in mm", found["vp_140x45"]["diameter_in"], 140 / 25.4, EXACT)
check("database: search joins the size", len(props.search(list(found.values()), ["10x7", "electric"])), 1, EXACT)
check("database: RPM range", props.rpms(found["apce_10x7"])[-1], 6020, EXACT)

twice = props.distinct([found["apce_10x7"], found["apce_10x7"] | {"volume": 2}, found["vp_140x45"]])
check("database: repeated names are told apart", [prop["name"] for prop in twice]
      == ["apce_10x7-v1", "apce_10x7-v2", "vp_140x45"] and twice[0]["title"] != twice[1]["title"], 1)
with tempfile.TemporaryDirectory() as folder:
    folder = Path(folder)
    props.fetch = lambda url: "RPM CT CP\n3000 0.1 0.04\n" if "static" in url else "J CT CP eta\n0.2 0.08 0.04 0.4\n0.7 0 0.02 0\n"
    saved = props.download(found["apce_10x7"], folder)
    saved.write_text(json.dumps(json.loads(saved.read_text()) | {"max_rpm": 15000}))
    props.download(found["apce_10x7"], folder)
    check("download: a second run keeps max_rpm", json.loads(saved.read_text()).get("max_rpm", 0), 15000, EXACT)
    example = json.loads(EXAMPLE.read_text()) | {"prop": saved.name}
    check("a prop may be a file name", p.analyze(example, folder)["prop"] == "APC Thin Electric 10 X 7", 1)
    props.fetch = lambda url: "J CT CP eta\n0.2 0.08\n"
    try:
        props.download(found["vp_140x45"], folder)
        check("download: a cut-off file is refused", 0, 1)
    except SystemExit:
        check("download: a cut-off file is refused and removed", len(list(folder.glob("vp_140x45/*"))), 0)

# The example's prop against a worse one, which draws more power at the same thrust.
with tempfile.TemporaryDirectory() as folder:
    example, paths = json.loads(EXAMPLE.read_text()), []
    for label, factor in (("worse", 1.3), ("same", 1.0)):
        prop = copy.deepcopy(example["prop"]) | {"name": label}
        for row in prop["static"] + [row for run in prop["runs"] for row in run["rows"]]:
            row[2] *= factor
        paths.append(Path(folder) / f"{label}.json")
        paths[-1].write_text(json.dumps(prop))
    for sort in p.SORTS:
        ranked = p.compare(example, EXAMPLE.parent, paths, sort)
        check(f"compare by {sort}: the better prop is first", ranked[0]["prop"] == "same", 1)
    alone = p.analyze(example, EXAMPLE.parent)
    check("compare gives the same result as running alone", ranked[0]["best"]["low"]["range"]["km"],
          alone["best"]["low"]["range"]["km"], EXACT)

    # Too much drag to hold height, against a prop with no flight data; only one has an RPM limit.
    heavy = example | {"drag": [[12, 9, 9], [18, 9, 9], [25, 10, 10]]}
    static_only = Path(folder) / "static.json"
    static_only.write_text(json.dumps({"diameter_in": 10, "static": [[3000, 0.1, 0.04], [5000, 0.1, 0.04]]}))
    ranked = p.compare(heavy, EXAMPLE.parent, [static_only, paths[1]], "climb")
    check("compare: no result ranks below a negative one", ranked[1]["prop"] == "static", 1)
    said = p.notes(ranked[1], ranked)
    check("compare: an unchecked limit is noted", "no limit given: prop speed" in said, 1)
    check("compare: the extrapolated result is named", said.endswith("extrapolated: static thrust"), 1)
sys.exit(bool(failures))
