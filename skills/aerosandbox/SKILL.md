---
name: aerosandbox
description: Analyze aircraft aerodynamics with AeroSandbox - neutral point, static margin, CG limits, trim, elevator or elevon authority, yaw stability, stall speed, drag and airfoil comparisons for model aircraft, drones, flying wings and other low-speed designs. Use this skill whenever the user asks whether an aircraft is stable, balanced or flyable, where its CG should be, what a change to the wing, tail, mass or CG does, or mentions AeroSandbox, VLM, AVL or NeuralFoil, even if they only ask "will this fly?" or "where do I balance it?". Not for CAD modeling, structural analysis, flutter, single-airfoil polars (use xfoil), or CFD (use su2).
---

# AeroSandbox analysis

## Start with the bundled script

If the project already has its own analysis script, use that. Otherwise describe the aircraft in a JSON file
and run `scripts/stability.py` from this skill's folder. It needs `uv`, which installs the pinned
AeroSandbox version.

```bash
P=<this skill's folder>/scripts/stability.py
uv run $P plane.json                       # neutral point, static margin, trim, clean drag
uv run $P plane.json --margin 0.10         # find the CG for a 10% static margin
uv run $P plane.json --cg 0.090 --mass 1.8
uv run $P plane.json --json                # for comparing variants
```

Copy `examples/flying_wing.json` to start. Lengths are in meters. The first surface is the main wing and
sets the reference values. `pitch_control` is the hinge's chord fraction, on the section at the inboard end
of the control. A conventional tail is a second surface with its own `pitch_control`.

To study a change, record the baseline, change one thing, rerun and report both results. If the geometry
lives in CAD or code, generate the JSON from it: a second copy of the dimensions will drift.

The script does not estimate stall or power. Write a short script for those with the solver table below.

## Conventions that cause mistakes

- **Units and axes:** AeroSandbox uses meters, x aft, y right, z up. CAD models often use
  millimeters and other axes, so write the mapping down before copying numbers.
- **Moment reference:** `Cma` and `Cnb` only indicate stability when `xyz_ref` is the CG. Its
  default is the origin. Stable means `Cma` < 0 and `Cnb` > 0.
- **Deflection:** positive is trailing edge down. On a flying wing or an aft tail that pitches the nose
  down, so trim at low speed usually needs a negative angle.
- **Where a control surface sits:** put it on the `WingXSec` at its inboard end. It extends to the
  next section. Use `symmetric=True` for pitch and `symmetric=False` for roll.
- **Wing through the body:** draw the wing to the centerline. A gap at the fuselage can shift the
  static margin by 10% of chord or more.
- **Reference values:** pass the wing's `s_ref`, `c_ref` and `b_ref` explicitly when analyzing parts
  separately, or their coefficients cannot be added.

## Choose the solver

| Question | Use | Why |
|---|---|---|
| Neutral point, trim, fins | `VortexLatticeMethod` | AeroBuildup misplaces elevon lift on flying wings |
| Friction drag, stall, large angles | `AeroBuildup` | The lattice is inviscid and never stalls |
| Fuselage moments | `AeroBuildup` on the fuselage alone | The lattice only sees lifting surfaces |
| Airfoil comparison | `Airfoil(...).get_aero_from_neuralfoil(alpha_deg=..., Re=...)` | Fast screening; use the xfoil skill for polars, transition and hinge moments |
| Second opinion on stability | `asb.AVL` | Needs a separate `avl` executable |

None of them model struts, landing gear, motor pods, gaps or cooling. Add those as CD × area, with section
drag from the xfoil or su2 skills where possible. For power and flight time, use measured prop data: simulated
tables can overstate hover efficiency badly.

Minimal example:

```python
import aerosandbox as asb

airfoil = asb.Airfoil("naca0012")
wing = asb.Wing(symmetric=True, xsecs=[
    asb.WingXSec(xyz_le=[0.00, 0.0, 0], chord=0.25, airfoil=airfoil, control_surfaces=[
        asb.ControlSurface(name="elevator", symmetric=True, deflection_deg=-2, hinge_point=0.77)]),
    asb.WingXSec(xyz_le=[0.06, 0.5, 0], chord=0.15, airfoil=airfoil),
])
plane = asb.Airplane(wings=[wing], xyz_ref=[0.05, 0, 0])  # xyz_ref = CG
aero = asb.VortexLatticeMethod(
    airplane=plane, op_point=asb.OperatingPoint(velocity=20, alpha_deg=3),
).run_with_stability_derivatives()
print(aero["CL"], aero["x_np"], -aero["Cma"] / aero["CLa"])  # last value: static margin
```

The API changes between releases. If a call fails, check `help()` in the installed version rather
than guessing, and rerun the checks below before changing the pinned version.

## Check results before reporting them

- Double the lattice resolution. The neutral point should move by less than 1 mm.
- Check signs and size: the wing neutral point should lie near its quarter chord, and a lift slope
  near 4-5 per radian is normal at aspect ratios of 4-8.
- Compare the lattice at the trimmed angles with the required lift and zero moment. Linear trim
  is good at cruise and drifts near stall.
- Treat stall as approximate when `analysis_confidence` is below about 0.8.

## Interpret

- 5-15% static margin suits most model aircraft. Less is twitchy or unstable; more needs extra trim
  deflection and raises the stall speed.
- Keep trim deflection below about 60% of the control's travel, so control remains for
  maneuvers, and for roll on elevons.
- Give drag and power as the low-high range. A single number hides that the drag of struts, gear and
  gaps is a guess.
- When comparing designs, trust differences more than absolute values.

Say what the analysis leaves out whenever the user is deciding whether to fly: prop wash, hover,
transition, flutter and strength. A good static margin here does not make the aircraft safe to fly.
