---
name: airframe-structure
description: Estimate whether a small aircraft's wing is strong and stiff enough - pull-up and gust load factors, root bending moment, spar sizing for carbon tubes, strips, aluminum or wood, printed skin stress, joint and socket loads, tip deflection, torsional divergence, and a flutter risk checklist. Use this skill whenever the user asks whether a wing, spar, joiner or printed part will break, bend, twist or flutter, what size spar or tube to use, how many g an aircraft can take, how fast it can safely go, or how to load-test a wing, even if they only ask "is an 8 mm tube enough?". Not for aerodynamics or CG (use aerosandbox), slicing (use print-airframe), landing loads, crash loads or finite element analysis.
---

# Wing strength and stiffness

These are beam estimates for sizing and for finding the weak point. They do not clear an aircraft to fly: a static
load test does that.

## Run

`scripts/wing_loads.py` in this skill's folder needs only Python 3.10 or later. It reads the `plane.json` of the
aerosandbox or cad-aero skill, plus a file describing the structure. Copy `examples/structure.json` to start.

```bash
P=<this skill's folder>/scripts/wing_loads.py
python3 $P structure.json          # add --json for comparing variants
```

- **Flight limits:** `max_speed_m_s` is the fastest the aircraft can go, dives included, not its cruise. Take `cl_max`
  from the xfoil skill. `gust_m_s` of 5 is a breezy day, 8 or more is rough air.
- `maneuver_g`: leave it out unless something really limits the pull-up. Without it the script uses the most the
  wing can lift at top speed, which one hard pull can reach.
- `wing_mass_kg` is both wings together; `wing_points` are items in **each** wing. Their weight relieves bending, so
  leave out anything uncertain.
- **Spars:** a tube (`od_mm`, `id_mm`), a solid strip (`width_mm`, `height_mm`) or two caps (`cap_mm: [width, thickness]`
  with the overall `height_mm`). `x_chord` is where it sits, to check that it fits inside the airfoil.
- **Joints:** `y_mm` is the socket's mouth, and `length_mm` the insertion depth on one side.
- `elastic_axis`: the chord fraction the wing twists about. About 0.4 for a closed skin; the spar's position
  if the covering carries no torsion.

## Materials

The built-in values are **deliberately low starting points, not data for the user's material**. Replace them under
`"materials"`, in MPa, with a datasheet or a test:

```json
"materials": {"my_tube": {"E": 110000, "G": 4000, "strength": 500}}
```

| Name | Strength | Where it comes from |
|---|---|---|
| `carbon_pultruded` | 600 | Datasheets give 900-2400 in bending. Thin tubes crush or split much earlier |
| `carbon_wrapped` | 300 | Assumed. Get the maker's figure |
| `aluminum_6061_t6`, `spruce` | 240, 30 | Common handbook values |
| `pla`, `petg` | 15 | Across the layers. Published values are about 20-30 for good prints |
| `lw_pla` | 3 | Across the layers, fully foamed. One test measured 4.3 at 44% density, 13 at 67% |

Printed strength across the layers varies more than any other number here: with temperature, cooling, moisture and
line width. Print three small bars standing up with the real settings and break them.

## Read the result

- **Margin** is what remains after the safety factor: 0% just passes, negative fails. Use a safety factor of at least
  1.5 with tested materials, and 2 or more for printed parts that carry load.
- **Skin over the spar:** the skin stretches with the spar if it is bonded to it. Stiff carbon protects it. A failure
  here means cracks between layers although the spar survives.
- **Skin where there is no spar:** the strength shown is the lower of the material's and a buckling estimate. Printed
  one-wall skins buckle long before they break. Infill and ribs help but are not counted.
- **Sockets:** the pressure assumes solid plastic around the whole insertion. One wall around a tube is far weaker, so
  print sockets solid and make them long: doubling the length cuts the pressure to about a quarter.
- **Spar ends:** a spar that stops suddenly leaves a weak point there. Stagger ends, and keep them away from panel joints.
- **Tip deflection** above about 10% of the half span makes the beam estimate inaccurate and the wing soft.

Not covered: fuselage, tail, control horns, motor mounts, landing, fatigue, heat, and glue quality. Check a tail boom
by hand with the largest tail load. PLA loses its strength from about 55 °C.

## Divergence and flutter

The script gives the **divergence** speed, where the wing twists off. It warns when that is below twice the top speed.
It does not calculate flutter, which often comes first, and no simple formula is reliable for a printed wing. Go
through this list with the user instead. Each "no" raises the risk:

1. No free play at the control surfaces, horns, linkages and servo gears? Slop is the most common cause.
2. Are the control surfaces balanced at or ahead of the hinge, or light and very stiffly driven?
3. Is the linkage short and stiff, with the horn near the middle of the surface?
4. Is the wing's CG at each station near or ahead of the elastic axis? Heavy trailing edges and aft servos hurt.
5. Is the skin closed and bonded to the spar, without long slots?
6. Does the wing feel stiff when the tip is twisted by hand?

Raise speed in small steps, in calm air, and stop at any buzz. Foamed plastic has about a third of the
torsional stiffness of solid PLA, so changing only the filament can bring flutter within reach.

## Load test before flying

1. Hold the aircraft upside down by the fuselage, as it is held in flight by its weight.
2. Design load per wing = design g × (aircraft weight − weight of both wings) / 2.
3. Spread sandbags along the quarter chord, about 60% of the weight on the inner half of each wing.
4. Load in steps to 100% of the design load and hold for a minute. Listen for cracking, and check that the wing
   returns to its shape. Wear eye protection: carbon shatters.
5. Compare the tip deflection with the script's. Much more means a soft joint or a wrong stiffness.

To pass the full safety factor, test a spare wing to design load × safety factor. A wing that was taken that far should
not fly.
