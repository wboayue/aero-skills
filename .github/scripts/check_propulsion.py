"""Check power.py against hand calculations and against bench readings published by T-Motor."""
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "skills/propulsion/scripts"))
import power as p  # noqa: E402

failed = False


def check(name, value, expected, tolerance=0.001):
    global failed
    good = abs(value - expected) <= tolerance * max(abs(expected), 1e-9)
    failed |= not good
    print(f"{'ok  ' if good else 'FAIL'} {name}: {value:.5g}, expected {expected:.5g}")


# A prop with linear thrust and constant power coefficient.
rows = [[0.0, 0.10, 0.04], [0.8, 0.0, 0.04]]
spec = {"diameter_in": 10, "static": [[1000, 0.10, 0.04], [9000, 0.10, 0.04]],
        "runs": [{"rpm": 3000, "rows": rows}, {"rpm": 9000, "rows": rows}]}
prop = p.Prop(spec, Path("."))
thrust, torque = prop.loads(6000, 10.16)  # 100 rev/s, J = 0.4
check("thrust", thrust, 0.05 * p.RHO * 100**2 * 0.254**4)
check("torque", torque, 0.04 * p.RHO * 100**2 * 0.254**5 / (2 * math.pi))
check("thrust past the data turns negative", prop.coefficients(6000, 25.4)[0], -0.025)

# Full throttle: k w^2 = (V - w Kt) Kt / R - I0 Kt is a quadratic in the shaft speed w.
motor, volts, pack = (900, 0.08, 1.2), 12.0, 0.02
kt, resistance = p.torque_constant(900), 0.08 + 2 * 0.02
k = 0.04 * p.RHO * 0.254**5 / (2 * math.pi) / (2 * math.pi)**2
b, c = kt**2 / resistance, 1.2 * kt - volts * kt / resistance
speed = (-b + math.sqrt(b * b - 4 * k * c)) / (2 * k)
row = p.full_throttle(prop, motor, 2, volts, pack, 0)
check("two motors, RPM at full throttle", row["rpm"], speed * 30 / math.pi)
check("pack voltage", row["pack_volts"], volts - 2 * (volts - speed * kt) / resistance * pack)

level = p.cruise(prop, motor, 1, volts, pack, 12, 2.0, 0.9, 5)
check("thrust equals drag", prop.loads(level["rpm"], 12)[0], 2.0)
check("battery power", level["pack_amps"] * (volts - level["pack_amps"] * pack), level["pack_watts"])
check("too much drag is refused", float(p.cruise(prop, motor, 1, volts, pack, 12, 50, 0.9, 5) is None), 1)
drag = p.drag_curve([[v, 0.002 * v**2 + 90 / v**2] for v in (10, 16, 25)])
check("drag between points", drag(13), 0.002 * 13**2 + 90 / 13**2)
check("drag past the points", drag(30), 0.002 * 30**2 + 90 / 30**2)

with tempfile.TemporaryDirectory() as folder:
    folder = Path(folder)
    (folder / "x_static_1.txt").write_text("RPM CT CP\n1000 0.10 0.04\n9000 0.10 0.04\n")
    (folder / "x_2_3000.txt").write_text("J CT CP eta\n0.2 0.075 0.04 0.4\n0.8 0.0 0.04 0.0\n")
    files = p.Prop({"diameter_in": 10, "files": ["x_static_1.txt", "x_2_3000.txt"]}, folder)
    check("UIUC files", files.coefficients(3000, 0.1 * 50 * 0.254)[0], 0.0875)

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
sys.exit(failed)
