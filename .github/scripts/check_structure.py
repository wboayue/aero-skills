"""Compare wing_loads.py with textbook results for simple wings."""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "skills/airframe-structure/scripts"))
import wing_loads as w  # noqa: E402

failed = False


def check(name, value, expected, tolerance=0.01):
    global failed
    good = abs(value / expected - 1) <= tolerance
    failed |= not good
    print(f"{'ok  ' if good else 'FAIL'} {name}: {value:.5g}, expected {expected:.5g}")


plane = {"surfaces": [{"sections": [{"le": [0, 0, 0], "chord": 0.2, "airfoil": "naca0012"},
                                   {"le": [0, 0.5, 0], "chord": 0.2, "airfoil": "naca0012"}]}]}
wing = w.half_wing(plane, Path("."))
step = wing[1]["y"]
shear, moment = w.loads(wing, 2.0, 3.0, 0.0, [])
lift = 2.0 * 3.0 * w.G / 2
check("root shear is half the lift", shear[0], lift)
# Half constant (arm L/2), half elliptical (arm 4L / 3 pi).
check("root moment", moment[0], lift * 500 * (0.5 + 4 / (3 * math.pi)) / 2)
shear, _ = w.loads(wing, 2.0, 3.0, 0.5, [{"g": 50, "y_mm": 250}])
check("weight in the wing relieves it", shear[0], lift - (0.25 + 0.05) * 3 * w.G)
uniform = w.integrate(w.integrate([1.0] * len(wing), step, True), step, True)
check("uniform load moment", uniform[0], 500**2 / 2)
check("uniform load deflection", w.integrate(w.integrate(uniform, step), step)[-1], 500**4 / 8)
check("tube I", w.spar_section({"od_mm": 10, "id_mm": 8})[0], math.pi / 64 * (10**4 - 8**4))
ring = [(0.5 + 0.5 * math.cos(math.pi - math.pi * i / 90), 0.5 * math.sin(math.pi * i / 90)) for i in range(91)]
circle = w.shell((ring, [(x, -y) for x, y in ring]))
check("thin circle I", circle["I"], math.pi * 0.5**3)
check("thin circle torsion constant", 4 * circle["area"]**2 / circle["perimeter"], 2 * math.pi * 0.5**3)
stiffness, slope, arm = 2e6, 5.0, 0.15  # N mm2
pressure = math.pi**2 * (stiffness * 1e-6) / (4 * 0.5**2 * slope * arm * 0.2**2)
check("uniform wing divergence speed", w.divergence_speed(wing, [stiffness] * len(wing), 0.25 + arm, slope),
      math.sqrt(2 * pressure / w.RHO))
upper, lower = w.airfoil("naca2412", Path("."))
check("NACA 2412 thickness", max(a[1] - b[1] for a, b in zip(upper, lower)), 0.12)
sys.exit(failed)
