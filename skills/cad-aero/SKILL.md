---
name: cad-aero
description: Connect a CAD model of an aircraft with its aerodynamic analysis - measure span, chords, sweep, twist, airfoils and fuselage size from STL files, add up part masses and CG, write the aerosandbox skill's input, check whether the CAD still matches the aircraft that was analyzed, and put a chosen airfoil and planform back into CAD. Use this skill whenever the user has a wing, tail or whole aircraft in SolidCraft or another CAD program and asks whether it is stable, where it balances, whether a design change moved the CG, or wants an airfoil or wing shape modeled, even if they only say "check my model" or "will this CAD design fly?". Not for the stability analysis itself (use aerosandbox), section polars (use xfoil), or printed mass (use print-airframe).
---

# Between CAD and aerodynamic analysis

Retyped dimensions drift from the model. Measure them from the CAD each time instead.

## CAD to analysis

1. Export one STL per lifting surface and body, in millimeters, all in the same model axes:
   - Use the **outer skin**. Spar holes, ribs and hollow insides are ignored, but servos, horns, winglets and
     fuselage parts must not be in a wing's file.
   - A right half or a whole wing both work. Extend the wing to the centerline, through the body.
   - Keep the control surface in the wing's file, at zero deflection.
   - A mesh chord error of 0.02 mm is fine enough.
2. Copy `examples/aircraft.json` and fill it in. Needs only Python 3.10 or later:

```bash
P=<this skill's folder>/scripts/from_cad.py
python3 $P aircraft.json --out analysis/                                   # writes analysis/plane.json
python3 $P aircraft.json --out analysis2/ --compare analysis/plane.json    # what did the change move?
```

3. Compare the printed table with what the user believes about the design before going on: span, root and tip
   chord, twist, thickness. Resolve every warning.
4. Run the aerosandbox skill's `stability.py` on `plane.json`.

### The input file

- `axes`: the CAD directions of the aircraft's x (aft), y (right) and z (up). For a model with its nose toward +Y and
  Z up, use `["-y", "x", "z"]`. The origin stays the CAD's own, so CG results can be found in the model.
- `surfaces`: the main wing comes first. `span_axis` is `"z"` for a fin. `symmetric` is true unless it is a fin.
  `stations_mm` forces extra cuts, for example at a small kink.
- `pitch_control`: where the elevator or elevon starts and ends along the span, and its hinge as a chord fraction.
- `masses`: everything on board, each with its x in aircraft axes. `printed` reads the `--json` output of the
  print-airframe skill, and `mirrored` doubles it for the other side. Those STL files must share the model's axes.
  Without a parts list, give one entry with the target mass and CG, and tell the user that the CG is assumed.

Do not take the mass from CAD for a printed part: it assumes solid material.

### Limits

- Twist is the angle of the line from the trailing edge to the farthest point of the nose, good to about 0.1 degrees.
- Sections are cut along the flight direction. With more than about 15 degrees of dihedral, as on a V-tail, they
  look too thick and the script says so.
- Rounded tips are cut off where the chord falls below 20% of the largest.
- Blended wing-body shapes have no clear wing section. Model those by hand.

## Analysis to CAD

Get the airfoil as a unit-chord `.dat` file (the xfoil skill shows how), then loft between root and tip sections. Use
the trailing edge thickness the printer can make, not a sharp one.

In SolidCraft, with x aft, y right and z up:

1. `construct.plane.offset` with `base: "XZ"` and `offset` equal to the tip's y.
2. `sketch.insert_airfoil` on `XZ` for the root and on the new plane for the tip, each followed by `sketch.finish`.
3. `solid.loft` through both sketches.

**On the XZ plane the sketch's vertical axis is the model's −Z.** Without correction the airfoil is upside down:

| Wanted | Give `sketch.insert_airfoil` |
|---|---|
| Airfoil the right way up | `flip: true` |
| Leading edge at (x, z) | `at: [x, -z]` |
| Twist, nose up positive | `angle` equal to the twist; washout is negative |
| Scale and pivot | `chord` in mm; `pivot: 0` turns about the leading edge |

SolidCraft only reads files in folders it was allowed. If `path` is refused, pass the file's contents as `text`.

Then export the STL, run `from_cad.py` on it and check that the planform, twist and thickness come back as intended.
That round trip catches upside-down airfoils, reversed twist and wrong axes.

## The whole loop

1. Choose the planform and CG with aerosandbox, and the airfoil with xfoil.
2. Model it in CAD, then measure it with this skill.
3. Slice the parts with print-airframe for real masses, put those in `masses` and rerun both scripts.
4. If the CG is outside its limits, move the battery first, then repeat from step 2.
